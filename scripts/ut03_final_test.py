"""Execute frozen UT-03 protocol v1.0 exactly once.

Usage: python scripts/ut03_final_test.py
The preflight is hash-only for test data. An execution state file prevents an
accidental second scoring run, including after an interrupted attempt.
"""

import json
import platform
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import joblib  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import sklearn  # noqa: E402

from queue_prediction import (data, deployment, evaluation, features, latency,  # noqa: E402
                              metrics, modeling, populations, reference, test_figures)

ROOT = data.PROJECT_ROOT
OUT = ROOT / "results" / "ut03" / "final_test"
FREEZE = ROOT / "results" / "ut03" / "evaluation" / "freeze_manifest.json"
MODEL_DIR = ROOT / "results" / "ut03" / "modeling" / "models"
PREDICTORS = ("persistence", "cycle_lag", "hgb_primary", "rf_primary", "hgb_no_signal")
TEST_RUNS = ("asymmetric_seed46", "high_seed46", "low_seed46", "medium_seed46")


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_csv(name, table):
    table.to_csv(OUT / name, index=False, lineterminator="\n")


def preflight():
    """Verify freeze and source bytes without parsing official test targets."""
    frozen = json.loads(FREEZE.read_text(encoding="utf-8"))
    if frozen["protocol_version"] != "1.0" or frozen["selected_model"] != "hgb_primary":
        raise ValueError("unexpected frozen protocol version or selected model")
    if frozen["test_reselection_allowed"] or frozen["test_scored_at_freeze"]:
        raise ValueError("freeze rules are inconsistent")
    for path_key, hash_key in (("protocol_path", "protocol_sha256"),
                               ("selected_model_path", "selected_model_sha256")):
        if deployment.file_sha256(ROOT / frozen[path_key]) != frozen[hash_key]:
            raise ValueError(f"frozen hash mismatch: {path_key}")
    feature_file = ROOT / "results" / "ut03" / "data_preparation" / "feature_manifest.json"
    if deployment.file_sha256(feature_file) != frozen["feature_manifest_sha256"]:
        raise ValueError("frozen feature manifest hash mismatch")
    if deployment.file_sha256(data.SPLITS_FILE) != frozen["split_manifest_sha256"]:
        raise ValueError("official split manifest hash mismatch")
    summary = json.loads(data.SUMMARY_FILE.read_text(encoding="utf-8"))
    for relative, expected in summary["files"].items():
        if deployment.file_sha256(ROOT / relative) != expected:
            raise ValueError(f"accepted UT-02 source hash mismatch: {relative}")
    feature_manifest = json.loads(feature_file.read_text(encoding="utf-8"))
    if frozen["n_features"] != 42 or feature_manifest["feature_sets"]["primary"] != features.FEATURE_SETS["primary"]:
        raise ValueError("approved 42-feature schema mismatch")
    assignment = data.load_splits()
    if tuple(sorted(run for run, split in assignment.items() if split == "test")) != TEST_RUNS:
        raise ValueError("official four-run test assignment changed")
    protocol = (ROOT / frozen["protocol_path"]).read_text(encoding="utf-8")
    if "primary population is every valid supervised observation" not in protocol or "clean subset" not in protocol:
        raise ValueError("frozen population definition missing")
    if "target >=12" not in protocol or ">=5" not in protocol or "target >=38" not in protocol:
        raise ValueError("frozen thresholds missing")
    if OUT.exists():
        raise FileExistsError("official final_test directory already exists; scoring cannot run twice")
    forecaster = deployment.FrozenForecaster(
        ROOT / frozen["selected_model_path"], feature_file,
        frozen["selected_model_sha256"], frozen["feature_manifest_sha256"])
    cp5 = json.loads((ROOT / "results/ut03/modeling/run_manifest.json").read_text(encoding="utf-8"))
    others = {}
    for name in ("rf_primary", "hgb_no_signal"):
        path = MODEL_DIR / f"{name}.joblib"
        if deployment.file_sha256(path) != cp5["model_sha256"][name]:
            raise ValueError(f"secondary comparator hash mismatch: {name}")
        others[name] = modeling.load_artifact(path)
    return frozen, forecaster, others, summary["files"]


def scored_populations(frame):
    masks = populations.masks(frame)
    masks["other_quality"] = ~(masks["clean"] | masks["flagged"])
    return masks


