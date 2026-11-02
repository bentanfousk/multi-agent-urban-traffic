"""Adapter around the frozen UT-03 forecaster (no model, feature or interface change).

`FrozenForecaster.predict_buffers` either returns four forecasts, returns None
(cold start / gap / no signal yet) or raises ValueError. The adapter turns each
outcome into an explicit status so that a policy never sees an exception and
never receives a forecast that violates the input contract. Feature values are
never fabricated, padded or clamped: if the contract is not met there is no
forecast, and the policy falls back to reactive scoring.

The forecast means "stopped vehicles on each incoming lane at t + 30 s if the
fixed-time plan the model was trained on continued". It is NOT a prediction of
the consequences of HOLD or SWITCH.
"""

from dataclasses import dataclass, field

from queue_prediction.deployment import FrozenForecaster
from queue_prediction.features import N_LAGS, SAMPLING_S

from .topology import PROJECT_ROOT

PACKAGE_DIR = PROJECT_ROOT / "results" / "ut03" / "package"

VALID = "VALID"
COLD_START = "COLD_START"                    # fewer than 13 samples (first forecast at t = 130 s)
HISTORY_GAP = "HISTORY_GAP"                  # samples not 10 s apart
SIGNAL_NOT_OBSERVED = "SIGNAL_NOT_OBSERVED"  # no TLS state seen yet
SIGNAL_CENSORED = "SIGNAL_CENSORED"          # start of current lane state not observed: elapsed unknown
YELLOW_STATE = "YELLOW_STATE"                # yellow lane at the anchor (never in training)
UNSUPPORTED_SIGNAL_STATE = "UNSUPPORTED_SIGNAL_STATE"  # (state, elapsed) outside training support
INVALID_CONFIGURATION = "INVALID_CONFIGURATION"        # lane count / IDs / mixed intersections
INVALID_OUTPUT = "INVALID_OUTPUT"
DISABLED = "DISABLED"                        # forecasting not run in this mode
STATUSES = (VALID, COLD_START, HISTORY_GAP, SIGNAL_NOT_OBSERVED, SIGNAL_CENSORED, YELLOW_STATE,
            UNSUPPORTED_SIGNAL_STATE, INVALID_CONFIGURATION, INVALID_OUTPUT, DISABLED)


@dataclass(frozen=True)
class ForecastResult:
    sim_time_s: int
    status: str
    values: dict = field(default_factory=dict)          # lane_id -> predicted stopped vehicles at t + 30
    saturated_lanes: frozenset = frozenset()
    reason: str = ""

    @property
    def valid(self):
        return self.status == VALID


def classify_error(message):
    if "outside training support" in message:
        return UNSUPPORTED_SIGNAL_STATE
    if "unsupported lane signal state" in message:
        return YELLOW_STATE
    if "invalid model output" in message:
        return INVALID_OUTPUT
    return INVALID_CONFIGURATION


class FrozenForecastAdapter:
    def __init__(self, forecaster, saturation_queue_veh):
        self.forecaster = forecaster
        self.saturation_queue_veh = saturation_queue_veh

    @classmethod
    def from_package(cls, saturation_queue_veh, package_dir=PACKAGE_DIR):
        return cls(FrozenForecaster.from_package(package_dir), saturation_queue_veh)

    @staticmethod
    def precheck(buffers):
        """Status explaining why predict_buffers would return None (or a censored state), else None."""
        for b in buffers:
            if len(b.samples) < N_LAGS:
                return COLD_START, f"{b.lane_id}: {len(b.samples)}/{N_LAGS} samples"
        for b in buffers:
            times = [s[0] for s in b.samples]
            if any(t2 - t1 != SAMPLING_S for t1, t2 in zip(times, times[1:])):
                return HISTORY_GAP, f"{b.lane_id}: non-contiguous samples"
        for b in buffers:
            if b.signal[0] is None:
                return SIGNAL_NOT_OBSERVED, b.lane_id
            if b.tracker.censored:
                return SIGNAL_CENSORED, f"{b.lane_id}: lane-state start not observed"
        return None

    def forecast(self, t, buffers):
        pre = self.precheck(buffers) if len(buffers) == 4 else None
        if pre:
            return ForecastResult(t, pre[0], reason=pre[1])
        try:
            result = self.forecaster.predict_buffers(list(buffers))
        except ValueError as exc:
            return ForecastResult(t, classify_error(str(exc)), reason=str(exc))
        if result is None:
            return ForecastResult(t, COLD_START, reason="predict_buffers returned None")
        lane_ids, values = result
        by_lane = {lane: float(v) for lane, v in zip(lane_ids, values)}  # map by ID, never by position
        saturated = frozenset(b.lane_id for b in buffers if b.samples[-1][1] >= self.saturation_queue_veh)
        return ForecastResult(t, VALID, by_lane, saturated)
