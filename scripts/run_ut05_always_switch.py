"""UT-05 audit: does the trivial rule `always_switch` survive the full UT-04 protocol?

Exact UT-04 protocol: 4200 s, scenarios low/medium/high/asymmetric, seeds 50-52, the UT-04 route files
in results/ut04/routes/ (read-only, no ambulances), UT-01 SUMO command, same config defaults (shadow
forecasts on, as in UT-04). Only the policy differs: request SWITCH at every 10 s epoch; the unchanged
UT-04 supervisor decides (min green 10 s, own yellow, all-red).
The route SHA-256 of every run is checked against results/ut04/experiments/full/runs.csv.

Usage:  python scripts/run_ut05_always_switch.py --jobs 6
Outputs: results/ut05/always_switch_full/<scenario>/seed_<seed>/  and  comparison_runs.csv
"""

import argparse
import csv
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

OUT = PROJECT_ROOT / "results" / "ut05" / "always_switch_full"
UT04_RUNS = PROJECT_ROOT / "results" / "ut04" / "experiments" / "full" / "runs.csv"
UT04_ROUTES = PROJECT_ROOT / "results" / "ut04" / "routes"
SCENARIOS = ["low", "medium", "high", "asymmetric"]
SEEDS = [50, 51, 52]
METRICS = ["mean_waiting_time_s", "mean_time_loss_s", "mean_lane_queue_veh", "max_lane_queue_veh",
           "switches_applied", "collisions", "trips_completed", "teleports"]


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run_one(scenario, seed, route, expected_hash, out_dir):
    from ut05.config import UT05Config
    from ut05.coordinator import ExtendedCoordinator
    from ut05.rl import AlwaysSwitchPolicy
    if sha256(route) != expected_hash:
        raise RuntimeError(f"{route}: SHA-256 differs from the UT-04 run")
    coord = ExtendedCoordinator(UT05Config(mode="rl"), scenario, seed, route, out_dir, log_every_s=0,
                                policy_factory=AlwaysSwitchPolicy)
    return coord.run()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--jobs", type=int, default=6)
    a = ap.parse_args(argv)
    with open(UT04_RUNS, encoding="utf-8") as fh:
        ut04 = list(csv.DictReader(fh))
    jobs = []
    for sc in SCENARIOS:
        for seed in SEEDS:
            route = UT04_ROUTES / f"{sc}_seed{seed}.rou.xml"
            hashes = {r["route_sha256"] for r in ut04 if r["scenario"] == sc and int(r["seed"]) == seed}
            if hashes != {sha256(route)}:
                raise SystemExit(f"{sc} seed {seed}: route hash not the one used by UT-04")
            out = OUT / sc / f"seed_{seed}"
            if not ((out / "summary.json").is_file() and json.loads((out / "summary.json").read_text())["completed"]):
                jobs.append((sc, seed, route, hashes.pop(), out))
    print(f"{len(jobs)} runs to execute", flush=True)
    with ProcessPoolExecutor(max_workers=a.jobs) as pool:
        futs = {pool.submit(run_one, *j): j for j in jobs}
        for f in as_completed(futs):
            s = f.result()
            print(f"  {futs[f][0]:<10} seed {futs[f][1]} {'ok' if s['completed'] else 'FAILED ' + str(s['error'])} "
                  f"wait={s.get('mean_waiting_time_s')} ({s.get('wall_clock_s')} s)", flush=True)

    rows = []
    for r in ut04:
        if r["mode"] in ("fixed", "reactive", "cooperative") and int(r["seed"]) in SEEDS:
            rows.append({"scenario": r["scenario"], "seed": int(r["seed"]), "mode": r["mode"], "source": "UT-04 run",
                         "route_sha256": r["route_sha256"],
                         **{k: float(r[k]) if r.get(k) not in (None, "") else None for k in METRICS
                            if k != "switches_applied"},
                         "switches_applied": float(r["switches_applied"]) if r.get("switches_applied") else 0.0})
    for sc in SCENARIOS:
        for seed in SEEDS:
            s = json.loads((OUT / sc / f"seed_{seed}" / "summary.json").read_text(encoding="utf-8"))
            if not s["completed"]:
                continue
            rows.append({"scenario": sc, "seed": seed, "mode": "always_switch", "source": "UT-05 run",
                         "route_sha256": s["route_sha256"], **{k: s.get(k) for k in METRICS}})
    for sc in SCENARIOS:
        for seed in SEEDS:
            if len({r["route_sha256"] for r in rows if r["scenario"] == sc and r["seed"] == seed}) != 1:
                raise SystemExit(f"{sc} seed {seed}: modes ran on different route files")
    with open(OUT / "comparison_runs.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {OUT / 'comparison_runs.csv'} ({len(rows)} rows); route hashes match UT-04")


if __name__ == "__main__":
    sys.exit(main())