def comparison_table(frame, population):
    rows = []
    for candidate in ("hgb_primary", "rf_primary", "hgb_no_signal"):
        candidate_mae = metrics.mae(frame[data.TARGET], frame[candidate])
        for baseline in ("persistence", "cycle_lag"):
            baseline_mae = metrics.mae(frame[data.TARGET], frame[baseline])
            rows.append({"population": population, "candidate": candidate,
                         "reference": baseline, "n": len(frame),
                         "candidate_mae": candidate_mae, "reference_mae": baseline_mae,
                         "mae_difference": candidate_mae - baseline_mae,
                         "relative_mae_improvement": metrics.skill(candidate_mae, baseline_mae)})
    return rows


def evaluate(frame, raw, forecaster, frozen, source_hashes):
    masks = scored_populations(frame)
    primary_names = ("all", "clean", "flagged", "collision_affected", "teleport_affected",
                     "other_quality", "post_demand", "demand_period", "peak_ge_12",
                     "peak_ge_5", "saturated_ge_38")
    population_tables = []
    comparison_rows = []
    for name in primary_names:
        part = frame.loc[masks[name]]
        table = evaluation.summary_table(part, predictors=PREDICTORS)
        table.insert(0, "population", name)
        population_tables.append(table)
        if len(part):
            comparison_rows.extend(comparison_table(part, name))
    population_table = pd.concat(population_tables, ignore_index=True)
    write_csv("populations.csv", population_table)
    write_csv("comparisons.csv", pd.DataFrame(comparison_rows))

    for population in ("all", "clean"):
        part = frame.loc[masks[population]]
        for filename, by, categories in (
            ("by_scenario", "scenario_id", None),
            ("by_run", ["run_id", "scenario_id"], None),
            ("by_intersection", "intersection_id", None),
            ("by_lane", ["intersection_id", "lane_id"], None),
            ("by_severity", "severity", evaluation.SEVERITY),
            ("by_signal_state", "signal_state", evaluation.SIGNAL_STATES),
            ("by_signal_elapsed", "signal_elapsed_bin", evaluation.ELAPSED_BINS),
            ("by_direction", "queue_direction", ("growth", "decline", "stable")),
            ("by_post_demand", "post_demand", (False, True)),
        ):
            table = evaluation.summary_table(part, by, categories, predictors=PREDICTORS)
            table.insert(0, "population", population)
            write_csv(f"{population}_{filename}.csv", table)

    paired_run, paired_uncertainty = [], []
    for name in ("all", "clean", "flagged"):
        part = frame.loc[masks[name]]
        if part.empty:
            continue
        runs, intervals = evaluation.paired_run_differences(
            part, candidates=("hgb_primary",), references=("persistence", "cycle_lag"))
        runs.insert(0, "population", name)
        intervals.insert(0, "population", name)
        paired_run.append(runs)
        paired_uncertainty.append(intervals)
    write_csv("paired_by_run.csv", pd.concat(paired_run, ignore_index=True))
    write_csv("paired_uncertainty.csv", pd.concat(paired_uncertainty, ignore_index=True))

    # Equal-scenario-weighted values are supplementary. Each scenario has one
    # test run; clean counts can differ after quality filtering.
    weighted = []
    for name in ("all", "clean"):
        table = pd.read_csv(OUT / f"{name}_by_scenario.csv")
        for predictor, part in table.groupby("predictor"):
            weighted.append({"population": name, "predictor": predictor,
                             "n_scenarios": len(part), "equal_scenario_mae": part["mae"].mean(),
                             "equal_scenario_rmse": np.sqrt(np.mean(part["rmse"] ** 2)),
                             "equal_scenario_bias": part["bias"].mean()})
    write_csv("equal_scenario_weighted.csv", pd.DataFrame(weighted))

    # The accepted warm four-lane procedure uses a single intersection and
    # excludes loading; the same test run's raw observations supply inputs.
    buffers = latency.filled_buffers(raw.loc[raw["run_id"] == "medium_seed46"], "J1", 2000, "primary")
    timing = latency.benchmark_intersection(forecaster.predict_matrix, buffers,
                                            n_warmup=25, n_repeat=300)
    timing["sklearn"] = sklearn.__version__
    timing["joblib"] = joblib.__version__
    timing["artifact_bytes"] = (ROOT / frozen["selected_model_path"]).stat().st_size
    timing["benchmark_source"] = "medium_seed46 J1 at t=2000 s; warm in-process; loading excluded"
    write_json(OUT / "latency.json", timing)

    figures = OUT / "figures"
    figures.mkdir()
    selected = frame.loc[masks["all"]]
    fig_map = {
        "actual_vs_predicted.png": test_figures.actual_vs_predicted(selected),
        "residual_distribution.png": test_figures.residual_distribution(selected),
        "severity_errors.png": test_figures.severity_errors(pd.read_csv(OUT / "all_by_severity.csv")),
        "quality_errors.png": test_figures.quality_errors(population_table),
    }
    for filename, fig in fig_map.items():
        fig.savefig(figures / filename, dpi=150, bbox_inches="tight")
        plt.close(fig)

    output_hashes = {str(path.relative_to(OUT)).replace("\\", "/"): deployment.file_sha256(path)
                     for path in sorted(OUT.rglob("*")) if path.is_file()
                     and path.name not in ("execution_state.json", "run_manifest.json")}
    write_json(OUT / "run_manifest.json", {
        "protocol_version": "1.0", "protocol_sha256": frozen["protocol_sha256"],
        "population_primary": "all valid official test observations",
        "population_secondary": "clean official test observations",
        "population_conflict_resolved_before_scoring": True,
        "selected_model": "hgb_primary", "selected_model_sha256": frozen["selected_model_sha256"],
        "feature_manifest_sha256": frozen["feature_manifest_sha256"],
        "split_manifest_sha256": frozen["split_manifest_sha256"],
        "ut02_source_sha256": source_hashes,
        "test_runs": list(TEST_RUNS), "n_test_rows": len(frame),
        "quality_counts": frame["quality_status"].value_counts().to_dict(),
        "population_counts": {name: int(masks[name].sum()) for name in primary_names},
        "software": {"python": platform.python_version(), "sklearn": sklearn.__version__,
                     "numpy": np.__version__, "pandas": pd.__version__, "joblib": joblib.__version__},
        "bootstrap_seed": 42, "bootstrap_replicates": 2000,
        "output_sha256": output_hashes,
        "test_scored": True,
    })
    return population_table


