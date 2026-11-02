"""Deterministic evaluation populations (filtering and retrospective reporting only, never predictors).

Several masks use the observed target (peaks, saturation) or quality metadata
computed over a window that includes t+30; they must never enter X.
"""

import pandas as pd

from .data import DEMAND_END_S, PEAK_THRESHOLDS, TARGET, training_peak_thresholds

SATURATION_VEHICLES = 38  # about full storage of a 285 m lane (UT-03 Data Understanding)


def verified_thresholds(df):
    """Peak thresholds recomputed from clean training targets; must equal the specified 12 / 5."""
    derived = training_peak_thresholds(df)
    if derived != {k: float(v) for k, v in PEAK_THRESHOLDS.items()}:
        raise ValueError(f"training-derived thresholds {derived} differ from {PEAK_THRESHOLDS}")
    return dict(PEAK_THRESHOLDS)


def masks(frame, thresholds=PEAK_THRESHOLDS):
    """{name: boolean Series aligned with frame}. `frame` needs target and meta columns."""
    status = frame["quality_status"]
    y = frame[TARGET]
    return {
        "all": pd.Series(True, index=frame.index),
        "clean": status == "clean",
        "flagged": status.isin(["collision_affected", "teleport_affected"]),
        "collision_affected": status == "collision_affected",
        "teleport_affected": status == "teleport_affected",
        "post_demand": frame["anchor_time_s"] >= DEMAND_END_S,
        "demand_period": frame["anchor_time_s"] < DEMAND_END_S,
        f"peak_ge_{thresholds['primary']}": y >= thresholds["primary"],
        f"peak_ge_{thresholds['sensitivity']}": y >= thresholds["sensitivity"],
        f"saturated_ge_{SATURATION_VEHICLES}": y >= SATURATION_VEHICLES,
    }


def population_table(frame, thresholds=PEAK_THRESHOLDS):
    m = masks(frame, thresholds)
    rows = []
    for split, g in frame.groupby("split", observed=True):
        rows.append({"split": split, **{name: int(mask.loc[g.index].sum()) for name, mask in m.items()}})
    return pd.DataFrame(rows)
