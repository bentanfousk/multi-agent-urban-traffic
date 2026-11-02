"""Exact historical offsets and t+30 labels on synthetic series (UT-02, Step 3)."""

import pytest
from conftest import make_row

from traffic_data import features
from traffic_data.schema import LAG_OFFSETS


def test_lag_offsets_are_0_to_120_every_10():
    assert LAG_OFFSETS == [0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120]


def test_anchor_range_and_count(series):
    samples, stats = features.build_samples(series)
    anchors = [s["anchor_time_s"] for s in samples]
    # first anchor needs t-120 >= 10, last needs t+30 <= 500
    assert anchors[0] == 130 and anchors[-1] == 470
    assert len(samples) == (470 - 130) // 10 + 1 == 35
    assert stats == {"samples": 35, "no_full_history": 12, "no_label": 3}


def test_lags_and_label_values_are_exact(series):
    samples, _ = features.build_samples(series)
    for s in samples:
        t = s["anchor_time_s"]
        for k in range(13):
            assert s[f"queue_lag_{k}"] == (t - 10 * k) // 10
            assert s[f"vehicle_count_lag_{k}"] == (t - 10 * k) // 10 + 1
            assert s[f"mean_speed_lag_{k}"] == (t - 10 * k) / 100
        assert s["target_time_s"] - t == 30
        assert s["target_queue_t_plus_30"] == (t + 30) // 10


def test_anchor_only_features_come_from_anchor_row():
    rows = [make_row(t, phase=(t // 10) % 6, elapsed=t % 7 + 1, arrivals=t // 10) for t in range(10, 301, 10)]
    for s in features.build_samples(rows)[0]:
        t = s["anchor_time_s"]
        assert (s["tls_phase_index"], s["phase_elapsed_s"], s["arrivals_10s"]) == ((t // 10) % 6, t % 7 + 1, t // 10)


def test_no_predictor_uses_a_time_after_the_anchor(series):
    # Make every value after t=250 recognisable; anchors <= 250 must not contain them as predictors.
    rows = [make_row(t, queue=999 if t > 250 else t // 10, vehicles=1000) for t in range(10, 501, 10)]
    for s in features.build_samples(rows)[0]:
        if s["anchor_time_s"] <= 250:
            assert all(s[f"queue_lag_{k}"] != 999 for k in range(13))


def test_missing_history_timestamp_removes_windows_without_nearest_matching(series):
    rows = [r for r in series if r["sim_time_s"] != 200]
    samples, stats = features.build_samples(rows)
    anchors = {s["anchor_time_s"] for s in samples}
    # windows whose history contains 200: anchors 200..320; window whose label is 200: anchor 170
    removed = set(range(200, 321, 10)) | {170}
    assert anchors == set(range(130, 471, 10)) - removed
    assert len(samples) == 35 - 14


def test_missing_label_is_never_replaced_by_a_neighbour(series):
    rows = [r for r in series if r["sim_time_s"] != 480]
    anchors = {s["anchor_time_s"] for s in features.build_samples(rows)[0]}
    assert 450 not in anchors  # label 480 missing
    assert 460 in anchors      # label 490 present


def test_windows_never_cross_runs_or_lanes():
    rows = ([make_row(t, run_id="a", queue=1, vehicles=1) for t in range(10, 201, 10)]
            + [make_row(t, run_id="b", queue=2, vehicles=2) for t in range(10, 201, 10)]
            + [make_row(t, run_id="a", lane="W1_to_J1_0", queue=3, vehicles=3) for t in range(10, 201, 10)])
    expected = {("a", "N1_to_J1_0"): 1, ("b", "N1_to_J1_0"): 2, ("a", "W1_to_J1_0"): 3}
    samples, _ = features.build_samples(rows)
    for s in samples:
        v = expected[(s["run_id"], s["lane_id"])]
        assert {s[f"queue_lag_{k}"] for k in range(13)} == {v} and s["target_queue_t_plus_30"] == v


def test_duplicate_observation_is_rejected(series):
    with pytest.raises(ValueError, match="duplicate"):
        features.build_samples(series + [make_row(100)])


def test_run_shorter_than_window_yields_no_samples():
    samples, stats = features.build_samples([make_row(t) for t in range(10, 150, 10)])  # 10..140
    assert samples == []
    assert "samples" not in stats and stats["no_full_history"] == 12 and stats["no_label"] == 2
