"""UT-03 Checkpoint 5: CV on clean training runs; compare on validation only.

Usage: python scripts/ut03_modeling.py
Writes only results/ut03/modeling/. Never scores the official test split.
"""

import hashlib
import json
import platform
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import joblib  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import sklearn  # noqa: E402
from sklearn.inspection import permutation_importance  # noqa: E402

from queue_prediction import data, features, latency, metrics, modeling, populations, reference  # noqa: E402

OUT = data.PROJECT_ROOT / "results" / "ut03" / "modeling"
FEATURE_MANIFEST = data.PROJECT_ROOT / "results" / "ut03" / "data_preparation" / "feature_manifest.json"
CONFIGS = ("primary", "no_signal")
ALGORITHMS = ("random_forest", "hist_gradient_boosting")
NAMES = {"random_forest": "rf", "hist_gradient_boosting": "hgb"}


def write_json(name, obj):
    with open(OUT / name, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, indent=2, sort_keys=True, default=lambda v: v.item() if hasattr(v, "item") else str(v))
        fh.write("\n")


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def verify_inputs():
    manifest = json.loads(FEATURE_MANIFEST.read_text(encoding="utf-8"))
    if manifest["feature_sets"] != features.FEATURE_SETS:
        raise ValueError("Checkpoint 4 feature manifest differs from active pipeline")
    summary = json.loads(data.SUMMARY_FILE.read_text(encoding="utf-8"))
    for relative, expected in summary["files"].items():
        if file_hash(data.PROJECT_ROOT / relative) != expected:
            raise ValueError(f"accepted UT-02 source hash changed: {relative}")
    return {"feature_manifest_sha256": file_hash(FEATURE_MANIFEST),
            "accepted_data_hashes": summary["files"],
            "official_splits_sha256": file_hash(data.SPLITS_FILE)}


def prepare(df):
    train = df.loc[(df["split"] == "train") & (df["quality_status"] == "clean")]
    val = df.loc[df["split"] == "validation"]
    if train["run_id"].nunique() != 12 or val["run_id"].nunique() != 4:
        raise ValueError("official 12/4 run allocation not present")
    if set(train["run_id"]) & set(val["run_id"]):
        raise ValueError("train and validation runs overlap")
    matrices = {}
    for configuration in CONFIGS:
        matrices[(configuration, "train")] = features.make_xy(train, configuration)
        matrices[(configuration, "validation")] = features.make_xy(val, configuration)
    return matrices


def evaluation_tables(val, predictors, thresholds):
    masks = populations.masks(val, thresholds)
    subsets = {
        "overall": (val, None),
        "by_scenario": (val, ["scenario_id"]),
        "by_intersection": (val, ["intersection_id"]),
        "by_lane": (val, ["intersection_id", "lane_id"]),
        "post_demand": (val[masks["post_demand"]], ["scenario_id"]),
        "saturated": (val[masks["saturated_ge_38"]], None),
    }
    tables = {}
    for name, (frame, group) in subsets.items():
        tables[name] = metrics.breakdown(frame, predictors, group, thresholds)
        tables[name].round(6).to_csv(OUT / f"validation_{name}.csv", index=False, lineterminator="\n")
    return tables


