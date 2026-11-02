"""Deterministic decision policies. Each returns a *request* (HOLD or SWITCH);
the SignalSafetySupervisor decides what is actually applied.

Notation at decision epoch t, green group g, other group h:
    q_l  stopped vehicles on lane l (SUMO halting count)
    n_l  vehicles on lane l
    served  S_g = sum_{l in g} n_l           every vehicle still able to use the current green
    waiting W_h = sum_{l in h} q_l           vehicles stopped at the red
    SWITCH  iff  gap  or  W_h - S_g >= theta   (hysteresis theta)
    gap = no vehicle on the green lanes and >= 1 stopped vehicle on the red lanes (OBSERVED
          values in every policy, so a small non-zero forecast cannot mask an empty green)
Predictive and cooperative policies replace S_g and W_h by forecast-informed scores.
Minimum green is NOT checked here; it is enforced independently by the supervisor.
"""

from dataclasses import dataclass, field

HOLD, SWITCH = "HOLD", "SWITCH"
ACTIONS = (HOLD, SWITCH)


@dataclass(frozen=True)
class PolicyInput:
    intersection: object          # topology.Intersection
    green_group: str | None       # None while yellow / all-red
    lanes: dict                   # lane_id -> (queue, vehicles) at this epoch
    forecast: object              # prediction.ForecastResult
    messages: tuple = ()          # NeighborMessage from the previous epoch


@dataclass(frozen=True)
class PolicyOutput:
    action: str
    reason: str
    served_score: float | None = None
    waiting_score: float | None = None
    used_forecast: bool = False
    fallback_reason: str = ""
    used_messages: int = 0
    coop_terms: dict = field(default_factory=dict)


def _other(group):
    return "EW" if group == "NS" else "NS"


def reactive_scores(inp):
    """(S_g, W_h) from observed vehicles on the green lanes and stopped vehicles on the red lanes."""
    g = inp.green_group
    h = _other(g)
    served = sum(inp.lanes[l.lane_id][1] for l in inp.intersection.lanes_in(g))
    waiting = sum(inp.lanes[l.lane_id][0] for l in inp.intersection.lanes_in(h))
    return float(served), float(waiting)


def observed_gap(inp):
    """True when the green lanes hold no vehicle while a red lane holds a stopped vehicle."""
    served, waiting = reactive_scores(inp)
    return served == 0 and waiting > 0


def switch_rule(served, waiting, threshold, gap):
    if gap:
        return SWITCH, "served_group_empty"
    if waiting - served >= threshold:
        return SWITCH, "opposing_demand_exceeds_threshold"
    return HOLD, "served_demand_sufficient"


class FixedTimePolicy:
    name = "fixed"

    def decide(self, inp):
        return PolicyOutput(HOLD, "fixed_time_program")


class ReactivePolicy:
    name = "reactive"

    def __init__(self, config):
        self.config = config

    def decide(self, inp, fallback_reason=""):
        if inp.green_group is None:
            return PolicyOutput(HOLD, "transition_in_progress", fallback_reason=fallback_reason)
        served, waiting = reactive_scores(inp)
        action, reason = switch_rule(served, waiting, self.config.switch_threshold_veh, observed_gap(inp))
        return PolicyOutput(action, reason, served, waiting, fallback_reason=fallback_reason)


