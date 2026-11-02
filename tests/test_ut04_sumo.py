"""UT-04 multi-agent prototype: real SUMO runs (marker `sumo`)."""

import csv
import subprocess

import pytest

from multi_agent.config import ControllerConfig
from multi_agent.coordinator import SimulationCoordinator, ut01_runner
from multi_agent.topology import load_topology
from queue_prediction import data

ROUTE = data.PROJECT_ROOT / "data" / "routes" / "high_seed42.rou.xml"
pytestmark = pytest.mark.sumo


def run(mode, tmp_path, end=900, scenario="high"):
    coord = SimulationCoordinator(ControllerConfig(mode), scenario, 42, ROUTE, tmp_path / mode, end_s=end,
                                  log_every_s=0)
    return coord, coord.run()


def segments(trace, tls):
    """[(phase, duration_s)] of consecutive phases from phase_trace.csv (state applied during [t-1, t))."""
    with open(trace, encoding="utf-8") as fh:
        phases = [int(r[tls]) for r in csv.DictReader(fh)]
    out, start = [], 0
    for i in range(1, len(phases) + 1):
        if i == len(phases) or phases[i] != phases[start]:
            out.append((phases[start], i - start))
            start = i
    return out


def test_fixed_mode_does_not_interfere_with_baseline(tmp_path):
    coord, summary = run("fixed", tmp_path, end=600)
    assert summary["completed"] and coord.commands_sent == 0 and summary["switches_applied"] == 0
    # Plain SUMO with the identical UT-01 command line, but no TraCI client at all.
    plain = tmp_path / "plain"
    plain.mkdir()
    cmd = ut01_runner.sumo_command(coord.scenario_cfg, 42, ROUTE, plain, 0)
    i = cmd.index("--remote-port")
    del cmd[i:i + 2]
    subprocess.run(cmd, check=True, capture_output=True)
    for name in ("tripinfo.xml", "summary.xml"):
        assert ut01_runner.normalized_hash(tmp_path / "fixed" / name) == ut01_runner.normalized_hash(plain / name)


def test_reactive_control_switches_through_legal_yellow_and_all_red(tmp_path):
    coord, summary = run("reactive", tmp_path)
    assert summary["completed"] and summary["switches_applied"] > 0
    assert summary["supervisor_verification_failures"] == [] and summary["collisions"] == 0
    assert summary["green_terminations"]["AGENT"] == summary["switches_applied"]
    topo = load_topology()
    for tls in topo:
        segs = segments(tmp_path / "reactive" / "phase_trace.csv", tls)
        for (p, d), (q, _) in zip(segs, segs[1:]):
            assert q == (p + 1) % 6, f"{tls}: illegal jump {p}->{q}"     # never green -> green directly
        for p, d in segs[1:-1]:                                            # complete inner segments
            kind = topo[tls].phases[p].kind
            if kind == "yellow":
                assert d == 3
            elif kind == "all_red":
                assert d == 2
            else:
                assert 10 <= d <= 30 and d % 5 == 0, f"{tls}: green of {d} s"
    # Every sampled lane signal state stayed inside the frozen model's training support.
    assert summary["forecast_valid_pct_after_warmup"] == 100.0


@pytest.mark.parametrize("mode", ["predictive", "cooperative"])
def test_prediction_aware_modes_run_with_valid_forecasts(tmp_path, mode):
    coord, summary = run(mode, tmp_path)
    assert summary["completed"] and summary["supervisor_verification_failures"] == []
    assert summary["forecast_valid_pct_after_warmup"] == 100.0
    assert summary["reactive_fallback_pct_after_warmup"] == 0.0 or mode == "cooperative"
    assert summary["forecast_status_counts"]["COLD_START"] == 4 * 12      # t = 10 ... 120 s
    if mode == "cooperative":
        assert summary["messages"]["delivered"] > 0 and summary["messages"].get("rejected", 0) == 0
        assert summary["epochs_with_neighbor_messages_pct"] > 50
