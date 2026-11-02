"""UT-04 multi-agent prototype: unit tests (no SUMO process needed)."""

import json

import numpy as np
import pytest

from multi_agent import prediction
from multi_agent.agent import IntersectionAgent
from multi_agent.communication import CommunicationBroker, NeighborMessage
from multi_agent.config import ConfigError, ControllerConfig
from multi_agent.policies import (HOLD, SWITCH, CooperativePolicy, PolicyInput, PredictivePolicy,
                                  ReactivePolicy, make_policy)
from multi_agent.safety import FALLBACK_FIXED, SignalSafetySupervisor, SignalView
from multi_agent.topology import MAPPING_FILE, load_topology
from queue_prediction import data, latency

TOPO = load_topology()
NS_GREEN, EW_GREEN = "GGgrrrGGgrrr", "rrrGGgrrrGGg"


@pytest.fixture(scope="module")
def adapter():
    return prediction.FrozenForecastAdapter.from_package(38)


def filled_buffers(t=2000, junction="J1"):
    """Live buffers replayed from an accepted validation run (signal observed, not censored)."""
    buffers = latency.filled_buffers(data.load_raw_run("medium_seed45"), junction, t, "primary")
    for b in buffers:
        b.tracker.censored = False
    return buffers


def view(t=100, phase=0, start=80, state=NS_GREEN, program="baseline_fixed", next_switch=None, spent=None):
    return SignalView(t, phase, state, program, float(t - start if spent is None else spent),
                      float(start + 30 if next_switch is None else next_switch), start)


# ------------------------------------------------------------------ topology / mapping
def test_four_intersections_and_lane_mapping_match_accepted_config():
    mapping = json.loads(MAPPING_FILE.read_text(encoding="utf-8"))["intersections"]
    assert sorted(TOPO) == ["J1", "J2", "J3", "J4"]
    for j, inter in TOPO.items():
        expected = {e["lane"]: (e["group"], tuple(sorted(e["tls_link_indices"])))
                    for e in mapping[j]["incoming_lanes"]}
        assert {l.lane_id: (l.group, l.link_indices) for l in inter.lanes} == expected
        assert len(inter.lanes_in("NS")) == len(inter.lanes_in("EW")) == 2
    assert {j: i.neighbors for j, i in TOPO.items()} == {
        "J1": ("J2", "J3"), "J2": ("J1", "J4"), "J3": ("J1", "J4"), "J4": ("J2", "J3")}
    n1 = TOPO["J1"].lane("N1_to_J1_0")
    assert [(m.link_index, m.direction, m.to_lane, m.downstream_tls) for m in n1.movements] == [
        (0, "r", "J1_to_W1_0", None), (1, "s", "J1_to_J3_0", "J3"), (2, "l", "J1_to_J2_0", "J2")]
    assert TOPO["J2"].lane("J1_to_J2_0").upstream_tls == "J1"


def test_phase_mapping_is_the_verified_program():
    for inter in TOPO.values():
        assert [(p.index, p.name, p.duration_s, p.kind, p.group) for p in inter.phases] == [
            (0, "NS_green", 30, "green", "NS"), (1, "NS_yellow", 3, "yellow", "NS"),
            (2, "all_red_1", 2, "all_red", None), (3, "EW_green", 30, "green", "EW"),
            (4, "EW_yellow", 3, "yellow", "EW"), (5, "all_red_2", 2, "all_red", None)]
        assert inter.yellow_after(0) == 1 and inter.yellow_after(3) == 4
        with pytest.raises(ValueError):
            inter.yellow_after(1)


def test_config_validated_against_program():
    ControllerConfig("reactive").validate(TOPO)
    for bad in (dict(max_green_s=40), dict(decision_interval_s=5), dict(min_green_s=0),
                dict(mode="rl"), dict(forecast_weight=1.5)):
        with pytest.raises(ConfigError):
            ControllerConfig(**{"mode": "reactive", **bad}).validate(TOPO)


