"""UT-03 Checkpoint 4: feature pipeline, leakage rules, populations and reference predictors."""

import numpy as np
import pandas as pd
import pytest

from queue_prediction import data, features, latency, populations, reference
from traffic_data import schema


def rows(n_times=20, lane="N1_to_J1_0", run="r1", **overrides):
    """Synthetic supervised rows. queue_lag_k = anchor/10 - k so every lag is distinguishable."""
    out = []
    for i in range(n_times):
        t = 130 + 10 * i
        r = {c: 0 for c in schema.SUPERVISED_FIELDS}
        r.update(run_id=run, scenario_id="low", seed=1, intersection_id="J1", lane_id=lane, approach="N",
                 approach_group="NS", anchor_time_s=t, target_time_s=t + 30, quality_status="clean",
                 collision_affected="false", quality_reason="", tls_phase_index=0, phase_elapsed_s=10,
                 arrivals_10s=2, split="train")
        for k in range(13):
            r[f"queue_lag_{k}"] = t // 10 - k
            r[f"vehicle_count_lag_{k}"] = t // 10 - k + 1
            r[f"mean_speed_lag_{k}"] = 5.0
        r[data.TARGET] = t // 10 + 3
        r.update(overrides)
        out.append(r)
    df = pd.DataFrame(out)
    df["split"] = pd.Categorical(df["split"], categories=data.SPLITS)
    return df


def test_feature_allowlist_is_exact():
    lags = [f"{f}_lag_{k}" for f in ("queue", "vehicle_count", "mean_speed") for k in range(13)]
    assert features.FEATURE_SETS["no_signal"] == lags + ["arrivals_10s"]
    assert features.FEATURE_SETS["primary"] == lags + ["arrivals_10s", "lane_signal_green", "lane_signal_elapsed_s"]
    for cols in features.FEATURE_SETS.values():
        assert not set(cols) & features.EXCLUDED


def test_excluded_columns_never_reach_x():
    X, _, meta = features.make_xy(rows(), "primary")
    for c in ("run_id", "seed", "scenario_id", "target_time_s", data.TARGET, "quality_status",
              "collision_affected", "quality_reason", "anchor_time_s", "lane_id", "intersection_id",
              "tls_phase_index", "phase_elapsed_s"):
        assert c not in X.columns
    assert {"run_id", "lane_id", "anchor_time_s", "quality_status"} <= set(meta.columns)


