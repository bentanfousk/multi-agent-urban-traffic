"""Checkpoint 5: grouped CV, feature schema, deterministic fits and artifact inference."""

import numpy as np
import pandas as pd
import pytest

from queue_prediction import data, features, modeling
from traffic_data import schema
import ut03_modeling as workflow


def training_meta():
    rows = []
    for scenario in data.SCENARIOS:
        for seed in (42, 43, 44):
            for i in range(3):
                rows.append({"run_id": f"{scenario}_seed{seed}", "scenario_id": scenario,
                             "split": "train", "quality_status": "clean", "anchor_time_s": 130 + 10 * i})
    return pd.DataFrame(rows)


def matrix(n, feature_set="no_signal"):
    rng = np.random.default_rng(7)
    cols = features.FEATURE_SETS[feature_set]
    return pd.DataFrame(rng.uniform(0, 10, (n, len(cols))), columns=cols)


def test_three_balanced_run_folds_are_isolated():
    meta = training_meta()
    folds = modeling.balanced_run_folds(meta)
    assert len(folds) == 3
    held = []
    for i, fold in enumerate(folds):
        assert len(fold["held_out_runs"]) == 4
        assert {r.split("_seed")[0] for r in fold["held_out_runs"]} == set(data.SCENARIOS)
        assert all(r.endswith(f"seed{42+i}") for r in fold["held_out_runs"])
        assert not set(fold["held_out_runs"]) & set(fold["fit_runs"])
        held.extend(fold["held_out_runs"])
    assert len(set(held)) == 12
    with pytest.raises(ValueError, match="training runs only"):
        modeling.balanced_run_folds(meta.assign(split="test"))


def test_search_rejects_wrong_schema_and_nonclean_rows(monkeypatch):
    meta = training_meta()
    X, y = matrix(len(meta)), pd.Series(np.arange(len(meta)) % 7)
    folds = modeling.balanced_run_folds(meta)
    monkeypatch.setitem(modeling.SEARCH, "random_forest", [("tiny", dict(
        n_estimators=4, max_depth=3, min_samples_leaf=1, max_features=1.0))])
    with pytest.raises(ValueError, match="schema"):
        modeling.search_one("random_forest", "no_signal", X[X.columns[::-1]], y, meta, folds)
    with pytest.raises(ValueError, match="clean official training"):
        modeling.search_one("random_forest", "no_signal", X, y, meta.assign(quality_status="teleport_affected"), folds)
    records, winner = modeling.search_one("random_forest", "no_signal", X, y, meta, folds)
    assert len(records) == 1 and len(winner["folds"]) == 3
    assert all(f["n_hold_out"] == 12 and f["n_fit"] == 24 for f in winner["folds"])


@pytest.mark.parametrize("algorithm,params", [
    ("random_forest", dict(n_estimators=8, max_depth=4, min_samples_leaf=1, max_features=0.7)),
    ("hist_gradient_boosting", dict(max_iter=8, learning_rate=0.1, max_leaf_nodes=7,
                                    min_samples_leaf=2, l2_regularization=0.1)),
])
def test_determinism_save_load_and_four_lane_batch(tmp_path, algorithm, params):
    X = matrix(40)
    y = pd.Series(np.arange(40) % 9, dtype="float64")
    selected = {"candidate_id": "test", "params": params}
    a, _ = modeling.fit_artifact(algorithm, "no_signal", selected, X, y)
    b, _ = modeling.fit_artifact(algorithm, "no_signal", selected, X, y)
    # Parallel forest reductions can differ in their last floating-point bit.
    np.testing.assert_allclose(modeling.predict_artifact(a, X), modeling.predict_artifact(b, X),
                               rtol=0, atol=1e-12)
    path = tmp_path / "model.joblib"
    modeling.save_artifact(a, path)
    loaded = modeling.load_artifact(path)
    four = X.iloc[:4].to_numpy()
    p = modeling.predict_artifact(loaded, four)
    assert p.shape == (4,) and np.isfinite(p).all() and (p >= 0).all()
    np.testing.assert_allclose(p, modeling.predict_artifact(a, X.iloc[:4]), rtol=0, atol=1e-12)
    with pytest.raises(ValueError, match="order"):
        modeling.predict_artifact(loaded, X[X.columns[::-1]])
    with pytest.raises(ValueError, match="width"):
        modeling.predict_artifact(loaded, np.zeros((4, 39)))


def test_workflow_prepares_train_and_validation_only(monkeypatch):
    rows = []
    for scenario in data.SCENARIOS:
        for seed, split in [(42, "train"), (43, "train"), (44, "train"),
                            (45, "validation"), (46, "test")]:
            row = dict.fromkeys(schema.SUPERVISED_FIELDS, 0)
            row.update(run_id=f"{scenario}_seed{seed}", scenario_id=scenario, seed=seed,
                       intersection_id="J1", lane_id="N1_to_J1_0", approach="N", approach_group="NS",
                       anchor_time_s=130, target_time_s=160, quality_status="clean",
                       collision_affected="false", quality_reason="", tls_phase_index=0,
                       phase_elapsed_s=10, split=split)
            for k in range(13):
                row[f"vehicle_count_lag_{k}"] = 1
                row[f"mean_speed_lag_{k}"] = 5.0
            if split == "test":
                row["mean_speed_lag_0"] = np.nan  # would fail if test features were constructed
            rows.append(row)
    frame = pd.DataFrame(rows)
    got = workflow.prepare(frame)
    assert set(got) == {(c, s) for c in workflow.CONFIGS for s in ("train", "validation")}
    assert all(len(got[(c, "train")][1]) == 12 for c in workflow.CONFIGS)
