# UT-03 selected forecasting interface for future UT-04 integration

**Status:** integration contract, not an agent or signal controller. The
selected model is frozen `hgb_primary` under `ut03_test_protocol_v1.0.md`.
`results/ut03/package/` contains a byte-identical copy of the selected
joblib artifact, the approved feature manifest, and version metadata.

## Loading and compatibility

Install the project's Python package from `src/` and use Python 3.12.12,
scikit-learn 1.4.2, NumPy 1.26.4, pandas 2.2.2 and joblib 1.4.2 for the
verified environment. Joblib is Python pickle based; load only this trusted,
hash-verified artifact. `FrozenForecaster.from_package()` checks both model
and feature-manifest SHA-256 values and checks the ordered 42-feature schema.
Model SHA-256:
`b12a3b1f17999d150455ea5d74bebb5cd1ebf7c9c6f955a5d70f2434c318c83f`.

```python
from queue_prediction.deployment import FrozenForecaster

forecaster = FrozenForecaster.from_package("results/ut03/package")
# Once four LaneFeatureBuffer instances for one intersection are ready:
result = forecaster.predict_buffers(buffers)
if result is not None:
    lane_ids, queue_t_plus_30 = result
```

Initialize once per process and keep the model in memory. Loading is excluded
from the steady-state latency benchmark. The package metadata points to the
validation and official test results, and records the frozen protocol hash.

## Input contract

Create one `LaneFeatureBuffer` for each of the four mapped incoming lanes at
an intersection. Use `config/intersection_lanes.json` link indices. After
every 1 s SUMO step, pass the time in seconds, current lane vehicle IDs, and
current TLS state string to `on_step`. At every 10 s sample, pass stopped
vehicle count, total vehicle count, and lane mean speed in m/s to `on_sample`.
The buffer counts arrivals over the current 10 s interval. Use exactly 13
contiguous samples from t-120 through t. Do not cross lane/run boundaries or
use any observation after t.

The approved feature order is queue lags 0..12, vehicle-count lags 0..12,
mean-speed lags 0..12, `arrivals_10s`, `lane_signal_green`,
`lane_signal_elapsed_s`. Lag 0 is at t and lag k is at t-10k seconds. The
signal state is determined from this lane's controlled links, and elapsed
time is the duration in the **lane-level state**, tracked every second. It
is not the raw phase elapsed time. Zero-vehicle speed is represented as
13.89 m/s, the verified incoming-lane speed limit; missing occupied-lane
speed is invalid. `FeatureBuilder` handles the identical rule for offline
anchor rows.

No identifiers, scenario, absolute time, target, quality flags or future
signal plans enter the 42-value matrix. `predict_matrix` accepts a DataFrame
in the exact approved column order or a finite n×42 NumPy array (n=4 for one
intersection);
`predict_rows` applies the accepted feature builder to UT-02-style anchor
rows. `predict_buffers` sorts lanes by lane ID and returns those IDs with four
nonnegative, finite real-valued predictions. Each output is the predicted
stopped-vehicle count for that lane at t+30 s. Outputs are not rounded or
capacity capped.

## Cold start and errors

`predict_buffers` returns `None` until all four lanes have 13 contiguous
samples and a current signal observation. It raises `ValueError` for wrong
batch size, duplicate/unknown lanes, lanes from different intersections, a
wrong feature width/order, non-finite inputs, yellow lane state, or a
state/duration pair outside the observed training support. The underlying accepted
feature pipeline rejects missing speeds on occupied lanes, missing required
features, or unknown signal-program mappings. A caller should log failures
and avoid using a forecast when the input contract is not met; fallback
behavior belongs to UT-04 design and is **not** specified as model switching.

Training and official test data use the fixed-time `baseline_fixed` signal
program. Yellow lane states were not represented at prediction anchors, and
adaptive-control state durations and traffic dynamics are untested. The
no-signal HGB artifact exists as an experiment, not a validated adaptive
fallback. UT-04 must monitor these support limits, especially saturation:
on 419 test targets >=38, selected HGB MAE was 5.0188 with bias -4.9557,
worse than persistence MAE 2.1814. Deployment or control decisions require
separate UT-04 validation.

## Measured latency

The warm, in-process four-lane test benchmark used 300 repetitions on the
recorded Windows host. Construction median/p95/max was
0.1523/0.2627/1.7320 ms; inference was 15.9661/23.7522/197.1542 ms.
Model loading was excluded. The observed maximum combined stages remain
under the provisional 1 s intersection target on this host; no hardware
extrapolation is warranted.
