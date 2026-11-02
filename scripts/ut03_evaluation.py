"""UT-03 Checkpoint 6 validation-only evaluation; no retraining or test scoring.

Usage: python scripts/ut03_evaluation.py
Reads saved validation predictions and only the four official validation raw
runs. Writes tables and figures to results/ut03/evaluation/.
"""

import hashlib
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from queue_prediction import data, evaluation, evaluation_figures, features, modeling  # noqa: E402

ROOT = data.PROJECT_ROOT
MODEL_DIR = ROOT / "results" / "ut03" / "modeling"
OUT = ROOT / "results" / "ut03" / "evaluation"


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_table(name, table):
    table.to_csv(OUT / name, index=False, lineterminator="\n")


def verify_sources():
    saved = json.loads((MODEL_DIR / "run_manifest.json").read_text(encoding="utf-8"))
    feature_file = ROOT / "results" / "ut03" / "data_preparation" / "feature_manifest.json"
    feature_manifest = json.loads(feature_file.read_text(encoding="utf-8"))
    if sha256(feature_file) != saved["feature_manifest_sha256"]:
        raise ValueError("accepted feature manifest hash differs from model run manifest")
    if feature_manifest["feature_sets"] != features.FEATURE_SETS:
        raise ValueError("approved feature schema changed")
    if sha256(data.SPLITS_FILE) != saved["official_splits_sha256"]:
        raise ValueError("official split manifest hash changed")
    for name, expected in saved["model_sha256"].items():
        if sha256(MODEL_DIR / "models" / f"{name}.joblib") != expected:
            raise ValueError(f"saved model hash changed: {name}")
    artifacts = {name: modeling.load_artifact(MODEL_DIR / "models" / f"{name}.joblib")
                 for name in saved["model_sha256"]}
    for name, artifact in artifacts.items():
        if list(artifact["feature_names"]) != feature_manifest["feature_sets"][artifact["feature_set"]]:
            raise ValueError(f"model feature schema changed: {name}")
    return artifacts, saved


