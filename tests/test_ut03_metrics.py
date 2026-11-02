"""UT-03 evaluation metrics with hand-computed expectations."""

import math

import numpy as np
import pandas as pd
import pytest

from queue_prediction import metrics

Y = np.array([0, 2, 12, 20])
P = np.array([1, 2, 6, 25])


def test_mae_rmse():
    assert metrics.mae(Y, P) == pytest.approx((1 + 0 + 6 + 5) / 4)
    assert metrics.rmse(Y, P) == pytest.approx(math.sqrt((1 + 0 + 36 + 25) / 4))


def test_predictions_are_clipped_at_zero():
    assert metrics.mae([0, 1], [-3, 1]) == 0.0


def test_peak_metrics():
    assert metrics.peak_mae(Y, P, 12) == pytest.approx((6 + 5) / 2)
    assert metrics.peak_bias(Y, P, 12) == pytest.approx((-6 + 5) / 2)
    assert metrics.peak_recall(Y, P, 12) == pytest.approx(0.5)  # 6 < 12, 25 >= 12
    assert metrics.peak_mae(Y, P, 100) is None                   # no peaks -> undefined, not 0


def test_skill():
    assert metrics.skill(0.75, 1.0) == pytest.approx(0.25)
    assert metrics.skill(1.0, 0.0) is None


def test_empty_population_reports_n_zero():
    assert metrics.evaluate([], [], {"primary": 12}) == {"n": 0, "mae": None, "rmse": None}


def test_breakdown_by_group():
    f = pd.DataFrame({"g": ["a", "a", "b"], "target_queue_t_plus_30": [1, 3, 10], "p": [1, 1, 4]})
    t = metrics.breakdown(f, ["p"], ["g"], {"primary": 12})
    assert t.set_index("g")["mae"].to_dict() == {"a": 1.0, "b": 6.0}


def test_cluster_bootstrap_resamples_whole_clusters():
    f = pd.DataFrame({"run_id": ["r1"] * 3 + ["r2"] * 3, "target_queue_t_plus_30": [0] * 6,
                      "a": [1, 1, 1, 3, 3, 3], "b": [0] * 6})
    res = metrics.cluster_bootstrap_mae_diff(f, "a", "b", ["run_id"], n_boot=500, seed=1)
    assert res["point"] == pytest.approx(2.0) and res["n_clusters"] == 2
    assert res["ci_low"] == pytest.approx(1.0) and res["ci_high"] == pytest.approx(3.0)
    again = metrics.cluster_bootstrap_mae_diff(f, "a", "b", ["run_id"], n_boot=500, seed=1)
    assert again == res  # deterministic for a fixed seed
