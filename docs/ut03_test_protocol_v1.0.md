# UT-03 final test evaluation protocol v1.0

**Frozen at Checkpoint 6, before official test prediction or performance scoring.**
Checkpoint 5's declared selection rule and the Checkpoint 6 validation review
select `hgb_primary` for the one official test assessment. Test outcomes must
not be used to retune, replace, recalibrate, or reselect the model. Any later
experiment requires a separately versioned protocol and must be labeled
exploratory; it cannot replace the frozen test result.

## Fixed inputs and model

- Model: `results/ut03/modeling/models/hgb_primary.joblib`, SHA-256
  `b12a3b1f17999d150455ea5d74bebb5cd1ebf7c9c6f955a5d70f2434c318c83f`.
- Feature manifest: `results/ut03/data_preparation/feature_manifest.json`,
  SHA-256 `3b0acf2899ba5473f3dcaafb88d933150a4024bbf7afe99e43feb0b2c08cad22`.
- Official split manifest: `data/processed/splits.json`, SHA-256
  `2830ab446a14f67b9dbda9d79fab23dd9ee27ce997e970245290fd0978af8955`.
- Exact ordered schema (42): `queue_lag_0` through `queue_lag_12`,
  `vehicle_count_lag_0` through `vehicle_count_lag_12`,
  `mean_speed_lag_0` through `mean_speed_lag_12`, `arrivals_10s`,
  `lane_signal_green`, `lane_signal_elapsed_s`. Each stated range is ascending
  integer order and must match the saved feature manifest byte for byte.
- Use the accepted deterministic `FeatureBuilder("primary")`; fill missing
  speed with 13.89 m/s only for an empty lane, reject unexpected missingness.
  Reconstruct lane signal state and its elapsed duration from the verified
  network/program mappings, not `phase_elapsed_s` alone. Reject unseen or
  unconstructable inputs and report their counts. Identifiers, quality labels,
  future target, absolute time and future signal plans are never model inputs.
- Load the saved model after verifying its SHA-256 and feature schema. Predict
  in the official test rows' stable key order. Preserve `run_id`,
  `intersection_id`, `lane_id`, `anchor_time_s`, and `target_time_s` for
  alignment and evaluation only. Use the artifact's existing prediction
  postprocessing (`max(prediction, 0)`); do not round or apply a new cap.
  Verify target time is anchor +30 s and each 13-point history stays within a
  lane/run, spans t-120..t at 10 s, and has no future features.

## Populations and comparators

The **primary population is every valid supervised observation in the four
official test runs**, including quality-affected and capacity-saturated rows.
Report its count and all exclusions or construction failures. The clean subset
is a secondary, directly comparable population because model fitting used only
clean training rows. Report collision-affected, teleport-affected, any other
quality category, post-demand, and capacity-saturated (target >=38) separately.
Do not discard saturated observations. A category with zero rows is "not
evaluable," never zero error. Retrospective quality and target-derived masks
are evaluation metadata only.

Run M0 persistence (`queue_lag_0`) and diagnostic cycle lag (`queue_lag_4`)
on exactly the same rows. Cycle lag is linked to the fixed 70 s program and
does not establish adaptive-control performance. Retain the previously
trained RF primary and HGB no-signal predictions only as explicitly secondary
robustness comparisons; they cannot displace the selected model. Do not fit
any estimator or preprocessing on the test split.

## Metrics and reporting

For the primary and each available secondary population, report n, MAE,
RMSE, mean signed bias (prediction minus target), absolute-error quantiles,
and MAE skill/difference versus persistence and cycle lag. Report by scenario,
intersection, lane, run, true queue severity, signal state and elapsed-state
duration, post-demand, and growth/decline where evaluable. Use fixed
training-derived peak thresholds target >=12 (primary) and >=5 (sensitivity):
count, MAE, RMSE, bias, and recall where recall means predicted queue crosses
the same threshold among actual peaks. Report capacity >=38 separately. Do
not adjust thresholds in response to test results.

Use paired absolute-error differences on identical rows. Aggregate by whole
run and report all four per-run differences. A fixed-seed, 2,000-replicate
whole-run bootstrap can provide descriptive percentile intervals; overlapping
windows and lanes are dependent, and only four independent runs exist (one per
scenario). Do not claim strong statistical significance from row counts.
Include failed or unsupported signal states and input construction coverage.

## Latency and integrity

Use the accepted warm, in-process four-lane benchmark: 300 repetitions,
feature construction timed separately from inference, model loading excluded;
report median, p95, maximum, batch schema, host/software versions, and
artifact bytes. Compare observed construction plus inference to the
provisional 1 s per intersection target only on measured hardware.

Before scoring, verify the UT-02 source and split hashes against
`data/processed/dataset_summary.json`, verify the model/feature hashes above,
and record versions and seed. Save row-aligned predictions, all metrics,
population counts, run-level uncertainty, latency, and a hash manifest in a
new final-test results directory. State the frozen model choice and the
test-data limitations without revising this protocol. Checkpoint 6 produced
no official test predictions or scores. Its legacy UT-02 integrity recheck
did parse test labels without using them for model selection; the deviation
is documented in the Checkpoint 6 report. All remaining pre-test checks
must be hash-only for test data.
