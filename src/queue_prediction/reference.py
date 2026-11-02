"""Reference predictors (no learned parameters).

M0 Persistence:  yhat(t+30) = queue at t            (`queue_lag_0`)
Cycle-lag (diagnostic only): yhat(t+30) = queue at t-40 (`queue_lag_4`), i.e. one
    70 s cycle before the target time. It exploits the fixed-time 70 s cycle
    of `baseline_fixed`, so it is a reference for this network, not a
    deployment assumption: under adaptive (UT-04) control the cycle length
    changes and the lag loses its meaning.
"""

import numpy as np

from .features import FEATURE_SETS


class LagPredictor:
    """Returns one input column. Accepts a DataFrame or a plain array in `feature_names` order
    (the live UT-04 batch from `features.intersection_batch` is a plain array)."""

    def __init__(self, column, feature_names=tuple(FEATURE_SETS["primary"])):
        self.column = column
        self.feature_names = tuple(feature_names)

    def fit(self, X, y=None):
        return self

    def predict(self, X):
        if hasattr(X, "columns"):
            return np.asarray(X[self.column], dtype="float64")
        return np.asarray(X, dtype="float64")[:, self.feature_names.index(self.column)]


def persistence():
    return LagPredictor("queue_lag_0")


def cycle_lag():
    return LagPredictor("queue_lag_4")
