"""Leakage-safe feature construction for UT-03 (offline) and UT-04 (live inference).

Two code paths produce the same feature vector:
- `make_xy` builds features from the UT-02 supervised dataset (training/evaluation);
- `LaneFeatureBuffer` builds them from live TraCI observations (UT-04 agents).
Equivalence is tested against a real SUMO run (tests/test_ut03_signal.py).

The transformation is deterministic and has no learned parameters.
`FeatureBuilder.fit` only validates columns, so the builder can sit inside a
scikit-learn Pipeline and be "refitted" per cross-validation fold without
seeing other data.
"""

from collections import deque

import numpy as np
import pandas as pd
from sklearn.base import BaseEstimator, TransformerMixin

from . import signal
from .data import TARGET

N_LAGS = 13
SAMPLING_S = 10
EMPTY_LANE_SPEED_MPS = 13.89  # speed limit of all 16 incoming lanes in network/urban.net.xml (verified)

LAG_FEATURES = ([f"queue_lag_{k}" for k in range(N_LAGS)]
                + [f"vehicle_count_lag_{k}" for k in range(N_LAGS)]
                + [f"mean_speed_lag_{k}" for k in range(N_LAGS)])
SIGNAL_FEATURES = ["lane_signal_green", "lane_signal_elapsed_s"]
FEATURE_SETS = {
    "primary": LAG_FEATURES + ["arrivals_10s"] + SIGNAL_FEATURES,
    "no_signal": LAG_FEATURES + ["arrivals_10s"],
}
# Never predictors: identifiers, absolute time, target, future-derived quality metadata.
EXCLUDED = {"run_id", "seed", "scenario_id", "split", "intersection_id", "lane_id", "approach", "approach_group",
            "anchor_time_s", "target_time_s", TARGET, "collision_affected", "quality_status", "quality_reason",
            "tls_phase_index", "phase_elapsed_s"}
META_COLUMNS = ["run_id", "scenario_id", "seed", "split", "intersection_id", "lane_id", "approach_group",
                "anchor_time_s", "target_time_s", "quality_status", "collision_affected"]


class UnexpectedMissingValue(ValueError):
    pass


def fill_empty_lane_speed(df):
    """Fill mean_speed_lag_k with 13.89 m/s where, and only where, the lane was empty.

    Raises if a speed is missing on an occupied lane or any other feature is missing.
    """
    out = df.copy()
    for k in range(N_LAGS):
        speed, count = f"mean_speed_lag_{k}", f"vehicle_count_lag_{k}"
        missing = out[speed].isna()
        unexpected = missing & (out[count] != 0)
        if unexpected.any():
            raise UnexpectedMissingValue(f"{speed}: {int(unexpected.sum())} missing values on occupied lanes")
        present_on_empty = ~missing & (out[count] == 0)
        if present_on_empty.any():
            raise UnexpectedMissingValue(f"{speed}: {int(present_on_empty.sum())} speeds on empty lanes")
        out[speed] = out[speed].fillna(EMPTY_LANE_SPEED_MPS)
    return out


def add_signal_features(df, program=None, lane_links=None):
    """Lane-level signal state and elapsed time reconstructed from the observed phase (see signal.py)."""
    program = program or signal.load_program()
    lane_links = lane_links or signal.load_lane_links()
    out = df.copy()
    keys = out[["lane_id", "tls_phase_index", "phase_elapsed_s"]].drop_duplicates()
    rows = []
    for lane, phase, elapsed in keys.itertuples(index=False):
        tls, links = lane_links[lane]
        state, lane_elapsed = signal.reconstruct(int(phase), int(elapsed), links, program[tls])
        rows.append((lane, phase, elapsed, state, lane_elapsed))
    lut = pd.DataFrame(rows, columns=["lane_id", "tls_phase_index", "phase_elapsed_s", "lane_signal_state",
                                      "lane_signal_elapsed_s"])
    out = out.merge(lut, on=["lane_id", "tls_phase_index", "phase_elapsed_s"], how="left", validate="many_to_one")
    out["lane_signal_green"] = (out["lane_signal_state"] == "green").astype("int64")
    out["lane_signal_elapsed_s"] = out["lane_signal_elapsed_s"].astype("int64")
    return out


