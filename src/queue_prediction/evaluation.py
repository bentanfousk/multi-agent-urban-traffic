"""Validation-only UT-03 error analysis and permutation diagnostics.

All future-target and queue-change groupings here are retrospective evaluation
metadata. They never enter a prediction matrix. Only seed-45 validation raw
runs are read; the official test rows are not opened or scored.
"""

import numpy as np
import pandas as pd

from . import data, features, metrics, signal

PREDICTORS = ("persistence", "cycle_lag", "rf_primary", "rf_no_signal",
              "hgb_primary", "hgb_no_signal")
ML_PREDICTORS = PREDICTORS[2:]
SEVERITY = ("0", "1-4", "5-11", "12-19", "20-29", "30-37", "38+")
SIGNAL_STATES = ("green", "yellow", "red")
ELAPSED_BINS = ("0-10", "11-20", "21-30", "31-40")
THRESHOLDS = {"primary": 12, "sensitivity": 5}


def validate_predictions(frame, assignment):
    """Reject non-validation rows, duplicate keys, misaligned labels and bad predictions."""
    required = {"run_id", "scenario_id", "lane_id", "intersection_id", "anchor_time_s",
                "target_time_s", "split", "quality_status", data.TARGET, *PREDICTORS}
    if not required <= set(frame.columns):
        raise ValueError(f"missing prediction columns: {sorted(required - set(frame.columns))}")
    if frame.empty or set(frame["split"]) != {"validation"}:
        raise ValueError("analysis accepts validation predictions only")
    if frame["run_id"].nunique() != 4 or any(assignment.get(r) != "validation" for r in frame["run_id"]):
        raise ValueError("prediction runs differ from official validation assignment")
    if frame.duplicated(["run_id", "lane_id", "anchor_time_s"]).any():
        raise ValueError("duplicate prediction key")
    if not (frame["target_time_s"] - frame["anchor_time_s"] == 30).all():
        raise ValueError("target is not 30 s after anchor")
    if not np.isfinite(frame[[data.TARGET, *PREDICTORS]].to_numpy(dtype="float64")).all():
        raise ValueError("nonfinite target or prediction")
    if (frame[list(PREDICTORS)] < 0).any().any():
        raise ValueError("negative saved prediction")


def reconstruct_validation(predictions, raw):
    """Align saved predictions to validation raw records and accepted feature builder.

    Returns an enriched evaluation frame and the approved primary X. Lag
    shifts are grouped by run and lane and their exact timestamps are checked.
    """
    raw = raw.sort_values(["run_id", "lane_id", "sim_time_s"], kind="mergesort").copy()
    if set(raw["run_id"]) != set(predictions["run_id"]):
        raise ValueError("raw runs and prediction runs differ")
    if raw.duplicated(["run_id", "lane_id", "sim_time_s"]).any():
        raise ValueError("duplicate raw key")
    g = raw.groupby(["run_id", "lane_id"], sort=False)
    for k in range(13):
        raw[f"lag_time_{k}"] = g["sim_time_s"].shift(k)
        for source, name in (("queue_count", "queue"), ("vehicle_count", "vehicle_count"),
                             ("mean_speed_mps", "mean_speed")):
            raw[f"{name}_lag_{k}"] = g[source].shift(k)
    raw["future_queue"] = g["queue_count"].shift(-3)
    raw["future_time"] = g["sim_time_s"].shift(-3)
    anchor = raw.rename(columns={"sim_time_s": "anchor_time_s"})
    joined = predictions.merge(anchor, on=["run_id", "lane_id", "anchor_time_s"],
                               how="left", validate="one_to_one", sort=False,
                               suffixes=("", "_raw"))
    if len(joined) != len(predictions) or joined["queue_count"].isna().any():
        raise ValueError("prediction/anchor alignment failed")
    for k in range(13):
        if not (joined[f"lag_time_{k}"] == joined["anchor_time_s"] - 10 * k).all():
            raise ValueError(f"lag {k} crosses a boundary or has a time gap")
    if not (joined["future_time"] == joined["target_time_s"]).all():
        raise ValueError("future label time differs from saved target time")
    if not np.array_equal(joined["future_queue"].to_numpy(), joined[data.TARGET].to_numpy()):
        raise ValueError("saved targets differ from validation raw labels")
    if not np.array_equal(joined["queue_count"].to_numpy(), joined["persistence"].to_numpy()):
        raise ValueError("persistence differs from raw anchor queue")
    if not np.array_equal(joined["queue_lag_4"].to_numpy(), joined["cycle_lag"].to_numpy()):
        raise ValueError("cycle lag differs from raw t-40 queue")
    X = features.FeatureBuilder("primary").fit(joined).transform(joined)
    with_signal = features.add_signal_features(joined)
    result = predictions.copy().reset_index(drop=True)
    result["signal_state"] = with_signal["lane_signal_state"].to_numpy()
    result["signal_elapsed_s"] = with_signal["lane_signal_elapsed_s"].to_numpy()
    result["signal_elapsed_bin"] = pd.cut(result["signal_elapsed_s"],
                                           bins=[-1, 10, 20, 30, 40], labels=ELAPSED_BINS)
    result["current_queue"] = result["persistence"]
    delta = result[data.TARGET] - result["current_queue"]
    result["queue_direction"] = np.select([delta > 0, delta < 0], ["growth", "decline"], default="stable")
    result["severity"] = pd.cut(result[data.TARGET],
                                 bins=[-0.5, 0.5, 4.5, 11.5, 19.5, 29.5, 37.5, np.inf],
                                 labels=SEVERITY)
    result["post_demand"] = result["anchor_time_s"] >= data.DEMAND_END_S
    if result["severity"].isna().any() or result["signal_elapsed_bin"].isna().any():
        raise ValueError("unclassified severity or signal elapsed time")
    return result, X