def test_four_agents_created_with_their_own_lane_buffers(adapter):
    cfg = ControllerConfig("predictive").validate(TOPO)
    agents = {j: IntersectionAgent(i, make_policy(cfg), adapter, cfg) for j, i in TOPO.items()}
    assert len(agents) == 4
    for j, a in agents.items():
        assert [(b.lane_id, b.tracker.link_indices) for b in a.buffers] == [
            (l.lane_id, l.link_indices) for l in TOPO[j].lanes]


# ------------------------------------------------------------------ safety supervisor
def supervisor(mode="reactive", **kw):
    return SignalSafetySupervisor(TOPO, ControllerConfig(mode, **kw).validate(TOPO))


def test_switch_approved_only_into_the_matching_yellow():
    s = supervisor()
    assert s.review("J1", SWITCH, view(100, 0, 80)).command_phase == 1
    assert s.review("J1", SWITCH, view(100, 3, 85, EW_GREEN)).command_phase == 4
    assert s.review("J1", HOLD, view()).approved == HOLD
    v = s.review("J1", "EXTEND", view())
    assert v.approved == HOLD and v.veto == "invalid_action"


def test_minimum_green_enforced():
    s = supervisor(min_green_s=10)
    assert s.review("J1", SWITCH, view(100, 0, 95)).veto == "min_green"      # 5 s of green
    assert s.review("J1", SWITCH, view(110, 0, 95)).approved == SWITCH       # 15 s of green


@pytest.mark.parametrize("phase, state", [(1, "yyyrrryyyrrr"), (2, "rrrrrrrrrrrr"), (4, "rrryyyrrryyy"),
                                          (5, "rrrrrrrrrrrr")])
def test_yellow_and_all_red_are_never_cut_or_restarted(phase, state):
    v = supervisor().review("J1", SWITCH, view(100, phase, 99, state))
    assert v.approved == HOLD and v.veto == "not_in_green_phase"


def test_uncertain_conditions_become_hold():
    s = supervisor()
    assert s.review("J1", SWITCH, view(100, 0, 70, next_switch=100)).veto == "natural_end_of_green"
    assert s.review("J1", SWITCH, view(105, 0, 80)).veto == "off_decision_grid"
    assert s.review("J1", SWITCH, view(program="0")).veto == "unexpected_program"
    assert s.review("J1", SWITCH, view(state=EW_GREEN)).veto == "state_mismatch"
    assert s.review("J1", SWITCH, view(spent=3)).veto == "timing_inconsistent"
    s.report_collision("J1", 90)
    assert s.review("J1", SWITCH, view()).veto == "incident_lock"
    assert s.review("J2", SWITCH, view()).approved == SWITCH
    s.record_command("J2", 120, 1)
    assert s.review("J2", SWITCH, view(120, 0, 100)).veto == "duplicate_command"
    assert supervisor("fixed").review("J1", SWITCH, view()).veto == "fixed_mode_never_commands"


def test_failed_transition_verification_forces_fixed_time_fallback():
    s = supervisor()
    s.record_command("J3", 100, 1)
    assert s.verify("J3", view(101, 1, 100, "yyyrrryyyrrr"))
    s.record_command("J4", 100, 1)
    assert not s.verify("J4", view(101, 0, 80))                # still green: command not applied
    assert s.mode["J4"] == FALLBACK_FIXED and s.failures
    assert s.review("J4", SWITCH, view(120, 0, 100)).veto == "agent_in_fallback"


# ------------------------------------------------------------------ prediction adapter
def test_adapter_valid_forecast_matches_frozen_interface(adapter):
    buffers = filled_buffers()
    r = adapter.forecast(2000, buffers)
    assert r.valid and sorted(r.values) == sorted(b.lane_id for b in buffers)
    lanes, expected = adapter.forecaster.predict_buffers(buffers)
    np.testing.assert_array_equal([r.values[l] for l in lanes], expected)


