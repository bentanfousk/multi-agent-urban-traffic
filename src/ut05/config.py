"""UT-05 controller configuration: UT-04 `ControllerConfig` plus the new modes and parameters.

The UT-04 validation (program timing, 10 s grid, weights) is reused unchanged by validating a
copy whose mode is the closest UT-04 mode.
"""

from dataclasses import dataclass, replace

from multi_agent.config import MODES as UT04_MODES
from multi_agent.config import ConfigError, ControllerConfig

UT05_MODES = ("priority", "ped_coop", "ped_reactive", "rl", "full_rules")
MODES = UT04_MODES + UT05_MODES
BASE_MODE = {"priority": "cooperative", "ped_coop": "cooperative", "ped_reactive": "reactive",
             "rl": "reactive", "full_rules": "cooperative"}
COOPERATIVE_MODES = ("cooperative", "priority", "ped_coop", "full_rules", "rl")   # neighbour messages exchanged
EMERGENCY_MODES = ("priority", "full_rules", "rl")    # ambulance perception + ETA messages + EXTEND allowed


@dataclass(frozen=True)
class UT05Config(ControllerConfig):
    # Emergency vehicles (mode "priority")
    max_emergency_green_s: int = 60      # hard cap on a green held for an ambulance
    eta_horizon_s: int = 40              # act on an upstream ETA message only if ETA <= this
    # Pedestrians (modes "ped_coop" / "ped_reactive")
    ped_weight: float = 1.0              # w_p: waiting pedestrians added to the red group's score
    ped_max_wait_s: int = 30             # X: force SWITCH when a pedestrian waited this long (set on dev seed
                                         # 47: max ped wait seen 40 s, so 60 s could never fire)
    ped_speed_mps: float = 1.2           # design walking speed for the pedestrian minimum green
    ped_rules: bool = True               # supervisor pedestrian checks (ped network only)

    def validate(self, topology):
        if self.mode not in MODES:
            raise ConfigError(f"mode must be one of {MODES}, got {self.mode!r}")
        ControllerConfig.validate(replace(self, mode=BASE_MODE.get(self.mode, self.mode)), topology)
        if self.max_emergency_green_s < self.max_green_s:
            raise ConfigError("max_emergency_green_s must be >= max_green_s")
        if self.ped_weight < 0 or self.ped_max_wait_s <= 0 or self.ped_speed_mps <= 0:
            raise ConfigError("pedestrian parameters must be positive")
        return self