def test_lag_semantics_and_target_alignment():
    X, y, meta = features.make_xy(rows(), "no_signal")
    for i, t in enumerate(meta["anchor_time_s"]):
        assert [X.at[i, f"queue_lag_{k}"] for k in range(13)] == [t // 10 - k for k in range(13)]
        assert y[i] == t // 10 + 3  # the target is never a feature
    assert not any(c.startswith("target") for c in X.columns)


def test_signal_features_from_phase():
    df = pd.concat([rows(1, tls_phase_index=3, phase_elapsed_s=5),                      # NS lane, EW green
                    rows(1, lane="W1_to_J1_0", tls_phase_index=3, phase_elapsed_s=5)])  # EW lane, EW green
    X, _, meta = features.make_xy(df, "primary")
    got = {lane: (X.at[i, "lane_signal_green"], X.at[i, "lane_signal_elapsed_s"]) for i, lane in enumerate(meta["lane_id"])}
    assert got == {"N1_to_J1_0": (0, 7), "W1_to_J1_0": (1, 5)}


def test_empty_lane_speed_is_filled_and_unexpected_missing_values_raise():
    ok = rows(2, vehicle_count_lag_3=0, mean_speed_lag_3=np.nan)
    X, _, _ = features.make_xy(ok, "no_signal")
    assert (X["mean_speed_lag_3"] == features.EMPTY_LANE_SPEED_MPS).all()
    with pytest.raises(features.UnexpectedMissingValue, match="occupied"):
        features.make_xy(rows(2, mean_speed_lag_5=np.nan), "no_signal")
    with pytest.raises(features.UnexpectedMissingValue, match="empty"):
        features.make_xy(rows(2, vehicle_count_lag_2=0), "no_signal")  # speed present on empty lane


def test_preprocessing_is_deterministic_and_order_independent():
    df = pd.concat([rows(), rows(lane="W1_to_J1_0", tls_phase_index=5, phase_elapsed_s=2)])
    a, ya, _ = features.make_xy(df, "primary")
    b, yb, _ = features.make_xy(df.sample(frac=1, random_state=3), "primary")
    pd.testing.assert_frame_equal(a, b)
    pd.testing.assert_series_equal(ya, yb)


def test_feature_builder_has_no_learned_state():
    fb = features.FeatureBuilder("primary").fit(rows())
    assert set(vars(fb)) == {"feature_set", "feature_names_out_"}  # nothing fitted from data values


def test_reference_predictors():
    X, _, _ = features.make_xy(rows(), "primary")
    assert np.array_equal(reference.persistence().predict(X), X["queue_lag_0"].values)
    assert np.array_equal(reference.cycle_lag().predict(X), X["queue_lag_4"].values)
    assert np.array_equal(reference.cycle_lag().predict(X.values), X["queue_lag_4"].values)  # plain array (UT-04)


def test_population_masks():
    df = rows(4)
    df[data.TARGET] = [0, 5, 12, 38]
    df["quality_status"] = ["clean", "collision_affected", "teleport_affected", "clean"]
    df["anchor_time_s"] = [100, 3590, 3600, 4000]
    m = populations.masks(df)
    assert m["clean"].tolist() == [True, False, False, True]
    assert m["flagged"].tolist() == [False, True, True, False]
    assert m["post_demand"].tolist() == [False, False, True, True]
    assert m["peak_ge_12"].tolist() == [False, False, True, True]
    assert m["peak_ge_5"].tolist() == [False, True, True, True]
    assert m["saturated_ge_38"].tolist() == [False, False, False, True]


def test_live_buffer_cold_start_gap_and_four_lane_batch():
    b = features.LaneFeatureBuffer("N1_to_J1_0", (0, 1, 2))
    for T in range(1, 121):
        b.on_step(T, [], "GGgrrrGGgrrr")
        if T % 10 == 0:
            b.on_sample(T, 0, 0, 13.89)
    assert b.features() is None  # 12 samples < 13: cold start
    b.on_step(130, ["v1"], "GGgrrrGGgrrr"); b.on_sample(130, 0, 1, 12.3456789)
    f = b.features()
    assert f is not None and f[features.FEATURE_SETS["primary"].index("mean_speed_lag_0")] == 12.3457
    gap = features.LaneFeatureBuffer("x", (0,))
    for T in list(range(10, 131, 10)) + [150]:  # 140 missing
        gap.on_sample(T, 0, 0, 0)
    assert gap.features() is None
    lanes = ["W1_to_J1_0", "J2_to_J1_0", "N1_to_J1_0", "J3_to_J1_0"]
    buffers = []
    for lane in lanes:
        lb = features.LaneFeatureBuffer(lane, (0, 1, 2))
        for T in range(10, 131, 10):
            lb.on_step(T, [], "GGgrrrGGgrrr"); lb.on_sample(T, 1, 2, 3.0)
        buffers.append(lb)
    ids, Xb = features.intersection_batch(buffers)
    assert ids == sorted(lanes) and Xb.shape == (4, len(features.FEATURE_SETS["primary"]))


def test_live_no_signal_ablation_needs_no_signal_observation():
    b = features.LaneFeatureBuffer("N1_to_J1_0", (), feature_set="no_signal")
    for t in range(10, 131, 10):
        b.on_sample(t, 0, 0, 0)
    vector = b.features()
    assert vector is not None
    assert len(vector) == len(features.FEATURE_SETS["no_signal"])
    assert vector[features.FEATURE_SETS["no_signal"].index("mean_speed_lag_0")] == 13.89


@pytest.mark.data
def test_official_splits_unchanged_and_thresholds():
    df = data.load_supervised()
    assert (df.groupby("run_id")["split"].nunique() == 1).all()
    assert df.groupby("run_id")["split"].first().to_dict() == data.load_splits()
    assert populations.verified_thresholds(df) == {"primary": 12, "sensitivity": 5}


@pytest.mark.data
def test_real_features_have_no_missing_values_and_observed_signal_states():
    df = data.load_supervised()
    X, _, _ = features.make_xy(df[df["split"] == "train"], "primary")
    assert not X.isna().any().any() and X.shape[1] == 42
    states = set(map(tuple, X[["lane_signal_green", "lane_signal_elapsed_s"]].drop_duplicates().values.tolist()))
    assert states == {(1.0, 10.0), (1.0, 20.0), (1.0, 30.0), (1.0, 5.0), (1.0, 15.0), (1.0, 25.0),
                      (0.0, 37.0), (0.0, 7.0), (0.0, 17.0), (0.0, 27.0), (0.0, 2.0), (0.0, 12.0),
                      (0.0, 22.0), (0.0, 32.0)}


@pytest.mark.data
def test_latency_harness_on_four_lane_batch():
    raw = data.load_raw_run("medium_seed45")
    res = latency.benchmark_intersection(reference.persistence().predict, latency.filled_buffers(raw, "J1", 2000),
                                         n_warmup=5, n_repeat=50)
    assert res["batch_shape"] == [4, 42]
    assert res["input_construction"]["n"] == 50 and res["inference"]["p95_ms"] >= 0
