"""Run the UT-04 multi-agent traffic-signal prototype for one scenario and seed.

Usage (from the project root):
    python scripts/run_multi_agent.py --mode reactive --scenario medium --seed 47
    python scripts/run_multi_agent.py --mode cooperative --scenario asymmetric --seed 47 --gui

Routes: an existing accepted route file is used when one exists for the
scenario/seed (data/routes/<scenario>_seed<seed>.rou.xml, seeds 42-46).
Other seeds are generated ONCE with the unchanged UT-01 generator into
results/ut04/routes/ and then reused by every controller mode.
"""

import argparse
import sys
from pathlib import Path

sys.dont_write_bytecode = True
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from multi_agent.config import MODES, ControllerConfig  # noqa: E402
from multi_agent.coordinator import SimulationCoordinator, ut01_routes  # noqa: E402

UT04_ROUTES = PROJECT_ROOT / "results" / "ut04" / "routes"


def route_for(scenario, seed):
    accepted = PROJECT_ROOT / "data" / "routes" / f"{scenario}_seed{seed}.rou.xml"
    if accepted.is_file():
        return accepted
    path = UT04_ROUTES / f"{scenario}_seed{seed}.rou.xml"
    if not path.is_file():
        UT04_ROUTES.mkdir(parents=True, exist_ok=True)
        ut01_routes.generate(scenario, seed, path)
    return path


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=MODES, default="reactive")
    ap.add_argument("--scenario", choices=ut01_routes.SCENARIOS, default="medium")
    ap.add_argument("--seed", type=int, default=47)
    ap.add_argument("--end", type=int, default=None, help="simulation end time in s (default: scenario, 4200)")
    ap.add_argument("--output", type=Path, default=None,
                    help="run directory (default results/ut04/runs/<scenario>_seed<seed>_<mode>)")
    ap.add_argument("--gui", action="store_true", help="launch sumo-gui for a live demonstration")
    ap.add_argument("--gui-delay", type=int, default=100, help="sumo-gui delay per step in ms")
    ap.add_argument("--log-every", type=int, default=300, help="print agent status every N simulated seconds")
    ap.add_argument("--verbose", action="store_true", help="also print every applied SWITCH")
    ap.add_argument("--no-shadow-forecast", action="store_true",
                    help="do not compute (unused) forecasts in fixed/reactive modes")
    ap.add_argument("--min-green", type=int, default=10)
    ap.add_argument("--threshold", type=float, default=4.0, help="switch hysteresis in vehicles")
    return ap.parse_args(argv)


def main(argv=None):
    a = parse_args(argv)
    if a.log_every % 10:
        raise SystemExit("--log-every must be a multiple of the 10 s decision interval")
    config = ControllerConfig(mode=a.mode, min_green_s=a.min_green, switch_threshold_veh=a.threshold,
                              shadow_forecast=not a.no_shadow_forecast)
    route = route_for(a.scenario, a.seed)
    out = a.output or PROJECT_ROOT / "results" / "ut04" / "runs" / f"{a.scenario}_seed{a.seed}_{a.mode}"
    print(f"UT-04 {a.mode} control | scenario {a.scenario} seed {a.seed} | route {route.name} | output {out}")
    summary = SimulationCoordinator(config, a.scenario, a.seed, route, out, end_s=a.end, gui=a.gui,
                                    gui_delay_ms=a.gui_delay, log_every_s=a.log_every,
                                    verbose=a.verbose).run()
    if not summary["completed"]:
        print(f"RUN FAILED: {summary['error']}")
        return 1
    keys = ["trips_completed", "mean_waiting_time_s", "mean_time_loss_s", "mean_lane_queue_veh",
            "max_lane_queue_veh", "teleports", "collisions", "switches_applied", "forecast_valid_pct_after_warmup",
            "reactive_fallback_pct", "wall_clock_s"]
    print("summary: " + ", ".join(f"{k}={summary.get(k)}" for k in keys))
    return 0


if __name__ == "__main__":
    sys.exit(main())
