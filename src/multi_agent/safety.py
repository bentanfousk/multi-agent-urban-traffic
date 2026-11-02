"""Independent signal safety supervisor.

It imports no policy and no forecaster, reads the signal state supplied by
the coordinator (not by the agent), and has the final say. Only one action can
ever be applied: end the current green by entering *its* verified yellow phase
(`Intersection.yellow_after`). SUMO then runs the programmed yellow, all-red
and next green, so the legal transition sequence is never shortened or skipped,
and a green can never be extended (HOLD lets the program end it at 30 s).

Verified SUMO behaviour (UT-04 probe, SUMO 1.28.0): `setPhase(tls, y)` issued
after the step to TraCI time T is applied during [T, T+1); the yellow lasts its
programmed 3 s, the all-red 2 s and the next green its full programmed 30 s.
"""

from collections import Counter
from dataclasses import dataclass

from .policies import ACTIONS, HOLD, SWITCH
from .topology import PROGRAM_ID

ADAPTIVE, FALLBACK_FIXED = "ADAPTIVE", "FALLBACK_FIXED"


@dataclass(frozen=True)
class SignalView:
    """Signal state of one TLS at TraCI time T, as observed by the coordinator."""
    time_s: int
    phase: int
    state: str
    program: str
    spent_s: float          # traci getSpentDuration
    next_switch_s: float    # traci getNextSwitch (absolute time)
    phase_start_s: int      # observed start of the current phase (coordinator history)

    @property
    def elapsed_s(self):
        return self.time_s - self.phase_start_s


@dataclass(frozen=True)
class Verdict:
    approved: str
    veto: str = ""           # empty when the request was approved as is
    command_phase: int | None = None


class SignalSafetySupervisor:
    def __init__(self, topology, config):
        self.topology = topology
        self.config = config
        self.mode = {j: ADAPTIVE for j in topology}
        self.locked_until = {j: -1 for j in topology}
        self.commanded_at = {}          # tls -> (T, expected phase)
        self.vetoes = Counter()
        self.failures = []

    # ---------------------------------------------------------------- incidents
    def report_collision(self, tls_id, t):
        """Freeze adaptive switching at the collision junction (all junctions if unknown).
        Teleports are logged by the coordinator but do not lock control: they signal jams, not crashes."""
        targets = [tls_id] if tls_id in self.topology else list(self.topology)
        for j in targets:
            self.locked_until[j] = max(self.locked_until[j], t + self.config.incident_lock_s)

    # ---------------------------------------------------------------- review
    def review(self, tls_id, request, view):
        """Approve or veto one request. Anything uncertain becomes HOLD (program continues)."""
        verdict = self._review(tls_id, request, view)
        if verdict.veto:
            self.vetoes[verdict.veto] += 1
        return verdict

    def _review(self, tls_id, request, view):
        if request not in ACTIONS:
            return Verdict(HOLD, "invalid_action")
        if request == HOLD:
            return Verdict(HOLD)
        inter = self.topology[tls_id]
        if self.config.mode == "fixed":
            return Verdict(HOLD, "fixed_mode_never_commands")
        if self.mode[tls_id] != ADAPTIVE:
            return Verdict(HOLD, "agent_in_fallback")
        if view.program != PROGRAM_ID:
            return Verdict(HOLD, "unexpected_program")
        green = inter.green_phases.get(view.phase)
        if green is None:
            return Verdict(HOLD, "not_in_green_phase")       # never restart or cut a yellow/all-red
        if view.state != green.state:
            return Verdict(HOLD, "state_mismatch")
        if abs(view.spent_s - view.elapsed_s) > 1e-6:
            return Verdict(HOLD, "timing_inconsistent")
        if view.time_s % self.config.decision_interval_s:
            return Verdict(HOLD, "off_decision_grid")
        if self.commanded_at.get(tls_id, (None,))[0] == view.time_s:
            return Verdict(HOLD, "duplicate_command")
        if view.time_s < self.locked_until[tls_id]:
            return Verdict(HOLD, "incident_lock")
        if view.elapsed_s < self.config.min_green_s:
            return Verdict(HOLD, "min_green")
        if view.next_switch_s - view.time_s <= 0:
            return Verdict(HOLD, "natural_end_of_green")      # program ends it this step anyway
        return Verdict(SWITCH, command_phase=inter.yellow_after(view.phase))

    def record_command(self, tls_id, t, phase):
        self.commanded_at[tls_id] = (t, phase)

    def verify(self, tls_id, view):
        """Called every step: a command issued at T must show its yellow at T + 1, else fall back."""
        t_cmd, expected = self.commanded_at.get(tls_id, (None, None))
        if t_cmd is None or view.time_s != t_cmd + 1:
            return True
        yellow = self.topology[tls_id].phases[expected]
        ok = view.phase == expected and view.state == yellow.state and view.program == PROGRAM_ID
        if not ok:
            self.mode[tls_id] = FALLBACK_FIXED
            self.failures.append({"tls": tls_id, "time_s": view.time_s, "expected_phase": expected,
                                  "observed_phase": view.phase, "observed_state": view.state})
        return ok
