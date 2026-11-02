"""Matched-seed comparison of the UT-04 controller modes.

Every mode runs on the SAME route file for a given scenario and seed (common
random numbers); route files are created once and their SHA-256 is checked
before each run. Seed protocol: 42-46 produced the UT-02 data on which the UT-03
forecaster was trained and tested; 47 is the development/smoke seed used while
building the controllers; 50-52 are the evaluation seeds, first run only after
the controller configuration was frozen.

Usage (from the project root):
    python scripts/run_ut04_experiments.py --smoke                 # 2 scenarios, 1 seed, 900 s
    python scripts/run_ut04_experiments.py --jobs 4                # 4 scenarios x 3 seeds x 5 variants

Outputs (results/ut04/experiments/<tag>/):
    <scenario>/seed_<seed>/<mode>/   per-run decisions.csv, queue_samples.csv, phase_trace.csv,
                                     summary.json and SUMO outputs
    runs.csv                         one row per run
    by_scenario_mode.csv             mean / min / max over seeds
    paired_vs_fixed.csv              per-seed differences of each mode against fixed time
    comparison.png                   readable comparison plot
"""

import argparse
import csv
import hashlib
import json
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

sys.dont_write_bytecode = True
PROJECT_ROOT = Path(__file__).resolve().parent.parent
for p in (PROJECT_ROOT / "src", PROJECT_ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

MODES = ["fixed", "reactive", "predictive", "cooperative", "predictive_raw"]
# Controller variants: name -> (agent mode, config overrides). `predictive_raw` is an ablation that
# uses the forecast without the observed-queue floor (see multi_agent.policies.PredictivePolicy).
VARIANTS = {"fixed": ("fixed", {}), "reactive": ("reactive", {}), "predictive": ("predictive", {}),
            "cooperative": ("cooperative", {}),
            "predictive_raw": ("predictive", {"forecast_floor_observed": False})}
SCENARIOS = ["low", "medium", "high", "asymmetric"]
METRICS = ["trips_completed", "vehicles_running_at_end", "vehicles_waiting_insertion_at_end",
           "mean_waiting_time_s", "mean_time_loss_s", "total_time_loss_s", "mean_travel_time_s",
           "mean_lane_queue_veh", "max_lane_queue_veh", "mean_network_queue_veh", "teleports", "collisions",
           "emergency_stops", "switch_requests", "switches_applied", "forecast_valid_pct",
           "forecast_valid_pct_after_warmup", "reactive_fallback_pct", "reactive_fallback_pct_after_warmup",
           "epochs_with_neighbor_messages_pct", "wall_clock_s"]
PAIRED = ["mean_waiting_time_s", "mean_time_loss_s", "total_time_loss_s", "mean_lane_queue_veh",
          "max_lane_queue_veh", "trips_completed", "teleports", "collisions"]


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run_one(variant, scenario, seed, route, route_hash, out_dir, end_s):
    from multi_agent.config import ControllerConfig
    from multi_agent.coordinator import SimulationCoordinator
    if sha256(route) != route_hash:
        raise RuntimeError(f"route file changed between modes: {route}")
    mode, overrides = VARIANTS[variant]
    summary = SimulationCoordinator(ControllerConfig(mode, **overrides), scenario, seed, route, out_dir,
                                    end_s=end_s, log_every_s=0).run()
    summary["variant"] = variant
    return summary


def plot(rows, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    panels = [("mean_waiting_time_s", "Mean waiting time per completed trip (s)"),
              ("mean_time_loss_s", "Mean time loss per completed trip (s)"),
              ("mean_lane_queue_veh", "Mean stopped vehicles per incoming lane"),
              ("switches_applied", "Agent-initiated green terminations")]
    scenarios = [s for s in SCENARIOS if any(r["scenario"] == s for r in rows)]
    modes = [m for m in MODES if any(r["mode"] == m for r in rows)]
    colors = {"fixed": "#7f7f7f", "reactive": "#1f77b4", "predictive": "#ff7f0e", "cooperative": "#2ca02c",
              "predictive_raw": "#f5c99b"}
    fig, axes = plt.subplots(2, 2, figsize=(13, 8.5))
    width = 0.8 / len(modes)
    for ax, (key, title) in zip(axes.flat, panels):
        for k, mode in enumerate(modes):
            means, xs = [], []
            for i, s in enumerate(scenarios):
                vals = [r[key] for r in rows if r["scenario"] == s and r["mode"] == mode and r[key] is not None]
                x = i + (k - (len(modes) - 1) / 2) * width
                if vals:
                    ax.scatter([x] * len(vals), vals, s=10, color="black", zorder=3)
                    means.append(sum(vals) / len(vals))
                    xs.append(x)
            ax.bar(xs, means, width=width, color=colors[mode], label=mode)
        ax.set_xticks(range(len(scenarios)), scenarios)
        ax.set_title(title, fontsize=11)
        ax.grid(axis="y", alpha=0.3)
    handles, labels = axes[0, 0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=len(modes), fontsize=9,
               title="controller (bar = mean over seeds, dots = individual seeds)")
    fig.suptitle("UT-04 controller comparison (matched routes per scenario and seed)")
    fig.tight_layout(rect=(0, 0.07, 1, 1))
    fig.savefig(path, dpi=130)
    plt.close(fig)


def main(argv=None):
    from run_multi_agent import route_for
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--modes", nargs="+", default=MODES, choices=MODES)
    ap.add_argument("--scenarios", nargs="+", default=SCENARIOS, choices=SCENARIOS)
    ap.add_argument("--seeds", nargs="+", type=int, default=[50, 51, 52])
    ap.add_argument("--end", type=int, default=None, help="simulation end (default: scenario, 4200 s)")
    ap.add_argument("--smoke", action="store_true", help="low+medium, seed 47, 900 s")
    ap.add_argument("--tag", default=None, help="experiment directory name (default full / smoke)")
    ap.add_argument("--jobs", type=int, default=1, help="parallel SUMO processes")
    ap.add_argument("--overwrite", action="store_true", help="re-run runs that already have a summary")
    a = ap.parse_args(argv)
    if a.smoke:
        a.scenarios, a.seeds, a.end = ["low", "medium"], [47], a.end or 900
    tag = a.tag or ("smoke" if a.smoke else "full")
    root = PROJECT_ROOT / "results" / "ut04" / "experiments" / tag
    root.mkdir(parents=True, exist_ok=True)

    jobs, routes = [], {}
    for scenario in a.scenarios:
        for seed in a.seeds:
            route = route_for(scenario, seed)
            routes[(scenario, seed)] = (route, sha256(route))
            for mode in a.modes:
                out = root / scenario / f"seed_{seed}" / mode
                done = out / "summary.json"
                if done.is_file() and not a.overwrite and json.loads(done.read_text())["completed"]:
                    continue
                jobs.append((mode, scenario, seed, route, routes[(scenario, seed)][1], out, a.end))
    print(f"{len(jobs)} runs to execute ({tag}), {a.jobs} parallel")
    failures = []
    with ProcessPoolExecutor(max_workers=a.jobs) as pool:
        futures = {pool.submit(run_one, *job): job for job in jobs}
        for f in as_completed(futures):
            mode, scenario, seed = futures[f][:3]
            try:
                s = f.result()
                ok = s["completed"]
                print(f"  {scenario:<10} seed {seed} {mode:<11} {'ok' if ok else 'FAILED'} "
                      f"wait={s.get('mean_waiting_time_s')} loss={s.get('mean_time_loss_s')} "
                      f"switches={s.get('switches_applied')} ({s.get('wall_clock_s')} s)")
                if not ok:
                    failures.append((mode, scenario, seed, s.get("error")))
            except Exception as exc:  # report and continue with the other runs
                failures.append((mode, scenario, seed, repr(exc)))
                print(f"  {scenario:<10} seed {seed} {mode:<11} ERROR {exc!r}")

    rows = []
    for scenario in a.scenarios:
        for seed in a.seeds:
            for mode in a.modes:
                f = root / scenario / f"seed_{seed}" / mode / "summary.json"
                if not f.is_file():
                    continue
                s = json.loads(f.read_text(encoding="utf-8"))
                if not s.get("completed"):
                    continue
                if s["route_sha256"] != routes[(scenario, seed)][1]:
                    raise RuntimeError(f"{f}: route hash differs from the matched route")
                rows.append({"scenario": scenario, "seed": seed, "mode": mode, "end_s": s["end_s"],
                             "route_sha256": s["route_sha256"], **{k: s.get(k) for k in METRICS}})
    with open(root / "runs.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, ["scenario", "seed", "mode", "end_s", "route_sha256", *METRICS])
        w.writeheader()
        w.writerows(rows)

    agg = []
    for scenario in a.scenarios:
        for mode in a.modes:
            group = [r for r in rows if r["scenario"] == scenario and r["mode"] == mode]
            if not group:
                continue
            out = {"scenario": scenario, "mode": mode, "n_seeds": len(group)}
            for k in METRICS:
                vals = [r[k] for r in group if r[k] is not None]
                out[f"{k}_mean"] = round(sum(vals) / len(vals), 4) if vals else None
                out[f"{k}_min"] = min(vals) if vals else None
                out[f"{k}_max"] = max(vals) if vals else None
            agg.append(out)
    if agg:
        with open(root / "by_scenario_mode.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, list(agg[0]))
            w.writeheader()
            w.writerows(agg)

    paired = []
    for r in rows:
        if r["mode"] == "fixed":
            continue
        base = next((b for b in rows if b["mode"] == "fixed" and b["scenario"] == r["scenario"]
                     and b["seed"] == r["seed"]), None)
        if base is None:
            continue
        paired.append({"scenario": r["scenario"], "seed": r["seed"], "mode": r["mode"],
                       **{f"delta_{k}": (round(r[k] - base[k], 4) if r[k] is not None and base[k] is not None
                                         else None) for k in PAIRED}})
    with open(root / "paired_vs_fixed.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, ["scenario", "seed", "mode", *[f"delta_{k}" for k in PAIRED]])
        w.writeheader()
        w.writerows(paired)
    if rows:
        plot(rows, root / "comparison.png")
    (root / "experiment_manifest.json").write_text(json.dumps({
        "tag": tag, "modes": a.modes, "scenarios": a.scenarios, "seeds": a.seeds, "end_s": a.end or "scenario",
        "routes": {f"{s}_seed{d}": {"file": str(Path(p).resolve().relative_to(PROJECT_ROOT)), "sha256": h}
                   for (s, d), (p, h) in routes.items()},
        "completed_runs": len(rows), "failures": failures}, indent=2), encoding="utf-8")
    print(f"{len(rows)} completed runs summarised in {root}; failures: {len(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
