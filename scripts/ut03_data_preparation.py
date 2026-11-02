"""UT-03 Checkpoint 4: leakage-safe data preparation and reference predictors (validation only).

Builds the feature matrices in memory (nothing is written back to data/), verifies split
integrity, leakage rules and feature values against UT-02 raw records, computes the
evaluation populations, evaluates Persistence (queue_lag_0) and the diagnostic cycle-lag
reference (queue_lag_4) on the OFFICIAL VALIDATION SPLIT ONLY, and benchmarks four-lane
inference batches. The test split is only checked structurally (shape, hash); no
prediction is scored on it.

Outputs: results/ut03/data_preparation/

Usage (from the project root):
    python scripts/ut03_data_preparation.py
"""

import hashlib
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from queue_prediction import data, features, latency, metrics, populations, reference, signal  # noqa: E402

OUT = data.PROJECT_ROOT / "results" / "ut03" / "data_preparation"
N_SPOT_CHECKS = 500


def frame_hash(X):
    return hashlib.sha256(pd.util.hash_pandas_object(X, index=True).values.tobytes()).hexdigest()


def check(results, ok, message, detail=""):
    results.append({"status": "PASS" if ok else "FAIL", "check": message, "detail": str(detail)})
    print(f"[{'PASS' if ok else 'FAIL'}] {message}" + (f" -> {detail}" if detail != "" else ""))
    return ok


def split_checks(df, results):
    assignment = data.load_splits()
    per_run = df.groupby("run_id")["split"].nunique()
    check(results, (per_run == 1).all(), "No run occurs in more than one official split")
    check(results, df.groupby("run_id")["split"].first().to_dict() == assignment,
          "Split column equals data/processed/splits.json for every run")
    runs = df.groupby("split", observed=True)["run_id"].nunique().to_dict()
    check(results, runs == {"train": 12, "validation": 4, "test": 4}, "Official split sizes 12/4/4 runs", runs)


def spot_check_against_raw(df, results, n=N_SPOT_CHECKS, seed=0):
    """Compare feature values of a deterministic sample of rows with the UT-02 raw records."""
    sample = df.sample(n=n, random_state=seed).sort_values(["run_id", "lane_id", "anchor_time_s"])
    X = features.FeatureBuilder("primary").fit(sample).transform(sample)
    links, program = signal.load_lane_links(), signal.load_program()
    mismatches = 0
    raw_cache = {}
    for i, row in enumerate(sample.itertuples()):
        raw = raw_cache.setdefault(row.run_id, data.load_raw_run(row.run_id).set_index(["lane_id", "sim_time_s"]))
        for k in range(features.N_LAGS):
            r = raw.loc[(row.lane_id, row.anchor_time_s - 10 * k)]
            speed = r.mean_speed_mps if r.vehicle_count > 0 else features.EMPTY_LANE_SPEED_MPS
            if (X.at[i, f"queue_lag_{k}"], X.at[i, f"vehicle_count_lag_{k}"], X.at[i, f"mean_speed_lag_{k}"]) != \
                    (r.queue_count, r.vehicle_count, speed):
                mismatches += 1
        a = raw.loc[(row.lane_id, row.anchor_time_s)]
        tls, idx = links[row.lane_id]
        state, elapsed = signal.reconstruct(int(a.tls_phase_index), int(a.phase_elapsed_s), idx, program[tls])
        if (X.at[i, "arrivals_10s"], X.at[i, "lane_signal_green"], X.at[i, "lane_signal_elapsed_s"]) != \
                (a.arrivals_10s, int(state == "green"), elapsed):
            mismatches += 1
        if getattr(row, data.TARGET) != raw.loc[(row.lane_id, row.anchor_time_s + 30)].queue_count:
            mismatches += 1
    check(results, mismatches == 0, f"{n} random samples: all lags, anchor features and labels equal the UT-02 "
          "raw records at the exact timestamps", f"{mismatches} mismatches")