class FeatureBuilder(BaseEstimator, TransformerMixin):
    """Stateless, deterministic transformer from supervised rows to the model matrix."""

    def __init__(self, feature_set="primary"):
        self.feature_set = feature_set

    def fit(self, df, y=None):
        cols = FEATURE_SETS[self.feature_set]
        leaked = set(cols) & EXCLUDED
        if leaked:
            raise ValueError(f"excluded columns in feature set: {sorted(leaked)}")
        self.feature_names_out_ = list(cols)
        return self

    def transform(self, df):
        out = fill_empty_lane_speed(df)
        if self.feature_set == "primary":
            out = add_signal_features(out)
        X = out[FEATURE_SETS[self.feature_set]]
        if X.isna().any().any():
            raise UnexpectedMissingValue(f"missing values remain in {X.columns[X.isna().any()].tolist()}")
        return X.astype("float64").reset_index(drop=True)

    def get_feature_names_out(self, input_features=None):
        return np.array(self.feature_names_out_)


def make_xy(df, feature_set="primary"):
    """(X, y, meta) with identical row order; meta holds identifiers for grouping and auditing only."""
    df = df.sort_values(["run_id", "intersection_id", "lane_id", "anchor_time_s"], kind="mergesort")
    X = FeatureBuilder(feature_set).fit(df).transform(df)
    y = df[TARGET].reset_index(drop=True)
    meta = df[[c for c in META_COLUMNS if c in df.columns]].reset_index(drop=True)
    return X, y, meta


# ------------------------------------------------------------------------- live inference (UT-04)
class LaneFeatureBuffer:
    """Builds the feature vector for one lane from live TraCI observations.

    Per 1 s step:  on_step(T, lane vehicle IDs, TLS state string)
    Per 10 s step: on_sample(T, halting count, vehicle count, mean speed)
    features() returns None until 13 contiguous samples (120 s of history) exist.
    """

    def __init__(self, lane_id, link_indices, feature_set="primary", begin_s=0.0):
        self.lane_id = lane_id
        self.feature_set = feature_set
        self.samples = deque(maxlen=N_LAGS)  # (T, queue, vehicles, speed)
        self.tracker = signal.LaneSignalTracker(link_indices, begin_s=begin_s)
        self.prev_ids = set()
        self.entries = 0
        self.arrivals = None
        self.signal = (None, None)

    def on_step(self, traci_time, vehicle_ids, tls_state):
        ids = set(vehicle_ids)
        self.entries += len(ids - self.prev_ids)
        self.prev_ids = ids
        self.signal = self.tracker.update(traci_time, tls_state)

    def on_sample(self, traci_time, halting, vehicles, mean_speed):
        # UT-02 stores speeds rounded to 4 decimals and an empty lane as null; mirror both.
        speed = round(mean_speed, 4) if vehicles > 0 else EMPTY_LANE_SPEED_MPS
        self.samples.append((int(round(traci_time)), int(halting), int(vehicles), speed))
        self.arrivals, self.entries = self.entries, 0

    def features(self):
        if len(self.samples) < N_LAGS:
            return None
        times = [s[0] for s in self.samples]
        if any(b - a != SAMPLING_S for a, b in zip(times, times[1:])):
            return None  # gap in history: never build a window across missing samples
        newest_first = list(reversed(self.samples))
        f = {}
        for k, (_, q, n, v) in enumerate(newest_first):
            f[f"queue_lag_{k}"], f[f"vehicle_count_lag_{k}"], f[f"mean_speed_lag_{k}"] = q, n, v
        f["arrivals_10s"] = self.arrivals
        if self.feature_set == "primary":
            state, elapsed = self.signal
            if state is None or elapsed is None:
                return None  # no signal observation yet
            f["lane_signal_green"] = int(state == "green")
            f["lane_signal_elapsed_s"] = int(round(elapsed))
        return np.array([f[c] for c in FEATURE_SETS[self.feature_set]], dtype="float64")


def intersection_batch(buffers):
    """(lane_ids, 4 x n_features matrix) for one intersection, or None if any lane lacks full history."""
    rows = [(b.lane_id, b.features()) for b in sorted(buffers, key=lambda b: b.lane_id)]
    if any(v is None for _, v in rows):
        return None
    return [lane for lane, _ in rows], np.vstack([v for _, v in rows])
