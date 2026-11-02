"""UT-03 Checkpoint 5: run-grouped model search and portable prediction artifacts.

The official test split is deliberately absent from this module's workflow.
The accepted feature transformation has no learned state; fold-specific model
fits are the only learned operations.
"""

import time
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor

from . import data, features, metrics

SEED = 42
RF_THREADS = 2
SEARCH = {
    "random_forest": [
        ("rf_1", dict(n_estimators=64, max_depth=12, min_samples_leaf=2, max_features=0.7)),
        ("rf_2", dict(n_estimators=96, max_depth=18, min_samples_leaf=1, max_features=1.0)),
        ("rf_3", dict(n_estimators=80, max_depth=16, min_samples_leaf=4, max_features=0.7)),
    ],
    "hist_gradient_boosting": [
        ("hgb_1", dict(max_iter=100, learning_rate=0.10, max_leaf_nodes=31,
                       min_samples_leaf=20, l2_regularization=0.0)),
        ("hgb_2", dict(max_iter=160, learning_rate=0.06, max_leaf_nodes=31,
                       min_samples_leaf=30, l2_regularization=0.1)),
        ("hgb_3", dict(max_iter=120, learning_rate=0.08, max_leaf_nodes=15,
                       min_samples_leaf=40, l2_regularization=1.0)),
    ],
}


def balanced_run_folds(train_meta):
    """Three folds, each holding one training run per scenario; no row leakage."""
    if set(train_meta["split"].astype(str)) != {"train"}:
        raise ValueError("CV accepts official training runs only")
    pairs = train_meta[["run_id", "scenario_id"]].drop_duplicates()
    if pairs["run_id"].duplicated().any():
        raise ValueError("a run has multiple scenarios")
    by_scenario = {}
    for scenario in data.SCENARIOS:
        runs = sorted(pairs.loc[pairs["scenario_id"] == scenario, "run_id"].tolist())
        if len(runs) != 3 or any(data.load_splits()[run] != "train" for run in runs):
            raise ValueError(f"expected three official training runs for {scenario}: {runs}")
        by_scenario[scenario] = runs
    all_runs = set(pairs["run_id"])
    folds = []
    for i in range(3):
        held = [by_scenario[s][i] for s in data.SCENARIOS]
        train = sorted(all_runs - set(held))
        folds.append({"fold": i, "held_out_runs": held, "fit_runs": train})
    return folds


def new_estimator(algorithm, params):
    if algorithm == "random_forest":
        return RandomForestRegressor(**params, random_state=SEED, n_jobs=RF_THREADS)
    if algorithm == "hist_gradient_boosting":
        return HistGradientBoostingRegressor(**params, random_state=SEED,
                                             early_stopping=False)
    raise ValueError(f"unknown algorithm: {algorithm}")


def search_one(algorithm, feature_set, X, y, meta, folds):
    """Return every candidate and fold result, plus the CV-MAE winner."""
    if list(X.columns) != features.FEATURE_SETS[feature_set]:
        raise ValueError("feature schema differs from the accepted configuration")
    if set(meta["split"].astype(str)) != {"train"} or (meta["quality_status"] != "clean").any():
        raise ValueError("search requires clean official training observations only")
    x = X.to_numpy(dtype="float64", copy=False)
    target = np.asarray(y, dtype="float64")
    records = []
    for candidate_id, params in SEARCH[algorithm]:
        fold_results = []
        for fold in folds:
            fit_mask = meta["run_id"].isin(fold["fit_runs"]).to_numpy()
            hold_mask = meta["run_id"].isin(fold["held_out_runs"]).to_numpy()
            if np.any(fit_mask & hold_mask) or not fit_mask.any() or not hold_mask.any():
                raise ValueError("invalid CV fold membership")
            model = new_estimator(algorithm, params)
            t0 = time.perf_counter()
            model.fit(x[fit_mask], target[fit_mask])
            fit_s = time.perf_counter() - t0
            predicted = model.predict(x[hold_mask])
            fold_results.append({"fold": fold["fold"], "n_fit": int(fit_mask.sum()),
                                 "n_hold_out": int(hold_mask.sum()),
                                 "mae": metrics.mae(target[hold_mask], predicted),
                                 "rmse": metrics.rmse(target[hold_mask], predicted),
                                 "fit_seconds": fit_s})
        records.append({"algorithm": algorithm, "feature_set": feature_set,
                        "candidate_id": candidate_id, "params": params, "seed": SEED,
                        "rf_threads": RF_THREADS if algorithm == "random_forest" else None,
                        "folds": fold_results,
                        "mean_cv_mae": float(np.mean([f["mae"] for f in fold_results])),
                        "mean_cv_rmse": float(np.mean([f["rmse"] for f in fold_results])),
                        "total_cv_fit_seconds": float(sum(f["fit_seconds"] for f in fold_results))})
    best = min(records, key=lambda r: (r["mean_cv_mae"], r["mean_cv_rmse"], r["candidate_id"]))
    return records, best


def fit_artifact(algorithm, feature_set, selected, X, y):
    if list(X.columns) != features.FEATURE_SETS[feature_set]:
        raise ValueError("feature schema differs from the accepted configuration")
    model = new_estimator(algorithm, selected["params"])
    t0 = time.perf_counter()
    model.fit(X.to_numpy(dtype="float64", copy=False), np.asarray(y, dtype="float64"))
    fit_s = time.perf_counter() - t0
    artifact = {"model": model, "algorithm": algorithm, "feature_set": feature_set,
                "feature_names": tuple(features.FEATURE_SETS[feature_set]),
                "candidate_id": selected["candidate_id"], "params": selected["params"],
                "random_seed": SEED, "n_training_rows": len(y)}
    return artifact, fit_s


def predict_artifact(artifact, X):
    """Validate exact schema and return nonnegative forecasts for DataFrame or live array."""
    if hasattr(X, "columns"):
        if list(X.columns) != list(artifact["feature_names"]):
            raise ValueError("prediction feature names or order do not match artifact")
        array = X.to_numpy(dtype="float64", copy=False)
    else:
        array = np.asarray(X, dtype="float64")
    if array.ndim != 2 or array.shape[1] != len(artifact["feature_names"]):
        raise ValueError("prediction feature width does not match artifact")
    if not np.isfinite(array).all():
        raise ValueError("prediction features must be finite")
    return metrics.clip(artifact["model"].predict(array))


def save_artifact(artifact, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(artifact, path, compress=3)


def load_artifact(path):
    artifact = joblib.load(path)
    if list(artifact["feature_names"]) != features.FEATURE_SETS[artifact["feature_set"]]:
        raise ValueError("saved artifact schema differs from approved feature set")
    return artifact
