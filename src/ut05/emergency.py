"""Emergency-vehicle priority (UT-05 part A).

- `AmbulanceSeen`      what one agent perceives of an ambulance on its own incoming lane.
- `EmergencyMessage`   advisory ETA message to the downstream neighbour (schema ut05.emergency_eta.v1),
                       delivered with the same one-epoch delay as UT-04 messages.
- `PriorityPolicy`     cooperative policy + emergency rule (mode "priority"):
                         ambulance on a RED approach   -> request SWITCH  (normal min-green/yellow/all-red)
                         ambulance on a GREEN approach -> request EXTEND if the green would end before
                                                          the next epoch, else HOLD
                         no ambulance, ETA message <= horizon -> same rule for the lane it will arrive on
- `EmergencySafetySupervisor`  UT-04 supervisor + a new action EXTEND = setPhaseDuration(tls, 10 s).
                       EXTEND never touches yellow or all-red; it is approved only when the coordinator
                       (not the agent) confirms an ambulance for that green, and up to a hard cap.
"""

from dataclasses import asdict, dataclass

from multi_agent.communication import CommunicationBroker
from multi_agent.policies import HOLD, SWITCH, CooperativePolicy, PolicyOutput
from multi_agent.safety import ADAPTIVE, SignalSafetySupervisor, Verdict
from multi_agent.topology import PROGRAM_ID

EXTEND = "EXTEND"
EXTEND_MODES = ("priority", "full_rules", "rl")   # modes whose requests may include EXTEND (still shielded)
UT05_ACTIONS = (HOLD, SWITCH, EXTEND)
ETA_SCHEMA = "ut05.emergency_eta.v1"
NOMINAL_SPEED_MPS = 13.89


@dataclass(frozen=True)
class AmbulanceSeen:
    vehicle: str
    lane: str            # logical incoming lane of this junction
    group: str           # NS / EW
    dist_m: float        # distance to the stop line
    speed_mps: float
    next_tls: str | None  # downstream signalised junction on its route (None if it leaves the grid)
    next_lane: str | None  # incoming lane of next_tls it will arrive on
    next_lane_length_m: float | None = None

    @property
    def eta_here_s(self):
        return self.dist_m / max(self.speed_mps, 2.0)

    def eta_next_s(self):
        if self.next_lane_length_m is None:
            return None
        return self.eta_here_s + self.next_lane_length_m / NOMINAL_SPEED_MPS


@dataclass(frozen=True)
class EmergencyMessage:
    sender: str
    receiver: str
    sim_time_s: int
    vehicle: str
    arrival_lane: str     # receiver's incoming lane the ambulance will use
    eta_s: float          # seconds after sim_time_s
    schema: str = ETA_SCHEMA

    def as_dict(self):
        return asdict(self)


class EmergencyBroker(CommunicationBroker):
    """Same delivery rule as the UT-04 broker (published at t, delivered at t + interval)."""

    def publish(self, messages):
        for m in messages:
            if m.schema != ETA_SCHEMA or m.receiver not in self.neighbors.get(m.sender, ()):
                self.stats["rejected"] += 1
                continue
            self.mailbox.setdefault(m.sim_time_s, []).append(m)
            self.stats["published"] += 1


def compose_eta_messages(sender, t, seen):
    """One message per ambulance that will next reach a signalised neighbour."""
    return [EmergencyMessage(sender, a.next_tls, t, a.vehicle, a.next_lane, round(a.eta_next_s(), 1))
            for a in seen if a.next_tls is not None]