class PredictivePolicy(ReactivePolicy):
    """Blend observed and anticipated queues; reactive whenever the forecast is not VALID.

    P_l = max(q_l, qhat_l)  (default, config.forecast_floor_observed=True)
    S_g = sum_g (1-lambda) n_l + lambda P_l      W_h = sum_h (1-lambda) q_l + lambda P_l

    Why the observed floor: the frozen model forecasts the queue under CONTINUATION OF
    THE FIXED-TIME PLAN. For a red lane whose fixed-time green is imminent it therefore
    predicts a small queue (the plan would serve it), although the agent may not give
    that green. A forecast below the observed queue is thus not evidence of lower need,
    and is used only to anticipate growth. With the floor disabled, P_l = qhat_l except
    on saturated lanes (q_l >= 38), where max(q_l, qhat_l) is always applied because
    the model underpredicts there (UT-03 test bias -4.96 vehicles).
    """
    name = "predictive"

    def anticipated(self, inp, lane_id):
        q = inp.lanes[lane_id][0]
        qhat = inp.forecast.values[lane_id]
        if self.config.forecast_floor_observed or lane_id in inp.forecast.saturated_lanes:
            return max(q, qhat)
        return qhat

    def predictive_scores(self, inp):
        lam = self.config.forecast_weight
        g = inp.green_group
        h = _other(g)
        served = sum((1 - lam) * inp.lanes[l.lane_id][1] + lam * self.anticipated(inp, l.lane_id)
                     for l in inp.intersection.lanes_in(g))
        waiting = sum((1 - lam) * inp.lanes[l.lane_id][0] + lam * self.anticipated(inp, l.lane_id)
                      for l in inp.intersection.lanes_in(h))
        return served, waiting

    def decide(self, inp, fallback_reason=""):
        if inp.green_group is None:
            return PolicyOutput(HOLD, "transition_in_progress")
        if not inp.forecast.valid:
            return ReactivePolicy.decide(self, inp, fallback_reason=f"forecast_{inp.forecast.status}")
        served, waiting = self.predictive_scores(inp)
        action, reason = switch_rule(served, waiting, self.config.switch_threshold_veh, observed_gap(inp))
        return PolicyOutput(action, reason, served, waiting, used_forecast=True)


class CooperativePolicy(PredictivePolicy):
    """Predictive scores adjusted by previous-epoch neighbour messages.

    B_x = sum_{l in x} sum_{m in M(l), m feeds neighbour j} spill_j / |M(l)|   (downstream blocking)
    R_x = sum_{l in x, l comes from neighbour j} outflow_pressure_j            (upstream release)
    score_x <- score_x - beta * B_x + gamma * R_x
    Without valid messages the policy is exactly the predictive policy.
    """
    name = "cooperative"

    def adjustments(self, inp):
        by_sender = {m.sender: m for m in inp.messages}
        blocking, release = {"NS": 0.0, "EW": 0.0}, {"NS": 0.0, "EW": 0.0}
        for lane in inp.intersection.lanes:
            for mv in lane.movements:
                msg = by_sender.get(mv.downstream_tls)
                if msg is not None and msg.downstream_lane == mv.to_lane and msg.downstream_spillback:
                    blocking[lane.group] += 1.0 / len(lane.movements)
            msg = by_sender.get(lane.upstream_tls)
            if msg is not None and msg.upstream_lane == lane.lane_id:
                release[lane.group] += msg.outflow_pressure
        return blocking, release

    def decide(self, inp, fallback_reason=""):
        base = PredictivePolicy.decide(self, inp)
        if inp.green_group is None:
            return base
        if not inp.messages:
            return PolicyOutput(base.action, base.reason, base.served_score, base.waiting_score,
                                base.used_forecast, base.fallback_reason or "no_neighbor_messages")
        blocking, release = self.adjustments(inp)
        beta, gamma = self.config.coop_block_weight, self.config.coop_release_weight
        g, h = inp.green_group, _other(inp.green_group)
        served = base.served_score - beta * blocking[g] + gamma * release[g]
        waiting = base.waiting_score - beta * blocking[h] + gamma * release[h]
        action, reason = switch_rule(served, waiting, self.config.switch_threshold_veh, observed_gap(inp))
        return PolicyOutput(action, reason, served, waiting, base.used_forecast, base.fallback_reason,
                            len(inp.messages), {"blocking": blocking, "release": release})


def make_policy(config):
    return {"fixed": FixedTimePolicy, "reactive": ReactivePolicy, "predictive": PredictivePolicy,
            "cooperative": CooperativePolicy}[config.mode](*(() if config.mode == "fixed" else (config,)))
