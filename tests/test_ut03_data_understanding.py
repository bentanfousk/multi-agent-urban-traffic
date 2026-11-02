"""UT-03 Checkpoint 3: typed loader and descriptive analyses."""

import json

import numpy as np
import pandas as pd
import pytest

from queue_prediction import data, eda
from traffic_data import schema


def frame(rows):
    """Minimal supervised-like frame with the columns the analyses use."""
    base = {"run_id": "r", "scenario_id": "low", "intersection_id": "J1", "lane_id": "N1_to_J1_0",
            "approach_group": "NS", "anchor_time_s": 200, "target_time_s": 230, "quality_status": "clean",
            "quality_reason": "", "split": "train", "tls_phase_index": 0, "phase_elapsed_s": 10,
            "arrivals_10s": 0, data.TARGET: 0}
    for k in range(13):
        base.update({f"queue_lag_{k}": 0, f"vehicle_count_lag_{k}": 1, f"mean_speed_lag_{k}": 5.0})
    df = pd.DataFrame([{**base, **r} for r in rows])
    df["split"] = pd.Categorical(df["split"], categories=data.SPLITS)
    df["scenario_id"] = pd.Categorical(df["scenario_id"], categories=data.SCENARIOS)
    return df


def test_peak_thresholds_use_clean_training_targets_only():
    rows = ([{data.TARGET: v} for v in range(100)]                                  # clean train 0..99
            + [{data.TARGET: 1000, "quality_status": "teleport_affected"}] * 50      # flagged train
            + [{data.TARGET: 5000, "split": "validation"}] * 50 + [{data.TARGET: 9000, "split": "test"}] * 50)
    th = data.training_peak_thresholds(frame(rows))
    assert th == {"primary": pytest.approx(94.05), "sensitivity": pytest.approx(89.1)}


def test_lane_has_green_truth_table():
    df = frame([{"tls_phase_index": p, "approach_group": g} for p in (0, 3, 5) for g in ("NS", "EW")])
    assert data.lane_has_green(df).tolist() == [True, False, False, True, False, False]


def test_queue_level_shares_partition_the_samples():
    df = frame([{data.TARGET: v} for v in (0, 0, 1, 4, 5, 11, 12, 30)])
    row = eda.queue_level_table(df).iloc[0]
    assert row["zero"] + row["1-4"] + row["5-11"] + row[">=12"] == pytest.approx(1.0)
    assert (row["zero"], row[">=12"]) == (0.25, 0.25)


def test_missing_speed_violation_is_counted():
    df = frame([{}, {"vehicle_count_lag_3": 0, "mean_speed_lag_3": np.nan},   # consistent
                {"vehicle_count_lag_5": 0}])                                   # speed present on empty lane
    assert eda.missing_speed_table(df)["null_iff_empty_violations"].sum() == 1


def test_peak_persistence_probabilities():
    # (queue at t, target): two persistent peaks, one onset, one decay, one quiet sample
    pairs = [(15, 13), (20, 14), (2, 12), (13, 1), (0, 0)]
    df = frame([{"queue_lag_0": q, data.TARGET: y} for q, y in pairs])
    _, persist = eda.peak_tables(df, thresholds={"primary": 12, "sensitivity": 5})
    row = persist[(persist["threshold"] == "primary") & (persist["scenario_id"] == "all")].iloc[0]
    assert row["peak_samples"] == 3
    assert row["P(peak at t+30 | peak at t)"] == pytest.approx(2 / 3, abs=1e-4)  # tables round to 4 decimals
    assert row["onset_share (peak at t+30, not at t)"] == pytest.approx(1 / 3, abs=1e-4)


def test_post_demand_split_at_3600():
    df = frame([{"anchor_time_s": 3590, "target_time_s": 3620, data.TARGET: 4},
                {"anchor_time_s": 3600, "target_time_s": 3630, data.TARGET: 0}])
    table, straddle = eda.post_demand_table(df)
    assert set(table["period"]) == {"demand (<3600 s)", "post (>=3600 s)"} and straddle == 1


def test_loader_rejects_foreign_columns_and_unassigned_runs(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text("a,b\n1,2\n")
    with pytest.raises(ValueError, match="schema"):
        data.load_supervised(bad)
    good = tmp_path / "ok.csv"
    pd.DataFrame([{c: 0 for c in schema.SUPERVISED_FIELDS}]).assign(run_id="x").to_csv(good, index=False)
    splits = tmp_path / "splits.json"
    splits.write_text(json.dumps({"unit": "run_id", "assignment": {"y": "train"}}))
    with pytest.raises(ValueError, match="without a split"):
        data.load_supervised(good, splits)


@pytest.mark.data
def test_real_dataset_dimensions_types_and_thresholds():
    if not data.SUPERVISED_FILE.is_file():
        pytest.skip("UT-02 dataset not present")
    df = data.load_supervised()
    ov = eda.overview(df)
    assert (ov["samples"], ov["runs"], ov["lanes"]) == (129600, 20, 16)
    assert ov["split_runs"] == {"train": 12, "validation": 4, "test": 4}
    assert ov["scenarios"] == {"low": 5, "medium": 5, "high": 5, "asymmetric": 5}
    assert ov["duplicate_keys"] == 0 and ov["label_offset_s"] == [30]
    assert df["collision_affected"].dtype == "string" and df[data.TARGET].dtype == "int64"
    assert eda.thresholds_check(df)["match"] == {"primary": True, "sensitivity": True}
    assert eda.missing_speed_table(df)["null_iff_empty_violations"].sum() == 0