def test_adapter_reports_cold_start_and_gaps_without_fabricating(adapter):
    cold = filled_buffers()
    cold[0].samples.clear()
    assert adapter.forecast(10, cold).status == prediction.COLD_START
    gap = filled_buffers()
    gap[1].samples.pop()
    gap[1].samples.append((99999, 0, 0, 13.89))
    assert adapter.forecast(10, gap).status == prediction.HISTORY_GAP
    censored = filled_buffers()
    censored[2].tracker.censored = True
    assert adapter.forecast(10, censored).status == prediction.SIGNAL_CENSORED


@pytest.mark.parametrize("signal_value, status", [
    (("green", 35), prediction.UNSUPPORTED_SIGNAL_STATE),   # extended green: never seen in training
    (("red", 3), prediction.UNSUPPORTED_SIGNAL_STATE),      # off-grid elapsed time
    (("yellow", 1), prediction.YELLOW_STATE),
])
def test_unknown_signal_states_fall_back_and_are_not_clamped(adapter, signal_value, status):
    buffers = filled_buffers()
    buffers[0].signal = signal_value
    r = adapter.forecast(2000, buffers)
    assert r.status == status and not r.valid and r.values == {}
    assert buffers[0].signal == signal_value          # input left untouched


def test_adapter_rejects_invalid_lane_configuration(adapter):
    assert adapter.forecast(2000, filled_buffers()[:3]).status == prediction.INVALID_CONFIGURATION
    mixed = filled_buffers()[:3] + filled_buffers(junction="J2")[:1]
    assert adapter.forecast(2000, mixed).status == prediction.INVALID_CONFIGURATION


# ------------------------------------------------------------------ policies
def lanes(ns=(0, 0), ew=(0, 0)):
    out = {}
    for group, (q, n) in (("NS", ns), ("EW", ew)):
        for lane in TOPO["J1"].lanes_in(group):
            out[lane.lane_id] = (q, n)
    return out


def test_reactive_hysteresis_and_prediction_fallback():
    cfg = ControllerConfig("predictive", switch_threshold_veh=4)
    invalid = prediction.ForecastResult(100, prediction.COLD_START)
    inp = PolicyInput(TOPO["J1"], "NS", lanes(ns=(0, 2), ew=(4, 4)), invalid)   # served 4, waiting 8
    assert ReactivePolicy(cfg).decide(inp).action == SWITCH
    small = PolicyInput(TOPO["J1"], "NS", lanes(ns=(0, 3), ew=(4, 4)), invalid)  # served 6, waiting 8
    assert ReactivePolicy(cfg).decide(small).action == HOLD
    out = PredictivePolicy(cfg).decide(inp)
    assert out.action == SWITCH and not out.used_forecast and out.fallback_reason == "forecast_COLD_START"
    assert ReactivePolicy(cfg).decide(PolicyInput(TOPO["J1"], None, lanes(), invalid)).action == HOLD