def leakage_checks(results):
    for name, cols in features.FEATURE_SETS.items():
        check(results, not set(cols) & features.EXCLUDED, f"{name}: no excluded column in X",
              f"{len(cols)} features")
        check(results, all(c.startswith(("queue_lag_", "vehicle_count_lag_", "mean_speed_lag_"))
                           or c in ("arrivals_10s", "lane_signal_green", "lane_signal_elapsed_s") for c in cols),
              f"{name}: every feature is a lag (t-10k, k>=0) or an anchor-time observation")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    results = []
    df = data.load_supervised()
    thresholds = populations.verified_thresholds(df)
    check(results, True, "Peak thresholds re-derived from clean training targets", thresholds)
    split_checks(df, results)
    leakage_checks(results)

    # --- feature matrices (in memory) and determinism
    manifest = {"feature_sets": features.FEATURE_SETS, "excluded": sorted(features.EXCLUDED),
                "empty_lane_speed_mps": features.EMPTY_LANE_SPEED_MPS, "matrices": {}}
    frames = {}
    for fs in features.FEATURE_SETS:
        for split in data.SPLITS:
            part = df[df["split"] == split]
            X, y, meta = features.make_xy(part, fs)
            X2, _, _ = features.make_xy(part.sample(frac=1, random_state=1), fs)  # shuffled input
            check(results, frame_hash(X) == frame_hash(X2), f"{fs}/{split}: deterministic (hash identical "
                  "for shuffled input)", frame_hash(X)[:16])
            manifest["matrices"][f"{fs}/{split}"] = {"rows": len(X), "columns": X.shape[1],
                                                    "sha256": frame_hash(X)}
            frames[(fs, split)] = (X, y, meta)
    check(results, all(not X.isna().any().any() for X, _, _ in frames.values()), "No missing values in any X")
    spot_check_against_raw(df, results)
    X, _, _ = frames[("primary", "train")]
    combos = X[["lane_signal_green", "lane_signal_elapsed_s"]].drop_duplicates().sort_values(
        ["lane_signal_green", "lane_signal_elapsed_s"]).values.tolist()
    manifest["observed_signal_states_train"] = combos

    # --- populations
    pop = populations.population_table(df, thresholds)
    pop.to_csv(OUT / "populations.csv", index=False, lineterminator="\n")

    # --- reference predictors on VALIDATION only
    Xv, yv, mv = frames[("primary", "validation")]
    val = mv.assign(**{data.TARGET: yv.values,
                       "persistence": reference.persistence().predict(Xv),
                       "cycle_lag": reference.cycle_lag().predict(Xv)})
    preds = ["persistence", "cycle_lag"]
    m = populations.masks(val, thresholds)
    tables = {
        "overall": metrics.breakdown(val, preds, None, thresholds),
        "by_scenario": metrics.breakdown(val, preds, ["scenario_id"], thresholds),
        "by_intersection": metrics.breakdown(val, preds, ["intersection_id"], thresholds),
        "by_lane": metrics.breakdown(val, preds, ["intersection_id", "lane_id"], thresholds),
        "post_demand": metrics.breakdown(val[m["post_demand"]], preds, ["scenario_id"], thresholds),
        "demand_period": metrics.breakdown(val[m["demand_period"]], preds, ["scenario_id"], thresholds),
        "saturated": metrics.breakdown(val[m[f"saturated_ge_{populations.SATURATION_VEHICLES}"]], preds,
                                       None, thresholds),
    }
    for name, t in tables.items():
        t.round(6).to_csv(OUT / f"reference_validation_{name}.csv", index=False, lineterminator="\n")
    boot = [metrics.cluster_bootstrap_mae_diff(val, "cycle_lag", "persistence", cols)
            for cols in (["run_id"], ["run_id", "lane_id"])]
    summary = {
        "population": "official validation split (4 runs, no quality flags -> clean = all)",
        "validation_quality_status": val["quality_status"].value_counts().to_dict(),
        "overall": tables["overall"].round(6).to_dict("records"),
        "skill_cycle_lag_vs_persistence": metrics.skill(
            tables["overall"].set_index("predictor").loc["cycle_lag", "mae"],
            tables["overall"].set_index("predictor").loc["persistence", "mae"]),
        "mae_difference_cycle_lag_minus_persistence": boot,
        "note": "Validation has only 4 independent runs (one per scenario); run-level intervals are coarse and "
                "lane-series intervals ignore within-run correlation.",
    }

    # --- latency (environment-dependent; excluded from determinism comparisons)
    raw = data.load_raw_run("medium_seed45")
    buffers = latency.filled_buffers(raw, "J1", 2000)
    lat = {name: latency.benchmark_intersection(getattr(reference, name)().predict, buffers)
           for name in ("persistence", "cycle_lag")}

    manifest["checks"] = results
    for path, obj in ((OUT / "feature_manifest.json", manifest), (OUT / "reference_validation_summary.json", summary),
                      (OUT / "latency_reference_predictors.json", lat)):
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(obj, fh, indent=2, sort_keys=True, default=lambda o: o.item() if hasattr(o, "item") else str(o))
            fh.write("\n")

    print("\nValidation (official validation split only):")
    print(tables["overall"][["predictor", "n", "mae", "rmse", "peak12_mae", "peak12_bias", "peak12_recall",
                             "peak5_mae", "peak5_bias"]].round(4).to_string(index=False))
    print(tables["by_scenario"][["scenario_id", "predictor", "mae", "rmse", "peak12_n", "peak12_mae",
                                 "peak12_bias"]].round(4).to_string(index=False))
    print("post-demand:")
    print(tables["post_demand"][["scenario_id", "predictor", "n", "mae", "rmse"]].round(4).to_string(index=False))
    print("MAE(cycle_lag) - MAE(persistence):", [(b["cluster"], round(b["point"], 4), round(b["ci_low"], 4),
                                                   round(b["ci_high"], 4), b["n_clusters"]) for b in boot])
    print("latency ms (median/p95): ", {k: {s: (round(v[s]["median_ms"], 4), round(v[s]["p95_ms"], 4))
                                             for s in ("input_construction", "inference")} for k, v in lat.items()})
    fails = [r for r in results if r["status"] == "FAIL"]
    print(f"\nchecks: {len(results) - len(fails)} PASS, {len(fails)} FAIL")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
