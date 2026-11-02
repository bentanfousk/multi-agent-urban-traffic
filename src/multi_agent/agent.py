"""IntersectionAgent: local state, four lane histories, forecast adapter, policy,
neighbour messages and diagnostics for one signalised junction.

The agent never touches TraCI. The coordinator feeds it observations and turns
its requests into commands only after the safety supervisor approves them.
"""

from collections import Counter
from dataclasses import dataclass

from queue_prediction.features import LaneFeatureBuffer

from .communication import NeighborMessage
from .prediction import DISABLED, ForecastResult
from .policies import PolicyInput


@dataclass(frozen=True)
class AgentDecision:
    sim_time_s: int
    agent: str
    phase: int
    green_group: str | None
    green_elapsed_s: int | None
    queue: dict             # group -> stopped vehicles
    vehicles: dict          # group -> vehicles
    predicted: dict         # group -> sum of forecasts, or None
    forecast_status: str
    requested: str
    policy_reason: str
    used_forecast: bool
    fallback_reason: str
    served_score: float | None
    waiting_score: float | None
    messages_used: int


class IntersectionAgent:
    def __init__(self, intersection, policy, adapter, config):
        self.id = intersection.tls_id
        self.intersection = intersection
        self.policy = policy
        self.adapter = adapter          # None when forecasting is disabled
        self.config = config
        self.buffers = [LaneFeatureBuffer(lane.lane_id, lane.link_indices) for lane in intersection.lanes]
        self.latest = {}                # lane_id -> (queue, vehicles) at the last 10 s sample
        self.forecast = ForecastResult(0, DISABLED)
        self.state = None
        self.diagnostics = Counter()

    # ---------------------------------------------------------------- perception
    def observe_step(self, t, lane_readings, tls_state):
        """Every 1 s step, before observe_sample of the same t (UT-03 buffer contract)."""
        self.state = tls_state
        for b in self.buffers:
            b.on_step(t, lane_readings[b.lane_id].vehicle_ids, tls_state)

    def observe_sample(self, t, lane_readings):
        for b in self.buffers:
            r = lane_readings[b.lane_id]
            b.on_sample(t, r.halting, r.vehicles, r.mean_speed)
            self.latest[b.lane_id] = (r.halting, r.vehicles)

    # ---------------------------------------------------------------- decision
    def update_forecast(self, t):
        if self.adapter is None:
            self.forecast = ForecastResult(t, DISABLED)
        else:
            self.forecast = self.adapter.forecast(t, self.buffers)
        self.diagnostics[f"forecast_{self.forecast.status}"] += 1
        return self.forecast

    def green_group(self, phase):
        p = self.intersection.green_phases.get(phase)
        return p.group if p else None

    def decide(self, t, view, messages=()):
        self.update_forecast(t)
        group = self.green_group(view.phase)
        out = self.policy.decide(PolicyInput(self.intersection, group, dict(self.latest), self.forecast,
                                             tuple(messages)))
        self.diagnostics[f"request_{out.action}"] += 1
        if out.fallback_reason:
            self.diagnostics["fallback"] += 1
        per_group = {g: [lane.lane_id for lane in self.intersection.lanes_in(g)] for g in ("NS", "EW")}
        predicted = ({g: round(sum(self.forecast.values[l] for l in ids), 3) for g, ids in per_group.items()}
                     if self.forecast.valid else None)
        return AgentDecision(
            t, self.id, view.phase, group, view.elapsed_s if group else None,
            {g: sum(self.latest[l][0] for l in ids) for g, ids in per_group.items()},
            {g: sum(self.latest[l][1] for l in ids) for g, ids in per_group.items()},
            predicted, self.forecast.status, out.action, out.reason, out.used_forecast,
            out.fallback_reason, out.served_score, out.waiting_score, out.used_messages)

    # ---------------------------------------------------------------- communication
    def compose_messages(self, t, phase):
        """One message per neighbour, built only from this agent's own lanes and signal state."""
        group = self.green_group(phase)
        state = self.state or ""
        spill_at = self.config.coop_spill_ratio * self.config.saturation_queue_veh
        messages = []
        for nb in self.intersection.neighbors:
            down = next(lane for lane in self.intersection.lanes if lane.upstream_tls == nb)
            q, n = self.latest[down.lane_id]
            up_lane = next(mv.to_lane for lane in self.intersection.lanes for mv in lane.movements
                           if mv.downstream_tls == nb)
            pressure = 0.0
            for lane in self.intersection.lanes:
                for mv in lane.movements:
                    if mv.to_lane == up_lane and state and state[mv.link_index] in "Gg":
                        pressure += self.latest[lane.lane_id][0] / len(lane.movements)
            messages.append(NeighborMessage(
                self.id, nb, t, down.lane_id, q, n, n >= spill_at,
                self.forecast.values.get(down.lane_id) if self.forecast.valid else None,
                up_lane, round(pressure, 4), group, self.forecast.valid))
        return messages
