"""UT-04 intelligent multi-agent traffic-signal prototype.

One `IntersectionAgent` per signalised junction (J1-J4), a single
`SimulationCoordinator` that owns the only TraCI connection, an independent
`SignalSafetySupervisor`, and the frozen UT-03 forecaster used through
`FrozenForecastAdapter`. Accepted UT-01/02/03 modules are imported, never edited.
"""

import os

# joblib/loky (used by the frozen scikit-learn model) probes physical cores with `wmic`,
# which is missing on recent Windows and prints a harmless traceback; give it the count.
os.environ.setdefault("LOKY_MAX_CPU_COUNT", str(os.cpu_count() or 1))

import warnings

warnings.filterwarnings("ignore", message="Could not find the number of physical cores")