def make_ablation(frame):
    rows = []
    subsets = [("overall", "all", frame)]
    subsets += [("scenario", name, part) for name, part in frame.groupby("scenario_id", observed=True)]
    subsets += [("peak", "ge_12", frame.loc[frame[data.TARGET] >= 12]),
                ("peak", "ge_5", frame.loc[frame[data.TARGET] >= 5])]
    subsets += [("signal_state", state, frame.loc[frame["signal_state"] == state])
                for state in evaluation.SIGNAL_STATES]
    for kind, name, part in subsets:
        for algorithm in ("rf", "hgb"):
            primary, no_signal = f"{algorithm}_primary", f"{algorithm}_no_signal"
            if len(part):
                p = evaluation.error_summary(part, primary)["mae"]
                n = evaluation.error_summary(part, no_signal)["mae"]
                delta = n - p
            else:
                p = n = delta = None
            rows.append({"subset_type": kind, "subset": name, "algorithm": algorithm,
                         "n": len(part), "primary_mae": p, "no_signal_mae": n,
                         "no_signal_minus_primary_mae": delta})
    return pd.DataFrame(rows)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    figures = OUT / "figures"
    figures.mkdir(parents=True, exist_ok=True)
    artifacts, model_run = verify_sources()
    assignment = data.load_splits()
    predictions_file = MODEL_DIR / "validation_predictions.csv"
    predictions = pd.read_csv(predictions_file)
    evaluation.validate_predictions(predictions, assignment)
    runs = sorted(predictions["run_id"].unique().tolist())
    if runs != sorted(r for r, split in assignment.items() if split == "validation"):
        raise ValueError("saved predictions do not cover exactly the official validation runs")
    raw_files = [data.RAW_DIR / f"{run}_lane_observations.csv" for run in runs]
    raw = pd.concat((data.load_raw_run(run) for run in runs), ignore_index=True)
    frame, X = evaluation.reconstruct_validation(predictions, raw)
    if len(frame) != 25920 or set(frame["quality_status"]) != {"clean"}:
        raise ValueError("unexpected validation population")

    # Independent alignment check: a small, balanced sample of saved model
    # predictions must match the loaded artifacts on raw-rebuilt features.
    sample_ids = frame.groupby("scenario_id", observed=True).sample(n=100, random_state=42).index.sort_values()
    for name, artifact in artifacts.items():
        if hasattr(artifact["model"], "n_jobs"):
            artifact["model"].n_jobs = 1  # in-memory only; avoids parallel roundoff noise
        cols = list(artifact["feature_names"])
        check = modeling.predict_artifact(artifact, X.loc[sample_ids, cols])
        np.testing.assert_allclose(check, frame.loc[sample_ids, name], rtol=0, atol=1e-10,
                                   err_msg=f"saved predictions misaligned with artifact: {name}")

    tables = {
        "overall.csv": evaluation.summary_table(frame),
        "by_run.csv": evaluation.summary_table(frame, ["run_id", "scenario_id"]),
        "by_scenario.csv": evaluation.summary_table(frame, "scenario_id"),
        "by_intersection.csv": evaluation.summary_table(frame, "intersection_id"),
        "by_lane.csv": evaluation.summary_table(frame, ["intersection_id", "lane_id"]),
        "by_severity.csv": evaluation.summary_table(frame, "severity", evaluation.SEVERITY),
        "by_signal_state.csv": evaluation.summary_table(frame, "signal_state", evaluation.SIGNAL_STATES),
        "by_signal_elapsed.csv": evaluation.summary_table(frame, "signal_elapsed_bin", evaluation.ELAPSED_BINS),
        "by_post_demand.csv": evaluation.summary_table(frame, ["scenario_id", "post_demand"]),
        "by_direction.csv": evaluation.summary_table(frame, "queue_direction",
                                                       ("growth", "decline", "stable")),
        "peak12.csv": evaluation.summary_table(frame.loc[frame[data.TARGET] >= 12]),
        "peak5.csv": evaluation.summary_table(frame.loc[frame[data.TARGET] >= 5]),
        "low_queue_post_demand.csv": evaluation.summary_table(
            frame.loc[frame["post_demand"] & (frame[data.TARGET] <= 4)], "scenario_id"),
        "high_demand_direction.csv": evaluation.summary_table(
            frame.loc[frame["scenario_id"] == "high"], "queue_direction",
            ("growth", "decline", "stable")),
        "signal_ablation.csv": make_ablation(frame),
    }
    for name, table in tables.items():
        write_table(name, table)
    per_run, intervals = evaluation.paired_run_differences(frame)
    rf_run, rf_interval = evaluation.paired_run_differences(
        frame, candidates=("hgb_primary",), references=("rf_primary",))
    write_table("paired_by_run.csv", pd.concat([per_run, rf_run], ignore_index=True))
    write_table("paired_uncertainty.csv", pd.concat([intervals, rf_interval], ignore_index=True))

    hard = frame.assign(abs_hgb_error=(frame["hgb_primary"] - frame[data.TARGET]).abs())
    hard = hard.nlargest(30, "abs_hgb_error")[["run_id", "intersection_id", "lane_id", "anchor_time_s",
                                               data.TARGET, "current_queue", "hgb_primary", "rf_primary",
                                               "persistence", "cycle_lag", "signal_state",
                                               "signal_elapsed_s", "queue_direction", "abs_hgb_error"]]
    write_table("difficult_cases.csv", hard)

    groups = evaluation.importance_groups()
    importance_rows = []
    for name in ("rf_primary", "hgb_primary"):
        artifact = artifacts[name]
        rows = evaluation.grouped_permutation_importance(
            artifact, X.loc[sample_ids], frame.loc[sample_ids, data.TARGET],
            groups, repeats=3, seed=42)
        importance_rows.extend({"predictor": name, **row} for row in rows)
    importance = pd.DataFrame(importance_rows)
    write_table("permutation_importance.csv", importance)

    lat = json.loads((MODEL_DIR / "latency.json").read_text(encoding="utf-8"))
    latency_rows = []
    for name, value in lat.items():
        path = MODEL_DIR / "models" / f"{name}.joblib"
        latency_rows.append({"predictor": name, "batch_rows": value["batch_shape"][0],
                             "batch_features": value["batch_shape"][1],
                             "construction_median_ms": value["input_construction"]["median_ms"],
                             "construction_p95_ms": value["input_construction"]["p95_ms"],
                             "construction_max_ms": value["input_construction"]["max_ms"],
                             "inference_median_ms": value["inference"]["median_ms"],
                             "inference_p95_ms": value["inference"]["p95_ms"],
                             "inference_max_ms": value["inference"]["max_ms"],
                             "artifact_bytes": path.stat().st_size})
    write_table("latency_review.csv", pd.DataFrame(latency_rows))

    figure_data = {
        "actual_vs_predicted.png": evaluation_figures.actual_vs_predicted(frame),
        "residual_distribution.png": evaluation_figures.residual_distribution(frame),
        "difficult_case.png": evaluation_figures.difficult_case(frame),
        "family_importance.png": evaluation_figures.family_importance(importance),
        "signal_ablation.png": evaluation_figures.signal_ablation(tables["by_signal_elapsed.csv"]),
    }
    for name, fig in figure_data.items():
        fig.savefig(figures / name, dpi=150, bbox_inches="tight")
        plt.close(fig)

    outputs = {str(path.relative_to(OUT)).replace("\\", "/"): sha256(path)
               for path in sorted(OUT.rglob("*")) if path.is_file() and path.name != "analysis_manifest.json"}
    manifest = {
        "checkpoint": 6, "population": "official validation only", "test_scored": False,
        "validation_runs": runs, "n_validation": len(frame),
        "prediction_sha256": sha256(predictions_file),
        "raw_validation_sha256": {p.name: sha256(p) for p in raw_files},
        "feature_manifest_sha256": model_run["feature_manifest_sha256"],
        "model_sha256": model_run["model_sha256"],
        "split_manifest_sha256": sha256(data.SPLITS_FILE),
        "importance_sample": "100 rows per scenario, random_state=42, 400 total",
        "importance_seed": 42, "importance_repeats": 3,
        "output_sha256": outputs,
    }
    (OUT / "analysis_manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                                                 encoding="utf-8")
    print("Validation rows:", len(frame), "runs:", runs)
    print("Overall:")
    print(tables["overall.csv"][["predictor", "n", "mae", "rmse", "bias", "abs_q95",
                                 "peak12_mae", "peak12_bias", "peak12_recall"]].round(4).to_string(index=False))
    print("Importance sample:", len(sample_ids), "; outputs:", len(outputs), "; test scored: false")


if __name__ == "__main__":
    main()