class PriorityPolicy(CooperativePolicy):
    name = "priority"

    def __init__(self, config):
        super().__init__(config)
        self.context = {}

    def target(self, inp):
        """(group, source, vehicle) of the ambulance to serve, or None. Local sightings win."""
        seen = sorted(self.context.get("ambulances", ()), key=lambda a: a.dist_m)
        if seen:
            return seen[0].group, "local", seen[0].vehicle
        t = self.context.get("t", 0)
        best = None
        for m in self.context.get("eta_messages", ()):
            eta_now = m.eta_s - (t - m.sim_time_s)
            if eta_now <= self.config.eta_horizon_s and (best is None or eta_now < best[0]):
                best = (eta_now, inp.intersection.lane(m.arrival_lane).group, m.vehicle)
        return (best[1], "eta", best[2]) if best else None

    def decide(self, inp, fallback_reason=""):
        return self.emergency_override(inp, super().decide(inp, fallback_reason))

    def emergency_override(self, inp, base):
        """Apply the emergency rule on top of any base decision (reused by full_rules)."""
        target = None if inp.green_group is None else self.target(inp)
        if target is None:
            return base
        group, source, _ = target
        if group != inp.green_group:
            action, reason = SWITCH, f"emergency_preempt_{source}"
        elif self.context.get("remaining_green_s", 99) < self.config.decision_interval_s:
            action, reason = EXTEND, f"emergency_extend_{source}"
        else:
            action, reason = HOLD, f"emergency_hold_{source}"
        return PolicyOutput(action, reason, base.served_score, base.waiting_score, base.used_forecast,
                            base.fallback_reason, base.used_messages, base.coop_terms)


class EmergencySafetySupervisor(SignalSafetySupervisor):
    """UT-04 checks for HOLD/SWITCH unchanged; EXTEND gets its own ordered checks."""

    def __init__(self, topology, config):
        super().__init__(topology, config)
        self.emergency_groups = {j: set() for j in topology}   # set by the coordinator from ground truth
        self.extended_at = {}                                  # tls -> (T, expected next switch)
        self.extensions = 0

    def _review(self, tls_id, request, view):
        if request != EXTEND:
            return super()._review(tls_id, request, view)
        inter = self.topology[tls_id]
        cfg = self.config
        if cfg.mode not in EXTEND_MODES:
            return Verdict(HOLD, "extend_not_allowed_in_mode")
        if self.mode[tls_id] != ADAPTIVE:
            return Verdict(HOLD, "agent_in_fallback")
        if view.program != PROGRAM_ID:
            return Verdict(HOLD, "unexpected_program")
        green = inter.green_phases.get(view.phase)
        if green is None:
            return Verdict(HOLD, "not_in_green_phase")          # never stretch a yellow or all-red
        if view.state != green.state:
            return Verdict(HOLD, "state_mismatch")
        if abs(view.spent_s - view.elapsed_s) > 1e-6:
            return Verdict(HOLD, "timing_inconsistent")
        if view.time_s % cfg.decision_interval_s:
            return Verdict(HOLD, "off_decision_grid")
        if self.extended_at.get(tls_id, (None,))[0] == view.time_s:
            return Verdict(HOLD, "duplicate_command")
        if view.time_s < self.locked_until[tls_id]:
            return Verdict(HOLD, "incident_lock")
        if green.group not in self.emergency_groups[tls_id]:
            return Verdict(HOLD, "no_confirmed_emergency")
        if view.elapsed_s + cfg.decision_interval_s > cfg.max_emergency_green_s:
            return Verdict(HOLD, "max_emergency_green")
        if view.next_switch_s - view.time_s >= cfg.decision_interval_s:
            return Verdict(HOLD, "extension_not_needed")
        return Verdict(EXTEND, command_phase=view.phase)

    def record_extension(self, tls_id, t):
        self.extended_at[tls_id] = (t, t + self.config.decision_interval_s)
        self.extensions += 1

    def verify(self, tls_id, view):
        ok = super().verify(tls_id, view)
        t_cmd, expected_switch = self.extended_at.get(tls_id, (None, None))
        if t_cmd is None or view.time_s != t_cmd + 1:
            return ok
        good = (view.phase in self.topology[tls_id].green_phases and view.program == PROGRAM_ID
                and abs(view.next_switch_s - expected_switch) < 1e-6)
        if not good:
            self.mode[tls_id] = "FALLBACK_FIXED"
            self.failures.append({"tls": tls_id, "time_s": view.time_s, "command": EXTEND,
                                  "expected_next_switch": expected_switch,
                                  "observed_next_switch": view.next_switch_s, "observed_phase": view.phase})
        return ok and good
