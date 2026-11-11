"""UT-05 part A: emergency vehicles. Matched-seed comparison of controllers on ambulance routes.

Every controller runs on the SAME merged route file (UT-01 vehicles + 8 ambulances at fixed times)
for a given scenario and seed; the SHA-256 is checked before each run.

Usage (from the project root):
    python scripts/run_ut05_emergency.py --jobs 6                       # medium+high x seeds 50-54 x 4 modes
    python scripts/run_ut05_emergency.py --smoke                        # seed 47, 1200 s, priority only
    python scripts/run_ut05_emergency.py --demo --mode priority --scenario high --seed 50   # sumo-gui

Outputs: results/ut05/emergency/<tag>/<scenario>/seed_<seed>/<mode>/ (+ runs.csv, ambulances.csv)
"""

import argparse
import hashlib
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

sys.dont_write_bytecode = True
os.environ.setdefault("LOKY_MAX_CPU_COUNT", str(os.cpu_count() or 1))  # silence loky wmic probe
PROJECT_ROOT = Path(__file__).resolve().parent.parent
for p in (PROJECT_ROOT / "src", PROJECT_ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

MODES = ["fixed", "reactive", "cooperative", "priority"]
SCENARIOS = ["medium", "high"]
SEEDS = [50, 51, 52, 53, 54]
OUT = PROJECT_ROOT / "results" / "ut05" / "emergency"


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run_one(mode, scenario, seed, route, route_hash, out_dir, end_s, gui=False, log_every=0, verbose=False, demo=None,
            gui_delay_ms=100):
    from ut05.config import UT05Config
    from ut05.coordinator import ExtendedCoordinator
    if sha256(route) != route_hash:
        raise RuntimeError(f"route file changed between modes: {route}")
    coord = ExtendedCoordinator(UT05Config(mode=mode), scenario, seed, route, out_dir, end_s=end_s, gui=gui,
                                log_every_s=log_every, verbose=verbose, demo=demo, gui_delay_ms=gui_delay_ms)
    return coord.run()


def main(argv=None):
    from ut05.routes import emergency_route
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--modes", nargs="+", default=MODES, choices=MODES)
    ap.add_argument("--scenarios", nargs="+", default=SCENARIOS, choices=SCENARIOS)
    ap.add_argument("--seeds", nargs="+", type=int, default=SEEDS)
    ap.add_argument("--end", type=int, default=None)
    ap.add_argument("--tag", default=None)
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--smoke", action="store_true", help="seed 47, medium, 1200 s, priority + cooperative")
    ap.add_argument("--demo", action="store_true", help="one run in sumo-gui with live log")
    ap.add_argument("--mode", default="priority", choices=MODES)
    ap.add_argument("--scenario", default="high", choices=SCENARIOS)
    ap.add_argument("--seed", type=int, default=50)
    ap.add_argument("--begin", type=int, default=580,
                    help="demo: fast-forward (no GUI delay) until this time; default 580 = 20 s before the first "
                         "ambulance departs (600 s). Traffic before it is still simulated, so the scene is realistic")
    ap.add_argument("--no-track", action="store_true", help="demo: do not follow the ambulance with the camera")
    ap.add_argument("--screenshot-at", nargs="*", type=int, default=[], help="demo: save GUI screenshots at these times")
    from ut05.demo_cli import add_view_args, view_options
    add_view_args(ap)
    a = ap.parse_args(argv)

    if a.demo:
        route = emergency_route(a.scenario, a.seed)
        out = OUT / "demo" / f"{a.scenario}_seed{a.seed}_{a.mode}"
        print(f"UT-05 demo: {a.mode} | {a.scenario} seed {a.seed} | {route.name}. Ambulances are RED "
              f"(departures 600, 900, ..., 2700 s).")
        demo = view_options(a, out, show_from_s=a.begin, track=not a.no_track, screenshot_at=tuple(a.screenshot_at))
        s = run_one(a.mode, a.scenario, a.seed, route, sha256(route), out, a.end, gui=True, log_every=300,
                    verbose=True, demo=demo, gui_delay_ms=a.gui_delay)
        print({k: s.get(k) for k in ("completed", "emergency_extensions_sent", "supervisor_vetoes")})
        return 0
    if a.smoke:
        a.scenarios, a.seeds, a.end, a.modes = ["medium"], [47], a.end or 1200, ["cooperative", "priority"]
    tag = a.tag or ("smoke" if a.smoke else "full")
    root = OUT / tag
    root.mkdir(parents=True, exist_ok=True)
    jobs = []
    routes = {}
    for scenario in a.scenarios:
        for seed in a.seeds:
            route = emergency_route(scenario, seed)
            routes[(scenario, seed)] = (route, sha256(route))
            for mode in a.modes:
                out = root / scenario / f"seed_{seed}" / mode
                done = out / "summary.json"
                if done.is_file() and not a.overwrite and json.loads(done.read_text())["completed"]:
                    continue
                jobs.append((mode, scenario, seed, route, routes[(scenario, seed)][1], out, a.end))
    print(f"{len(jobs)} runs to execute ({tag}), {a.jobs} parallel", flush=True)
    failures = []
    with ProcessPoolExecutor(max_workers=a.jobs) as pool:
        futures = {pool.submit(run_one, *job): job for job in jobs}
        for f in as_completed(futures):
            mode, scenario, seed = futures[f][:3]
            try:
                s = f.result()
                print(f"  {scenario:<7} seed {seed} {mode:<11} {'ok' if s['completed'] else 'FAILED ' + str(s['error'])}"
                      f" ext={s.get('emergency_extensions_sent')} ({s.get('wall_clock_s')} s)", flush=True)
                if not s["completed"]:
                    failures.append((mode, scenario, seed, s.get("error")))
            except Exception as exc:
                failures.append((mode, scenario, seed, repr(exc)))
                print(f"  {scenario} seed {seed} {mode} ERROR {exc!r}", flush=True)
    from ut05.analysis import summarise_emergency
    summarise_emergency(root, a.scenarios, a.seeds, a.modes,
                        {f"{s}_seed{d}": {"file": str(p.relative_to(PROJECT_ROOT)), "sha256": h}
                         for (s, d), (p, h) in routes.items()}, failures)
    print(f"done; failures: {len(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
