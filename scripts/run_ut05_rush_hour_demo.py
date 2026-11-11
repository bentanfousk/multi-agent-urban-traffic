"""Scenario 1 demo wrapper (rush hour, UT-04 network): sumo-gui with the UT-05 view options.

UT-04's scripts/run_multi_agent.py is accepted work and cannot take the new view options, so this thin
wrapper runs the same control through the UT-05 ExtendedCoordinator: UT-04 network and signal program,
UT-04 high-demand route file (results/ut04/routes/high_seed<seed>.rou.xml, read-only), same config defaults.
Output goes to results/ut05/demo/rush_hour/ (never to results/ut04/).

Usage:
    python scripts/run_ut05_rush_hour_demo.py --mode cooperative --seed 50 --real-world
    python scripts/run_ut05_rush_hour_demo.py --mode fixed --seed 50 --real-world
"""

import argparse
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
os.environ.setdefault("LOKY_MAX_CPU_COUNT", str(os.cpu_count() or 1))
PROJECT_ROOT = Path(__file__).resolve().parent.parent
for p in (PROJECT_ROOT / "src", PROJECT_ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


def main(argv=None):
    from ut05.demo_cli import add_view_args, view_options
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", default="cooperative", choices=["cooperative", "fixed", "reactive"])
    ap.add_argument("--seed", type=int, default=50)
    ap.add_argument("--begin", type=int, default=1200, help="fast-forward until this time (queues have built up)")
    ap.add_argument("--end", type=int, default=None)
    ap.add_argument("--screenshot-at", nargs="*", type=int, default=[])
    add_view_args(ap)
    a = ap.parse_args(argv)
    from ut05.config import UT05Config
    from ut05.coordinator import ExtendedCoordinator
    route = PROJECT_ROOT / "results" / "ut04" / "routes" / f"high_seed{a.seed}.rou.xml"
    out = PROJECT_ROOT / "results" / "ut05" / "demo" / "rush_hour" / f"high_seed{a.seed}_{a.mode}"
    print(f"Rush hour demo: {a.mode} | high demand seed {a.seed} | fast-forward to {a.begin} s")
    s = ExtendedCoordinator(UT05Config(mode=a.mode), "high", a.seed, route, out, end_s=a.end, gui=True,
                            gui_delay_ms=a.gui_delay, log_every_s=300, verbose=False,
                            demo=view_options(a, out, show_from_s=a.begin, track=False, bounds=(-120, -90, 420, 390),
                                              label_xy=(-100, 360), screenshot_at=tuple(a.screenshot_at))).run()
    print({k: s.get(k) for k in ("completed", "error", "switches_applied", "mean_waiting_time_s")})
    return 0 if s.get("completed") else 1


if __name__ == "__main__":
    sys.exit(main())
