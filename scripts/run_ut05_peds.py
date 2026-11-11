"""UT-05 part B: pedestrians on the sidewalk/crossing copy of the network (network/ut05_peds/).

All controllers run on the SAME pedestrian network, the SAME vehicle route file (UT-01 generator,
medium demand) and the SAME person file (randomTrips.py --pedestrians) for a given level and seed.
The ped-unaware baseline is UT-04 `cooperative` on the pedestrian network (pedestrians are only
observed and logged, never used). `ped_coop` adds the pedestrian policy and supervisor rules.

Usage (from the project root):
    python scripts/build_ut05_peds_network.py                       # once
    python scripts/run_ut05_peds.py --jobs 6                         # main comparison
    python scripts/run_ut05_peds.py --sweep --jobs 6                 # w_p trade-off (high level, seeds 50-52)
    python scripts/run_ut05_peds.py --demo --mode ped_coop --ped-level high --seed 50   # sumo-gui

Outputs: results/ut05/peds/<tag>/<ped_level>/seed_<seed>/<variant>/  (+ runs.csv, by_level_mode.csv)
"""

import argparse
import hashlib
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

sys.dont_write_bytecode = True
os.environ.setdefault("LOKY_MAX_CPU_COUNT", str(os.cpu_count() or 1))
PROJECT_ROOT = Path(__file__).resolve().parent.parent
for p in (PROJECT_ROOT / "src", PROJECT_ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

OUT = PROJECT_ROOT / "results" / "ut05" / "peds"
LEVELS = ["low", "high"]
SEEDS = [50, 51, 52, 53, 54]
VEHICLE_SCENARIO = "medium"
# variant -> (mode, config overrides)
VARIANTS = {"fixed": ("fixed", {}), "cooperative": ("cooperative", {}), "ped_coop": ("ped_coop", {})}
SWEEP_WEIGHTS = [0.0, 1.0, 3.0, 6.0]
SWEEP_X = [20, 30, 60]


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run_one(variant, mode, overrides, level, seed, routes, hashes, out_dir, end_s, gui=False, log_every=0,
            verbose=False, demo=None, green_ends=False, gui_delay_ms=100):
    from ut05.config import UT05Config
    from ut05.coordinator import ExtendedCoordinator
    from ut05.pedestrians import (GreenEndPedestrianMonitor, PedestrianMonitor, PedestrianSafetySupervisor,
                                  load_peds_network)
    if [sha256(r) for r in routes] != hashes:
        raise RuntimeError("route/person file changed between variants")
    net = load_peds_network()
    cfg = UT05Config(mode=mode, **overrides)
    sup = PedestrianSafetySupervisor if mode.startswith("ped_") else None
    coord = ExtendedCoordinator(cfg, VEHICLE_SCENARIO, seed, routes, out_dir, end_s=end_s, gui=gui,
                                log_every_s=log_every, verbose=verbose, network=net, supervisor_cls=sup,
                                ped_monitor=(GreenEndPedestrianMonitor if green_ends else PedestrianMonitor)(net),
                                demo=demo, gui_delay_ms=gui_delay_ms)
    s = coord.run()
    s["variant"], s["ped_level"] = variant, level
    return s


def main(argv=None):
    from ut05.pedestrians import PEDS_NET
    from ut05.routes import base_route, pedestrian_route
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--levels", nargs="+", default=LEVELS, choices=LEVELS)
    ap.add_argument("--seeds", nargs="+", type=int, default=SEEDS)
    ap.add_argument("--variants", nargs="+", default=list(VARIANTS), choices=list(VARIANTS))
    ap.add_argument("--end", type=int, default=None)
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--tag", default=None)
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--smoke", action="store_true", help="seed 47, high level, 1200 s")
    ap.add_argument("--sweep", action="store_true", help="ped_coop weight / max-wait sweep, high level, seeds 50-52")
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--recheck", action="store_true",
                    help="audit: re-run the main comparison into results/ut05/peds/recheck/ with per-step green-end "
                         "logging (identical control; results must reproduce the full runs)")
    ap.add_argument("--mode", default="ped_coop", choices=list(VARIANTS))
    ap.add_argument("--ped-level", default="high", choices=LEVELS)
    ap.add_argument("--seed", type=int, default=50)
    ap.add_argument("--begin", type=int, default=300, help="demo: fast-forward until this time (pedestrians build up)")
    ap.add_argument("--focus", default="J1", help="demo: junction to zoom on (crossings visible)")
    ap.add_argument("--screenshot-at", nargs="*", type=int, default=[])
    from ut05.demo_cli import add_view_args, view_options
    add_view_args(ap)
    a = ap.parse_args(argv)

    def files(level, seed):
        return [base_route(VEHICLE_SCENARIO, seed), pedestrian_route(level, seed, PEDS_NET)]

    if a.demo:
        routes = files(a.ped_level, a.seed)
        mode, ov = VARIANTS[a.mode]
        out = OUT / "demo" / f"{a.ped_level}_seed{a.seed}_{a.mode}"
        print(f"UT-05 pedestrian demo: {a.mode} | ped level {a.ped_level} | seed {a.seed}")
        demo = view_options(a, out, show_from_s=a.begin, track=False, focus=a.focus,
                            screenshot_at=tuple(a.screenshot_at))
        s = run_one(a.mode, mode, ov, a.ped_level, a.seed, routes, [sha256(r) for r in routes], out, a.end,
                    gui=True, log_every=300, verbose=True, demo=demo, gui_delay_ms=a.gui_delay)
        print({k: s.get(k) for k in ("completed", "supervisor_vetoes", "cuts_with_peds_on_crossing")})
        return 0

    variants = {v: VARIANTS[v] for v in a.variants}
    if a.smoke:
        a.levels, a.seeds, a.end = ["high"], [47], a.end or 1200
    if a.sweep:
        a.levels, a.seeds = ["high"], [s for s in a.seeds if s in (50, 51, 52)] or [50, 51, 52]
        variants = {f"ped_coop_w{w:g}_x30": ("ped_coop", {"ped_weight": w, "ped_max_wait_s": 30})
                    for w in SWEEP_WEIGHTS}
        variants.update({f"ped_coop_w1_x{x}": ("ped_coop", {"ped_weight": 1.0, "ped_max_wait_s": x})
                         for x in SWEEP_X if x != 30})
        variants["cooperative"] = VARIANTS["cooperative"]
    tag = a.tag or ("smoke" if a.smoke else "sweep" if a.sweep else "recheck" if a.recheck else "full")
    root = OUT / tag
    root.mkdir(parents=True, exist_ok=True)
    jobs, manifest = [], {}
    for level in a.levels:
        for seed in a.seeds:
            routes = files(level, seed)
            hashes = [sha256(r) for r in routes]
            manifest[f"{level}_seed{seed}"] = [{"file": str(r.relative_to(PROJECT_ROOT)), "sha256": h}
                                               for r, h in zip(routes, hashes)]
            for variant, (mode, ov) in variants.items():
                out = root / level / f"seed_{seed}" / variant
                done = out / "summary.json"
                if done.is_file() and not a.overwrite and json.loads(done.read_text())["completed"]:
                    continue
                jobs.append((variant, mode, ov, level, seed, routes, hashes, out, a.end, False, 0, False, None,
                             a.recheck))
    print(f"{len(jobs)} runs to execute ({tag}), {a.jobs} parallel", flush=True)
    failures = []
    with ProcessPoolExecutor(max_workers=a.jobs) as pool:
        futures = {pool.submit(run_one, *job): job for job in jobs}
        for f in as_completed(futures):
            variant, _, _, level, seed = futures[f][:5]
            try:
                s = f.result()
                print(f"  {level:<5} seed {seed} {variant:<20} {'ok' if s['completed'] else 'FAILED ' + str(s['error'])}"
                      f" ({s.get('wall_clock_s')} s)", flush=True)
                if not s["completed"]:
                    failures.append((variant, level, seed, s.get("error")))
            except Exception as exc:
                failures.append((variant, level, seed, repr(exc)))
                print(f"  {level} seed {seed} {variant} ERROR {exc!r}", flush=True)
    from ut05.analysis import summarise_peds
    summarise_peds(root, a.levels, a.seeds, list(variants), manifest, failures)
    print(f"done; failures: {len(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
