"""Checkpoint 6 validation-only alignment, metrics, grouping and importance."""

import hashlib
import inspect
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from queue_prediction import data, evaluation, features
import ut03_evaluation as workflow


def synthetic_validation():
    pred, raw = [], []
    for scenario in data.SCENARIOS:
        run = f"{scenario}_seed45"
        for t in range(10, 161, 10):
            raw.append({"run_id": run, "scenario_id": scenario, "lane_id": "N1_to_J1_0",
                        "sim_time_s": t, "queue_count": t // 10, "vehicle_count": t // 10 + 1,
                        "mean_speed_mps": 5.0, "arrivals_10s": 1,
                        "tls_phase_index": 0, "phase_elapsed_s": 10})
        pred.append({"run_id": run, "scenario_id": scenario, "lane_id": "N1_to_J1_0",
                     "intersection_id": "J1", "anchor_time_s": 130, "target_time_s": 160,
                     "split": "validation", "quality_status": "clean",
                     data.TARGET: 16, "persistence": 13, "cycle_lag": 9,
                     "rf_primary": 15, "rf_no_signal": 14,
                     "hgb_primary": 15, "hgb_no_signal": 14})
    return pd.DataFrame(pred), pd.DataFrame(raw)


def test_prediction_alignment_and_reconstructed_features():
    pred, raw = synthetic_validation()
    evaluation.validate_predictions(pred, data.load_splits())
    enriched, X = evaluation.reconstruct_validation(pred, raw)
    assert X.shape == (4, 42)
    assert list(X.columns) == features.FEATURE_SETS["primary"]
    assert X["queue_lag_12"].tolist() == [1] * 4
    assert X["queue_lag_4"].tolist() == [9] * 4
    assert enriched["queue_direction"].tolist() == ["growth"] * 4
    assert enriched["severity"].astype(str).tolist() == ["12-19"] * 4
    assert enriched["signal_state"].tolist() == ["green"] * 4
    bad = pred.copy()
    bad.loc[0, "target_time_s"] = 170
    with pytest.raises(ValueError, match="30 s"):
        evaluation.validate_predictions(bad, data.load_splits())
    bad = pred.copy()
    bad.loc[0, data.TARGET] = 15
    with pytest.raises(ValueError, match="raw labels"):
        evaluation.reconstruct_validation(bad, raw)


def test_validation_only_guard_rejects_test_rows():
    pred, _ = synthetic_validation()
    pred.loc[0, "split"] = "test"
    with pytest.raises(ValueError, match="validation predictions only"):
        evaluation.validate_predictions(pred, data.load_splits())
    source = inspect.getsource(workflow.main)
    assert "load_supervised(" not in source
    assert "data.load_raw_run(run) for run in runs" in source


def test_error_metrics_and_empty_peak_category():
    f = pd.DataFrame({data.TARGET: [0, 12, 20], "hgb_primary": [1, 8, 18]})
    r = evaluation.error_summary(f, "hgb_primary")
    assert r["n"] == 3 and r["mae"] == pytest.approx(7 / 3)
    assert r["rmse"] == pytest.approx(np.sqrt(21 / 3))
    assert r["bias"] == pytest.approx(-5 / 3)
    assert r["peak12_n"] == 2 and r["peak12_mae"] == pytest.approx(3)
    assert r["peak12_bias"] == pytest.approx(-3)
    assert r["peak12_recall"] == pytest.approx(.5)
    empty = evaluation.error_summary(f.iloc[:0], "hgb_primary")
    assert empty["n"] == 0 and empty["mae"] is None and empty["bias"] is None


def test_severity_and_signal_groups_include_empty_categories():
    f = pd.DataFrame({data.TARGET: [0, 5, 12, 38], "hgb_primary": [0, 4, 10, 30],
                      "severity": pd.Categorical(["0", "5-11", "12-19", "38+"],
                                                 categories=evaluation.SEVERITY),
                      "signal_state": ["red", "green", "red", "green"]})
    t = evaluation.summary_table(f, "severity", evaluation.SEVERITY, predictors=("hgb_primary",))
    assert t.set_index("severity")["n"].to_dict() == {
        "0": 1, "1-4": 0, "5-11": 1, "12-19": 1, "20-29": 0, "30-37": 0, "38+": 1}
    s = evaluation.summary_table(f, "signal_state", evaluation.SIGNAL_STATES,
                                 predictors=("hgb_primary",))
    assert s.set_index("signal_state").loc["yellow", "n"] == 0


class TwoFeatureModel:
    def predict(self, X):
        return X[:, 0] + X[:, 1]


def test_grouped_permutation_is_joint_and_reproducible():
    X = pd.DataFrame({"queue_lag_0": np.arange(20, dtype=float),
                      "queue_lag_1": np.arange(20, dtype=float)})
    y = X.sum(axis=1).to_numpy()
    artifact = {"feature_names": tuple(X.columns), "model": TwoFeatureModel()}
    groups = {"queue_history": list(X.columns), "feature:queue_lag_0": ["queue_lag_0"]}
    a = evaluation.grouped_permutation_importance(artifact, X, y, groups, repeats=4, seed=7)
    b = evaluation.grouped_permutation_importance(artifact, X, y, groups, repeats=4, seed=7)
    assert a == b
    assert a[0]["importance_mean"] > 0 and a[0]["n_features"] == 2
    with pytest.raises(ValueError, match="invalid permutation group"):
        evaluation.grouped_permutation_importance(artifact, X, y, {"bad": ["future_target"]})


@pytest.mark.data
def test_saved_model_hashes_and_feature_schemas():
    artifacts, saved = workflow.verify_sources()
    assert len(artifacts) == 4 and saved["test_scored"] is False
    for name, artifact in artifacts.items():
        assert tuple(artifact["feature_names"]) == tuple(features.FEATURE_SETS[artifact["feature_set"]])


def test_frozen_protocol_hash_and_model_choice():
    root = data.PROJECT_ROOT
    frozen = json.loads((root / "results/ut03/evaluation/freeze_manifest.json").read_text(encoding="utf-8"))
    protocol = root / frozen["protocol_path"]
    assert hashlib.sha256(protocol.read_bytes()).hexdigest() == frozen["protocol_sha256"]
    assert frozen["selected_model"] == "hgb_primary"
    assert frozen["n_features"] == len(features.FEATURE_SETS["primary"])
    assert frozen["test_scored_at_freeze"] is False
