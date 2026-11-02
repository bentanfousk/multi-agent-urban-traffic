"""Evaluation metrics for 30 s queue forecasts (UT-03).

Point metrics on a population P (predictions are clipped to >= 0 before scoring):
    MAE        = mean |y - yhat|
    RMSE       = sqrt(mean (y - yhat)^2)
    Peak-MAE   = MAE on {y >= tau}
    Peak bias  = mean (yhat - y) on {y >= tau}   (negative = peaks under-predicted)
    Peak recall= share of {y >= tau} with yhat >= tau
    Skill      = 1 - MAE_model / MAE_reference

Uncertainty: cluster bootstrap over whole runs (the independent units) and, as
a finer but optimistic alternative, over run x lane series. The official
validation and test splits contain only FOUR runs each (one per scenario), so
run-level intervals are coarse and lane-series intervals ignore the
correlation between lanes of one run.
"""

import numpy as np
import pandas as pd


def clip(yhat):
    return np.clip(np.asarray(yhat, dtype="float64"), 0, None)


def mae(y, yhat):
    return float(np.mean(np.abs(np.asarray(y, "float64") - clip(yhat))))


def rmse(y, yhat):
    return float(np.sqrt(np.mean((np.asarray(y, "float64") - clip(yhat)) ** 2)))


def _peak(y, yhat, tau):
    y = np.asarray(y, "float64")
    sel = y >= tau
    return y[sel], clip(yhat)[sel]


def peak_mae(y, yhat, tau):
    yp, pp = _peak(y, yhat, tau)
    return float(np.mean(np.abs(yp - pp))) if yp.size else None


def peak_bias(y, yhat, tau):
    yp, pp = _peak(y, yhat, tau)
    return float(np.mean(pp - yp)) if yp.size else None


def peak_recall(y, yhat, tau):
    yp, pp = _peak(y, yhat, tau)
    return float(np.mean(pp >= tau)) if yp.size else None


def skill(model_mae, reference_mae):
    return 1.0 - model_mae / reference_mae if reference_mae else None


def evaluate(y, yhat, thresholds):
    if len(y) == 0:  # empty population: report n = 0 explicitly instead of NaN metrics
        return {"n": 0, "mae": None, "rmse": None}
    out = {"n": int(len(y)), "mae": mae(y, yhat), "rmse": rmse(y, yhat)}
    for name, tau in thresholds.items():
        out[f"peak{tau}_n"] = int((np.asarray(y) >= tau).sum())
        out[f"peak{tau}_mae"] = peak_mae(y, yhat, tau)
        out[f"peak{tau}_bias"] = peak_bias(y, yhat, tau)
        out[f"peak{tau}_recall"] = peak_recall(y, yhat, tau)
    return out


def breakdown(frame, pred_cols, by, thresholds, target="target_queue_t_plus_30"):
    """One row per group and predictor."""
    rows = []
    groups = [((), frame)] if not by else frame.groupby(by, observed=True)
    for key, g in groups:
        key = key if isinstance(key, tuple) else (key,)
        for name in pred_cols:
            rows.append({**dict(zip(by or [], key)), "predictor": name,
                         **evaluate(g[target].values, g[name].values, thresholds)})
    return pd.DataFrame(rows)


def cluster_bootstrap_mae_diff(frame, pred_a, pred_b, cluster_cols, n_boot=2000, seed=0,
                               target="target_queue_t_plus_30"):
    """95 % percentile interval of MAE(a) - MAE(b), resampling whole clusters with replacement."""
    err_a = np.abs(frame[target].values - clip(frame[pred_a].values))
    err_b = np.abs(frame[target].values - clip(frame[pred_b].values))
    keys = frame[cluster_cols].astype(str).agg("|".join, axis=1) if len(cluster_cols) > 1 \
        else frame[cluster_cols[0]].astype(str)
    codes, uniques = pd.factorize(keys, sort=True)
    sums_a = np.bincount(codes, weights=err_a)
    sums_b = np.bincount(codes, weights=err_b)
    counts = np.bincount(codes)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(uniques), size=(n_boot, len(uniques)))
    diffs = sums_a[idx].sum(1) / counts[idx].sum(1) - sums_b[idx].sum(1) / counts[idx].sum(1)
    point = err_a.mean() - err_b.mean()
    return {"point": float(point), "ci_low": float(np.percentile(diffs, 2.5)),
            "ci_high": float(np.percentile(diffs, 97.5)), "n_clusters": int(len(uniques)),
            "cluster": "+".join(cluster_cols), "n_boot": n_boot, "seed": seed}
