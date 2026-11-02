"""Latency benchmarks for four-lane intersection batches (UT-04 deployment budget).

Two stages are timed separately, after warm-up, single-threaded, with model
loading excluded:
  1. input construction: `features.intersection_batch(buffers)` from live lane buffers
  2. model inference:   `predict(batch)` on the resulting 4 x n_features matrix
"""

import platform
import time

import numpy as np
import pandas as pd

from . import features, signal


def _time_ms(fn, n_warmup, n_repeat):
    for _ in range(n_warmup):
        fn()
    samples = np.empty(n_repeat)
    for i in range(n_repeat):
        t0 = time.perf_counter_ns()
        fn()
        samples[i] = (time.perf_counter_ns() - t0) / 1e6
    return {"median_ms": float(np.median(samples)), "p95_ms": float(np.percentile(samples, 95)),
            "max_ms": float(samples.max()), "mean_ms": float(samples.mean()), "n": n_repeat}


def filled_buffers(raw, intersection_id, anchor_time, feature_set="primary"):
    """Live lane buffers replayed from UT-02 raw observations (history up to anchor_time)."""
    links = signal.load_lane_links()
    program = signal.load_program()[intersection_id]
    buffers = []
    for lane, g in raw[raw["intersection_id"] == intersection_id].groupby("lane_id"):
        b = features.LaneFeatureBuffer(lane, links[lane][1], feature_set)
        hist = g[(g["sim_time_s"] <= anchor_time) & (g["sim_time_s"] > anchor_time - 130)].sort_values("sim_time_s")
        for r in hist.itertuples():
            b.samples.append((r.sim_time_s, r.queue_count, r.vehicle_count,
                              r.mean_speed_mps if r.vehicle_count > 0 else features.EMPTY_LANE_SPEED_MPS))
        last = hist.iloc[-1]
        b.arrivals = int(last["arrivals_10s"])
        b.signal = signal.reconstruct(int(last["tls_phase_index"]), int(last["phase_elapsed_s"]),
                                      links[lane][1], program)
        buffers.append(b)
    return buffers


def benchmark_intersection(predict, buffers, n_warmup=50, n_repeat=1000):
    batch = features.intersection_batch(buffers)
    if batch is None:
        raise ValueError("buffers do not hold 13 contiguous samples")
    _, X = batch
    return {
        "input_construction": _time_ms(lambda: features.intersection_batch(buffers), n_warmup, n_repeat),
        "inference": _time_ms(lambda: predict(X), n_warmup, n_repeat),
        "batch_shape": list(X.shape),
        "environment": {"python": platform.python_version(), "processor": platform.processor(),
                        "machine": platform.machine(), "pandas": pd.__version__, "numpy": np.__version__},
    }