def error_summary(frame, predictor):
    """Point and peak metrics, signed bias and absolute-error distribution."""
    y = frame[data.TARGET].to_numpy(dtype="float64")
    p = frame[predictor].to_numpy(dtype="float64")
    out = {"predictor": predictor, **metrics.evaluate(y, p, THRESHOLDS)}
    if len(y) == 0:
        return {**out, **{k: None for k in ("bias", "error_std", "abs_q50", "abs_q90", "abs_q95",
                                               "abs_q99", "abs_max", "underprediction_share",
                                               "overprediction_share")}}
    e = p - y
    a = np.abs(e)
    out.update(bias=float(e.mean()), error_std=float(e.std()),
               abs_q50=float(np.quantile(a, .5)), abs_q90=float(np.quantile(a, .9)),
               abs_q95=float(np.quantile(a, .95)), abs_q99=float(np.quantile(a, .99)),
               abs_max=float(a.max()), underprediction_share=float((e < 0).mean()),
               overprediction_share=float((e > 0).mean()))
    return out


def summary_table(frame, by=None, categories=None, predictors=PREDICTORS):
    """Evaluate identical rows for all predictors, including explicit empty groups."""
    rows = []
    if by is None:
        groups = [(None, frame)]
    elif categories is not None:
        groups = [(name, frame.loc[frame[by] == name]) for name in categories]
    else:
        groups = frame.groupby(by, observed=True, sort=True)
    names = [by] if isinstance(by, str) else (list(by) if by else [])
    for key, part in groups:
        values = key if isinstance(key, tuple) else (key,)
        group_values = dict(zip(names, values))
        for predictor in predictors:
            rows.append({**group_values, **error_summary(part, predictor)})
    return pd.DataFrame(rows)


def grouped_permutation_importance(artifact, X, y, groups, repeats=3, seed=42):
    """MAE increase after jointly permuting all columns of each named group.

    One row permutation is shared within a group, preserving within-family
    relationships. This is descriptive and conditional on the supplied sample.
    """
    names = list(artifact["feature_names"])
    if list(X.columns) != names:
        raise ValueError("permutation matrix does not match model feature schema")
    array = X.to_numpy(dtype="float64", copy=False)
    target = np.asarray(y, dtype="float64")
    if array.shape[0] != len(target) or len(target) < 2:
        raise ValueError("permutation sample must have aligned rows")
    # In-memory thread setting only: avoids parallel summation noise. No model
    # parameters, saved artifact, or predictions used for selection are changed.
    model = artifact["model"]
    if hasattr(model, "n_jobs"):
        model.n_jobs = 1
    baseline = metrics.mae(target, metrics.clip(model.predict(array)))
    rng = np.random.default_rng(seed)
    rows = []
    for group_name, columns in groups.items():
        if not columns or not set(columns) <= set(names):
            raise ValueError(f"invalid permutation group: {group_name}")
        indices = [names.index(c) for c in columns]
        deltas = []
        for _ in range(repeats):
            order = rng.permutation(len(target))
            changed = array.copy()
            changed[:, indices] = array[order][:, indices]
            deltas.append(metrics.mae(target, metrics.clip(model.predict(changed))) - baseline)
        rows.append({"group": group_name, "features": ",".join(columns),
                     "n_features": len(columns), "n_sample": len(target),
                     "repeats": repeats, "seed": seed, "baseline_mae": baseline,
                     "importance_mean": float(np.mean(deltas)),
                     "importance_std": float(np.std(deltas)),
                     "importance_repeats": deltas})
    return rows


def importance_groups():
    """Five families and every single primary feature for a common comparison."""
    families = {
        "queue_history": [f"queue_lag_{k}" for k in range(13)],
        "vehicle_count_history": [f"vehicle_count_lag_{k}" for k in range(13)],
        "mean_speed_history": [f"mean_speed_lag_{k}" for k in range(13)],
        "arrivals": ["arrivals_10s"],
        "current_signal": ["lane_signal_green", "lane_signal_elapsed_s"],
    }
    individual = {f"feature:{name}": [name] for name in features.FEATURE_SETS["primary"]}
    return {**families, **individual}


def paired_run_differences(frame, candidates=ML_PREDICTORS,
                           references=("persistence", "cycle_lag")):
    """Per-run paired MAE differences and whole-run bootstrap intervals."""
    rows, intervals = [], []
    for candidate in candidates:
        for baseline in references:
            for run, part in frame.groupby("run_id", sort=True):
                y = part[data.TARGET]
                rows.append({"run_id": run, "scenario_id": part["scenario_id"].iloc[0],
                             "candidate": candidate, "reference": baseline, "n": len(part),
                             "candidate_mae": metrics.mae(y, part[candidate]),
                             "reference_mae": metrics.mae(y, part[baseline]),
                             "mae_difference": metrics.mae(y, part[candidate]) - metrics.mae(y, part[baseline])})
            intervals.append({"candidate": candidate, "reference": baseline,
                              **metrics.cluster_bootstrap_mae_diff(frame, candidate, baseline,
                                                                  ["run_id"], n_boot=2000, seed=42)})
    return pd.DataFrame(rows), pd.DataFrame(intervals)
