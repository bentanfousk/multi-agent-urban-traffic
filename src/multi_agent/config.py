"""Validated runtime configuration for the UT-04 controllers.

The default values are conservative engineering choices, not tuned optima:
they were fixed before any controller comparison was run and are identical
for every scenario and seed.
"""

from dataclasses import asdict, dataclass

from queue_prediction.features import SAMPLING_S

MODES = ("fixed", "reactive", "predictive", "cooperative")
# Observed maximum vehicles on one 285.6 m internal lane in all UT-02 runs; also the
# UT-03 "saturated" population (target >= 38) where the frozen model underpredicts.
SATURATION_QUEUE_VEH = 38


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class ControllerConfig:
    mode: str = "fixed"
    min_green_s: int = 10
    max_green_s: int = 30
    decision_interval_s: int = 10
    switch_threshold_veh: float = 4.0     # hysteresis: waiting score must exceed served score by this
    forecast_weight: float = 0.5          # lambda: weight of the anticipated queue in predictive scores
    forecast_floor_observed: bool = True  # anticipated queue = max(observed, forecast); see PredictivePolicy
    saturation_queue_veh: int = SATURATION_QUEUE_VEH
    coop_spill_ratio: float = 0.8         # downstream lane counts as spilling back at >= ratio * saturation
    coop_block_weight: float = 6.0        # beta, vehicles per fully blocked lane-movement share
    coop_release_weight: float = 1.0      # gamma, weight of upstream outflow pressure
    incident_lock_s: int = 140            # same post-event window as the UT-02 collision policy
    shadow_forecast: bool = True          # compute (but never use) forecasts in fixed/reactive modes

    def validate(self, topology):
        """Check the configuration against the verified signal program. Returns self."""
        if self.mode not in MODES:
            raise ConfigError(f"mode must be one of {MODES}, got {self.mode!r}")
        if self.decision_interval_s != SAMPLING_S:
            raise ConfigError(f"decision interval must equal the {SAMPLING_S} s observation/forecast interval")
        for j, inter in topology.items():
            greens = {p.duration_s for p in inter.green_phases.values()}
            if greens != {self.max_green_s}:
                # Agents can only end a green early; the program itself enforces the maximum.
                raise ConfigError(f"{j}: max_green_s {self.max_green_s} != programmed green {sorted(greens)}")
            if not 0 < self.min_green_s <= self.max_green_s:
                raise ConfigError("need 0 < min_green_s <= max_green_s")
            clearance = sum(p.duration_s for p in inter.phases if p.kind != "green") // len(inter.green_phases)
            if clearance % 5 or self.decision_interval_s % 5:
                raise ConfigError(f"{j}: yellow+all-red {clearance} s breaks the 5 s forecast-support grid")
        if not 0 <= self.forecast_weight <= 1:
            raise ConfigError("forecast_weight must lie in [0, 1]")
        if self.switch_threshold_veh < 0 or self.coop_block_weight < 0 or self.coop_release_weight < 0:
            raise ConfigError("weights and thresholds must be non-negative")
        return self

    def as_dict(self):
        return asdict(self)
