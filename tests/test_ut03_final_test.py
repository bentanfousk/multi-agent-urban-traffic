"""Frozen Checkpoint 7 preflight and UT-04 forecasting interface tests.

These tests use validation inputs only and never score official test rows.
"""

import json

import numpy as np
import pandas as pd
import pytest

from queue_prediction import data, deployment, features, latency, modeling
import ut03_final_test as workflow


def forecaster():
    return deployment.FrozenForecaster.from_package(data.PROJECT_ROOT / "results/ut03/package")


def test_frozen_preflight_and_package_hashes(monkeypatch, tmp_path):
    monkeypatch.setattr(workflow, "OUT", tmp_path / "not_scored")
    frozen, selected, others, hashes = workflow.preflight()
    assert frozen["protocol_version"] == "1.0"
    assert tuple(selected.feature_names) == tuple(features.FEATURE_SETS["primary"])
    assert set(others) == {"rf_primary", "hgb_no_signal"}
    assert len(hashes) == 3
    (tmp_path / "not_scored").mkdir()
    with pytest.raises(FileExistsError, match="cannot run twice"):
        workflow.preflight()


def test_package_load_and_identical_validation_predictions():
    packaged = forecaster()
    original = modeling.load_artifact(data.PROJECT_ROOT / "results/ut03/modeling/models/hgb_primary.joblib")
    frame = pd.read_csv(data.PROJECT_ROOT / "results/ut03/modeling/validation_predictions.csv", nrows=4)
    # Construct from accepted raw validation anchors, then compare both copies.
    run = frame["run_id"].iloc[0]
    raw = data.load_raw_run(run)
    rows = []
    for item in frame.itertuples():
        lane = raw.loc[raw["lane_id"] == item.lane_id].set_index("sim_time_s")
        anchor = lane.loc[item.anchor_time_s]
        row = {"lane_id": item.lane_id, "tls_phase_index": anchor["tls_phase_index"],
               "phase_elapsed_s": anchor["phase_elapsed_s"],
               "arrivals_10s": anchor["arrivals_10s"]}
        for k in range(13):
            prior = lane.loc[item.anchor_time_s - 10 * k]
            row[f"queue_lag_{k}"] = prior["queue_count"]
            row[f"vehicle_count_lag_{k}"] = prior["vehicle_count"]
            row[f"mean_speed_lag_{k}"] = prior["mean_speed_mps"]
        rows.append(row)
    X = features.FeatureBuilder("primary").fit(pd.DataFrame(rows)).transform(pd.DataFrame(rows))
    expected = modeling.predict_artifact(original, X)
    np.testing.assert_allclose(packaged.predict_matrix(X), expected, rtol=0, atol=1e-12)
    np.testing.assert_allclose(packaged.predict_matrix(X), frame["hgb_primary"], rtol=0, atol=1e-10)
    np.testing.assert_allclose(packaged.predict_rows(pd.DataFrame(rows)), expected, rtol=0, atol=1e-12)


def test_four_lane_batch_and_cold_start():
    model = forecaster()
    raw = data.load_raw_run("medium_seed45")  # validation run
    buffers = latency.filled_buffers(raw, "J1", 2000, "primary")
    result = model.predict_buffers(buffers)
    assert result is not None
    lanes, prediction = result
    assert len(lanes) == 4 and prediction.shape == (4,)
    assert np.isfinite(prediction).all() and (prediction >= 0).all()
    np.testing.assert_array_equal(model.predict_buffers(buffers)[1], prediction)
    buffers[0].samples.clear()
    assert model.predict_buffers(buffers) is None
    with pytest.raises(ValueError, match="exactly four"):
        model.predict_buffers(buffers[:3])
    with pytest.raises(ValueError, match="duplicate lane"):
        model.predict_buffers([buffers[0], buffers[0], buffers[2], buffers[3]])
    buffers = latency.filled_buffers(raw, "J1", 2000, "primary")
    buffers[0].signal = ("yellow", 1)
    with pytest.raises(ValueError, match="unsupported lane signal state"):
        model.predict_buffers(buffers)


def test_invalid_matrix_and_nonnegative_postprocessing():
    model = forecaster()
    matrix = pd.DataFrame(np.zeros((4, 42)), columns=model.feature_names)
    with pytest.raises(ValueError, match="names or order"):
        model.predict_matrix(matrix[list(reversed(model.feature_names))])
    with pytest.raises(ValueError, match="finite"):
        model.predict_matrix(matrix.assign(queue_lag_0=np.nan))
    with pytest.raises(ValueError, match="width"):
        model.predict_matrix(np.zeros((4, 40)))

    class NegativeModel:
        def predict(self, X):
            return np.full(len(X), -2.0)

    model.artifact = {**model.artifact, "model": NegativeModel()}
    np.testing.assert_array_equal(model.predict_matrix(matrix), np.zeros(4))


def test_package_metadata_and_selected_schema():
    package = data.PROJECT_ROOT / "results/ut03/package"
    metadata = json.loads((package / "metadata.json").read_text(encoding="utf-8"))
    assert deployment.file_sha256(package / "model.joblib") == metadata["model_sha256"]
    assert deployment.file_sha256(package / "feature_manifest.json") == metadata["feature_manifest_sha256"]
    assert metadata["n_features"] == 42
    assert metadata["model_format"] == "joblib"


def test_one_time_result_manifest_integrity_without_rescoring():
    root = data.PROJECT_ROOT
    out = root / "results/ut03/final_test"
    state = json.loads((out / "execution_state.json").read_text(encoding="utf-8"))
    run = json.loads((out / "run_manifest.json").read_text(encoding="utf-8"))
    freeze = json.loads((root / "results/ut03/evaluation/freeze_manifest.json").read_text(encoding="utf-8"))
    assert state["status"] == "completed" and state["n_scored"] == 25920
    assert run["protocol_sha256"] == freeze["protocol_sha256"]
    assert run["selected_model_sha256"] == freeze["selected_model_sha256"]
    assert run["population_primary"] == "all valid official test observations"
    assert run["population_conflict_resolved_before_scoring"] is True
    for relative, expected in run["output_sha256"].items():
        assert deployment.file_sha256(out / relative) == expected, relative