def main():
    frozen, forecaster, others, source_hashes = preflight()
    OUT.mkdir(parents=True)  # start marker deliberately precedes test-label access
    state = OUT / "execution_state.json"
    write_json(state, {"status": "started", "protocol_sha256": frozen["protocol_sha256"]})
    try:
        # This is the one authorized opening of official test targets.
        dataset = data.load_supervised()
        test = dataset.loc[dataset["split"] == "test"].sort_values(
            ["run_id", "intersection_id", "lane_id", "anchor_time_s"], kind="mergesort").reset_index(drop=True)
        if tuple(sorted(test["run_id"].unique())) != TEST_RUNS or len(test) != 25920:
            raise ValueError("official test rows do not match frozen split")
        if not (test["target_time_s"] - test["anchor_time_s"] == 30).all():
            raise ValueError("target horizon mismatch")
        X = features.FeatureBuilder("primary").fit(test).transform(test)
        predictions = test[["run_id", "scenario_id", "seed", "split", "intersection_id", "lane_id",
                            "anchor_time_s", "target_time_s", "quality_status", "quality_reason",
                            "collision_affected", data.TARGET]].copy()
        predictions["persistence"] = reference.persistence().predict(X)
        predictions["cycle_lag"] = reference.cycle_lag().predict(X)
        predictions["hgb_primary"] = forecaster.predict_matrix(X)
        predictions["rf_primary"] = modeling.predict_artifact(others["rf_primary"], X)
        no_signal_x = features.FeatureBuilder("no_signal").fit(test).transform(test)
        predictions["hgb_no_signal"] = modeling.predict_artifact(others["hgb_no_signal"], no_signal_x)
        if not np.isfinite(predictions[list(PREDICTORS)].to_numpy()).all():
            raise ValueError("nonfinite prediction")

        raw = pd.concat((data.load_raw_run(run) for run in TEST_RUNS), ignore_index=True)
        frame, independently_rebuilt_x = evaluation.reconstruct_validation(predictions, raw)
        np.testing.assert_allclose(independently_rebuilt_x, X, rtol=0, atol=1e-10,
                                   err_msg="supervised features differ from raw-rebuilt history")
        write_csv("predictions.csv", frame)
        table = evaluate(frame, raw, forecaster, frozen, source_hashes)
        write_json(state, {"status": "completed", "protocol_sha256": frozen["protocol_sha256"],
                           "n_scored": len(frame)})
        print("Official test scoring completed once:", len(frame), "rows")
        print(table.loc[table["population"].isin(["all", "clean"]),
                        ["population", "predictor", "n", "mae", "rmse", "bias",
                         "peak12_n", "peak12_mae", "peak12_bias", "peak12_recall"]]
              .round(4).to_string(index=False))
    except Exception as exc:
        write_json(state, {"status": "failed_after_start", "error_type": type(exc).__name__,
                           "error": str(exc), "protocol_sha256": frozen["protocol_sha256"]})
        raise


if __name__ == "__main__":
    main()