def importance(artifacts, matrices, val, overall):
    rows = []
    for key, artifact in artifacts.items():
        if artifact["algorithm"] == "random_forest":
            for name, score in zip(artifact["feature_names"], artifact["model"].feature_importances_):
                rows.append({"predictor": key, "method": "rf_impurity", "feature": name,
                             "importance": float(score), "repeats": None, "sample_n": None})
    # One HGB candidate per feature set, on a small, scenario-balanced validation
    # sample. Interpretation only; this result is not used for tuning or selection.
    ids = val.groupby("scenario_id", observed=True).sample(n=200, random_state=modeling.SEED).index
    for key, artifact in artifacts.items():
        if artifact["algorithm"] != "hist_gradient_boosting":
            continue
        Xv, yv, _ = matrices[(artifact["feature_set"], "validation")]
        sample_x = Xv.loc[ids].to_numpy(dtype="float64")
        sample_y = yv.loc[ids].to_numpy(dtype="float64")
        scoring = lambda estimator, x, y: -metrics.mae(y, estimator.predict(x))
        result = permutation_importance(artifact["model"], sample_x, sample_y,
                                        scoring=scoring, n_repeats=2, random_state=modeling.SEED, n_jobs=1)
        for name, score in zip(artifact["feature_names"], result.importances_mean):
            rows.append({"predictor": key, "method": "permutation_mae", "feature": name,
                         "importance": float(score), "repeats": 2, "sample_n": len(ids)})
    table = pd.DataFrame(rows)
    table.sort_values(["predictor", "importance"], ascending=[True, False]).to_csv(
        OUT / "feature_importance.csv", index=False, lineterminator="\n")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    provenance = verify_inputs()
    # The accepted loader reads the full CSV, but only the official train and
    # validation rows enter matrices. No test prediction or target metric is made.
    df = data.load_supervised()
    thresholds = populations.verified_thresholds(df)
    matrices = prepare(df)
    folds = modeling.balanced_run_folds(matrices[("primary", "train")][2])
    write_json("cv_folds.json", folds)
    print("CV folds:", [f["held_out_runs"] for f in folds], flush=True)

    searches, chosen, artifacts, refit_seconds = [], {}, {}, {}
    for algorithm in ALGORITHMS:
        for configuration in CONFIGS:
            X, y, meta = matrices[(configuration, "train")]
            records, best = modeling.search_one(algorithm, configuration, X, y, meta, folds)
            searches.extend(records)
            key = f"{NAMES[algorithm]}_{configuration}"
            chosen[key] = {"candidate_id": best["candidate_id"], "params": best["params"],
                           "mean_cv_mae": best["mean_cv_mae"], "mean_cv_rmse": best["mean_cv_rmse"],
                           "fold_mae": [f["mae"] for f in best["folds"]],
                           "fold_rmse": [f["rmse"] for f in best["folds"]]}
            write_json("cv_search.json", searches)  # recover complete finished searches if interrupted
            print(key, "CV winner", best["candidate_id"], round(best["mean_cv_mae"], 5), flush=True)
            artifact, duration = modeling.fit_artifact(algorithm, configuration, best, X, y)
            artifacts[key], refit_seconds[key] = artifact, duration
            modeling.save_artifact(artifact, OUT / "models" / f"{key}.joblib")
            print(key, "refit seconds", round(duration, 2), flush=True)
    write_json("cv_selected.json", chosen)

    Xp, yv, mv = matrices[("primary", "validation")]
    val = mv.copy()
    val[data.TARGET] = yv.values
    val["persistence"] = reference.persistence().predict(Xp)
    val["cycle_lag"] = reference.cycle_lag().predict(Xp)
    for key, artifact in artifacts.items():
        Xv = matrices[(artifact["feature_set"], "validation")][0]
        val[key] = modeling.predict_artifact(artifact, Xv)
    if set(val["split"].astype(str)) != {"validation"}:
        raise AssertionError("non-validation row in prediction output")
    val.to_csv(OUT / "validation_predictions.csv", index=False, lineterminator="\n")
    predictors = ["persistence", "cycle_lag", *artifacts]
    tables = evaluation_tables(val, predictors, thresholds)
    overall = tables["overall"].set_index("predictor")
    scenario = tables["by_scenario"].set_index(["predictor", "scenario_id"])
    comparisons = {}
    for key in artifacts:
        comparisons[key] = {
            **{f"delta_mae_vs_{ref}": float(overall.loc[key, "mae"] - overall.loc[ref, "mae"])
               for ref in ("persistence", "cycle_lag")},
            **{f"relative_mae_improvement_vs_{ref}": metrics.skill(overall.loc[key, "mae"], overall.loc[ref, "mae"])
               for ref in ("persistence", "cycle_lag")},
            "run_bootstrap_mae_difference_vs_persistence": metrics.cluster_bootstrap_mae_diff(
                val, key, "persistence", ["run_id"]),
        }
    write_json("validation_comparison.json", comparisons)

    # Four-lane benchmark uses a validation run, without any target labels.
    raw = data.load_raw_run("medium_seed45")
    latency_results = {}
    for key, artifact in artifacts.items():
        buffers = latency.filled_buffers(raw, "J1", 2000, artifact["feature_set"])
        latency_results[key] = latency.benchmark_intersection(
            lambda x, a=artifact: modeling.predict_artifact(a, x), buffers, n_warmup=25, n_repeat=300)
    write_json("latency.json", latency_results)
    importance(artifacts, matrices, val, overall)
    write_json("run_manifest.json", {
        **provenance, "seed": modeling.SEED, "rf_threads": modeling.RF_THREADS,
        "training_population": "quality_status == clean in official train runs",
        "n_train_clean": len(matrices[("primary", "train")][1]), "n_validation": len(val),
        "validation_quality_status": val["quality_status"].value_counts().to_dict(),
        "search_candidates_per_algorithm_configuration": 3, "cv_folds": 3,
        "refit_seconds": refit_seconds,
        "software": {"python": platform.python_version(), "sklearn": sklearn.__version__,
                     "numpy": np.__version__, "pandas": pd.__version__, "joblib": joblib.__version__},
        "model_sha256": {key: file_hash(OUT / "models" / f"{key}.joblib") for key in artifacts},
        "test_scored": False,
    })
    print("Validation comparison:", flush=True)
    print(tables["overall"][["predictor", "n", "mae", "rmse", "peak12_mae", "peak12_bias",
                             "peak12_recall", "peak5_mae"]].round(4).to_string(index=False), flush=True)
    print("High scenario:", flush=True)
    print(tables["by_scenario"].loc[tables["by_scenario"]["scenario_id"] == "high",
                                     ["predictor", "mae", "rmse", "peak12_mae"]].round(4).to_string(index=False),
          flush=True)
    print("Finished. Official test split was not scored.", flush=True)


if __name__ == "__main__":
    main()