def test_predictive_uses_forecast_and_saturation_guard():
    cfg = ControllerConfig("predictive", switch_threshold_veh=4, forecast_weight=0.5)
    ids = {l.lane_id: l.group for l in TOPO["J1"].lanes}
    values = {l: (0.0 if g == "NS" else 10.0) for l, g in ids.items()}
    fc = prediction.ForecastResult(100, prediction.VALID, values)
    out = PredictivePolicy(cfg).decide(PolicyInput(TOPO["J1"], "NS", lanes(ns=(0, 2), ew=(2, 2)), fc))
    # served = 2*(0.5*2 + 0.5*0) = 2 ; waiting = 2*(0.5*2 + 0.5*10) = 12
    assert out.used_forecast and out.served_score == 2 and out.waiting_score == 12 and out.action == SWITCH
    ew = [l for l, g in ids.items() if g == "EW"]
    sat = prediction.ForecastResult(100, prediction.VALID, values, frozenset(ew))
    out = PredictivePolicy(cfg).decide(PolicyInput(TOPO["J1"], "NS", lanes(ns=(0, 2), ew=(39, 39)), sat))
    assert out.waiting_score == 2 * (0.5 * 39 + 0.5 * 39)            # max(q, qhat) on saturated lanes
    # A forecast below the observed queue never cancels observed waiting vehicles (default floor)...
    low = prediction.ForecastResult(100, prediction.VALID, {l: 0.0 for l in ids})
    inp = PolicyInput(TOPO["J1"], "NS", lanes(ns=(0, 2), ew=(6, 6)), low)
    assert PredictivePolicy(cfg).decide(inp).waiting_score == 2 * 6
    # ...but does in the raw-forecast ablation; saturated lanes keep the max either way.
    raw = ControllerConfig("predictive", forecast_floor_observed=False)
    assert PredictivePolicy(raw).decide(inp).waiting_score == 2 * (0.5 * 6)
    sat_low = prediction.ForecastResult(100, prediction.VALID, {l: 0.0 for l in ids}, frozenset(ew))
    out = PredictivePolicy(raw).decide(PolicyInput(TOPO["J1"], "NS", lanes(ns=(0, 2), ew=(39, 39)), sat_low))
    assert out.waiting_score == 2 * 39


def test_cooperative_without_messages_equals_predictive_and_with_spillback_penalises():
    cfg = ControllerConfig("cooperative", switch_threshold_veh=4)
    fc = prediction.ForecastResult(100, prediction.COLD_START)
    inp = PolicyInput(TOPO["J1"], "NS", lanes(ns=(0, 2), ew=(3, 3)), fc)
    alone = CooperativePolicy(cfg).decide(inp)
    assert alone.action == ReactivePolicy(cfg).decide(inp).action == HOLD   # served 4 vs waiting 6
    assert "no_neighbor_messages" in alone.fallback_reason or alone.fallback_reason.startswith("forecast_")
    # J3 reports spillback on J1_to_J3_0, fed by J1's N1 straight (NS) and J2_to_J1 left + W1 right (EW).
    spill = NeighborMessage("J3", "J1", 90, "J1_to_J3_0", 35, 37, True, None, "J3_to_J1_0", 0.0, "EW", False)
    coop = CooperativePolicy(cfg).decide(PolicyInput(TOPO["J1"], "NS", inp.lanes, fc, (spill,)))
    assert coop.used_messages == 1 and coop.coop_terms["blocking"] == {"NS": 1 / 3, "EW": 2 / 3}


# ------------------------------------------------------------------ communication
def test_messages_delivered_one_epoch_later_to_neighbours_only(adapter):
    cfg = ControllerConfig("cooperative").validate(TOPO)
    agent = IntersectionAgent(TOPO["J1"], make_policy(cfg), adapter, cfg)
    agent.latest = {l.lane_id: (2, 5) for l in TOPO["J1"].lanes}
    agent.state = NS_GREEN
    msgs = agent.compose_messages(100, 0)
    assert [(m.receiver, m.downstream_lane, m.upstream_lane) for m in msgs] == [
        ("J2", "J2_to_J1_0", "J1_to_J2_0"), ("J3", "J3_to_J1_0", "J1_to_J3_0")]
    # J1_to_J2 is fed by N1 left (NS, green), J3_to_J1 right (NS, green), W1 straight (EW, red)
    assert msgs[0].outflow_pressure == pytest.approx(2 / 3 + 2 / 3, abs=1e-4)   # stored to 4 d.p.
    broker = CommunicationBroker({j: i.neighbors for j, i in TOPO.items()}, 10)
    bogus = NeighborMessage("J1", "J4", 100, "x", 0, 0, False, None, "y", 0.0, None, False)
    broker.publish(msgs + [bogus])
    assert broker.stats["rejected"] == 1
    assert broker.deliver("J2", 100) == []                       # same epoch: not yet visible
    assert broker.deliver("J2", 110) == [msgs[0]]
    assert broker.deliver("J4", 110) == []
    assert broker.deliver("J3", 130) == []                       # stale mail discarded
