# UT-03 Checkpoint 5: CRISP-DM Modeling

**Status:** completed. The official test split was not scored. No UT-04 agent or
controller was implemented. No final deployment artifact was designated.

## 1. Experimental setup and files

The protocol and provisional selection criteria were written in
`docs/ut03_modeling_protocol.md` before training and validation review. The
accepted Checkpoint 4 feature builder and `data/processed/splits.json` were
reused unchanged. `src/queue_prediction/modeling.py` holds the fixed search,
run-fold construction, estimators, schema-checked inference, and artifact I/O.
`scripts/ut03_modeling.py` runs the experiment and writes only to
`results/ut03/modeling/`. The notebook's new Modeling section reads these
outputs; reusable training logic is not copied into it.

- Clean training observations: **77,408** from 12 official runs.
- Validation: **25,920** observations from four separate official runs, all
  clean. Each scenario has 6,480 validation observations.
- Features: approved **primary 42** and **no_signal 40** columns, in exact
  order from the Checkpoint 4 feature manifest. No identifiers, absolute time,
  target, future information, or quality metadata are in X.
- Preprocessing is deterministic and has no learned state. Only the estimator
  is fitted per CV training fold. The official test rows are not transformed
  into Checkpoint 5 model matrices, predicted, or scored.
- Seed **42**, Random Forest `n_jobs=2`, HGB `early_stopping=False`.

The full software versions, input hashes, model hashes, and refit runtimes are
in `results/ut03/modeling/run_manifest.json`. Four schema-checked `.joblib`
artifacts are in `results/ut03/modeling/models/`; none is marked final.

## 2. Run-grouped CV and search

| Fold | Held-out training runs | Fitting runs |
|---|---|---|
| 0 | low, medium, high, asymmetric seed **42** | all four scenarios, seeds 43 and 44 |
| 1 | low, medium, high, asymmetric seed **43** | all four scenarios, seeds 42 and 44 |
| 2 | low, medium, high, asymmetric seed **44** | all four scenarios, seeds 42 and 43 |

Every run is wholly in either the fit or held-out partition of a fold. Exact
run IDs are in `cv_folds.json`. The fixed search has three paired combinations
per algorithm/configuration, 36 CV fits total; parameter values are in the
protocol and complete results in `cv_search.json`. Selection uses mean CV MAE,
then mean CV RMSE and candidate order as tie breakers.

| Algorithm / features | CV winner | Selected parameters | Fold MAE (42 / 43 / 44) | Mean CV MAE | Mean CV RMSE | Final refit |
|---|---|---|---|---:|---:|---:|
| RF primary | `rf_2` | 96 trees, depth 18, leaf 1, max features 1.0 | .5554 / .7456 / .5118 | .60425 | 1.51957 | 74.66 s |
| RF no signal | `rf_3` | 80 trees, depth 16, leaf 4, max features 0.7 | .6124 / .8094 / .5655 | .66243 | 1.58746 | 34.51 s |
| HGB primary | `hgb_2` | 160 iterations, learning rate .06, 31 leaves, leaf 30, L2 .1 | .5527 / .7473 / .5132 | .60441 | 1.47900 | 2.22 s |
| HGB no signal | `hgb_2` | same HGB settings | .6354 / .8377 / .5911 | .68805 | 1.59238 | 3.24 s |

The seed-43 fold is harder for every selected candidate. This is three folds
over only 12 runs, so fold variation is informative but not a precise
population uncertainty estimate. The search is deliberately limited; no
validation result was used to add candidates.

## 3. Official validation comparison

All six predictors use the same 25,920 observations. Peak-12 has **1,107**
observations; threshold-5 has **2,544**. Bias is mean prediction minus target
on the peak subset; negative values indicate underprediction.

| Predictor | MAE | RMSE | Peak-12 MAE | Peak-12 bias | Peak-12 recall | Peak-5 MAE | Peak-5 bias | Peak-5 recall |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Persistence | 1.3671 | 3.0295 | 7.4101 | -4.8284 | .5285 | 6.0126 | -2.2539 | .7024 |
| Cycle lag (diagnostic) | .8512 | 1.9343 | 4.0090 | -1.4616 | .7706 | 3.6906 | -1.2307 | .7634 |
| RF primary | **.5331** | 1.2973 | 2.7447 | -1.2887 | .8022 | 2.3681 | -.8121 | **.8318** |
| RF no signal | .5857 | 1.3578 | 2.9049 | -1.4754 | .7886 | 2.5177 | -.9761 | .8121 |
| HGB primary | .5410 | **1.2628** | **2.6829** | **-1.1182** | **.8058** | **2.3405** | **-.7979** | .8133 |
| HGB no signal | .6164 | 1.3695 | 2.9290 | -1.4094 | .7895 | 2.5621 | -1.0222 | .7995 |

| Scenario (6,480 each) | Persistence MAE / RMSE | Cycle lag | RF primary | RF no signal | HGB primary | HGB no signal |
|---|---|---|---|---|---|---|
| Low | .2085 / .5316 | .1748 / .4889 | **.0816 / .2105** | .1188 / .2652 | .1058 / .2186 | .1487 / .2907 |
| Medium | .7015 / 1.2276 | .5122 / 1.0540 | **.2669 / .5115** | .3154 / .5891 | .2926 / .5246 | .3586 / .6332 |
| High | 3.8608 / 5.7634 | 2.2437 / 3.5270 | 1.5178 / 2.4726 | 1.6010 / 2.5623 | **1.4818 / 2.3979** | 1.6156 / 2.5666 |
| Asymmetric | .6975 / 1.3055 | .4741 / 1.0843 | **.2663 / .5589** | .3078 / .6254 | .2837 / .5531 | .3429 / .6548 |

Against persistence, RF primary reduces MAE by **.8340 vehicles (61.0%)**;
HGB primary reduces it by **.8261 (60.4%)**. Against cycle lag, the reductions
are **.3181 (37.4%)** and **.3102 (36.4%)**. Run-cluster bootstrap intervals
for MAE difference versus persistence are [-1.8651, -.2039] for RF primary
and [-1.8865, -.1805] for HGB primary, but only four independent validation
runs underpin them. Complete relative comparisons are in
`validation_comparison.json`.

Intersection and lane MAE/RMSE for **all six predictors** are in
`validation_by_intersection.csv` and `validation_by_lane.csv` (6,480 and 1,620
observations per grouping, respectively). HGB primary intersection MAEs are
J1 .4531, J2 .5443, J3 .4711, J4 .6954. Its highest lane MAEs are
`E1_to_J2_0` .8234 and `J3_to_J4_0` .8191.

**Post-demand:** 928 observations per scenario. HGB primary MAE is .0411 low,
.0514 medium, .9449 high, .0491 asymmetric. RF primary is .0167, .0305,
.9961, .0278 respectively. Thus HGB primary is worse than persistence after
demand in low, medium, and asymmetric, although absolute errors there are
small. Complete post-demand rows are in `validation_post_demand.csv`.

**Capacity saturation:** there are **zero** validation targets >=38, so
capacity-saturated performance is undefined, not zero. `validation_saturated.csv`
records n=0 for every predictor. No saturated observation was automatically
excluded from training or validation.

Cycle lag is a fixed-time diagnostic. Its success must not be treated as
evidence that it transfers to adaptive traffic signals.

## 4. Four-lane inference latency

Steady-state batch construction and inference are timed separately, with
model loading excluded. Times are milliseconds on this host and vary by load.

| Candidate | Batch | Construction median / p95 | Inference median / p95 |
|---|---|---:|---:|
| RF primary | 4 x 42 | .1279 / .2171 | 25.5020 / 37.0260 |
| RF no signal | 4 x 40 | .1202 / .2380 | 25.8680 / 29.0738 |
| HGB primary | 4 x 42 | .1075 / .1530 | 6.5572 / 10.5505 |
| HGB no signal | 4 x 40 | .1075 / .1183 | 7.6758 / 13.7555 |

The benchmark is a warm, in-process estimate, not an end-to-end UT-04
deployment timing guarantee. Full measurements are in `latency.json`.

## 5. Preliminary importance and provisional selection

RF's native impurity importance gives `queue_lag_4` **.732** in the primary
model, far above `vehicle_count_lag_0` **.086**. HGB's permutation MAE increase
on 800 scenario-balanced validation rows (two repeats) ranks
`vehicle_count_lag_0` **1.592**, `queue_lag_4` **.413**,
`lane_signal_elapsed_s` **.329**, and `lane_signal_green` **.228**. These
different importance methods are not directly comparable. Correlated lags
can share importance. The importance of lag 4 and signal features is a
warning about fixed-cycle dependence, not a causal finding.

**Provisional recommendation: HGB primary.** RF primary has the lowest
overall MAE (.5331 versus .5410), but the difference is 1.5%, within the
predeclared 2% band. HGB primary has lower high-demand MAE (1.4818 versus
1.5178), lower peak-12 MAE (2.6829 versus 2.7447), less negative peak bias,
lower RMSE, and about one quarter of RF primary's median four-lane inference
time. Their mean CV MAEs are effectively equal (.60441 versus .60425).
No-signal models trail by more than the 2% band; retain the no-signal HGB as
an adaptive-control robustness comparison. This is not a final deployment
selection. Checkpoint 6 must probe errors, signal extrapolation, and possible
fallback behavior.

## 6. Reproducibility, tests, and limitations

- The accepted UT-02 split, supervised CSV, and combined raw CSV hashes match
  `data/processed/dataset_summary.json` after modeling.
- All four saved artifacts were reloaded and reproduced the first four stored
  validation predictions with the approved 42/40 feature schemas.
- The notebook's five new code cells executed with zero errors; its accepted
  earlier source retained SHA-256
  `dbebd7aa9ac563365248f4de48e92fe669e9c446523f732a89ebf85c6bd9d41f`.
- `tests/test_ut03_modeling.py` covers CV isolation and scenario balance,
  schema rejection, clean training, deterministic fits, save/load, nonnegative
  four-lane predictions, and exclusion of test rows from prepared matrices.
- `python -m pytest -q`: **83 passed**, one environment warning about physical
  core detection. Pytest ran outside the sandbox because its Windows temporary
  directory fixture and Random Forest worker pipes were denied inside it.
- `python scripts/validate_dataset.py --skip-reproduce --report
  results/ut03/modeling/ut02_validation_recheck.json`: **61 PASS, 0 FAIL**;
  two items remain unverified by this command (repeat simulation deliberately
  skipped and split statistical reliability limited by run count).

Unresolved risks: only one validation run per scenario; no validation
saturation examples; training uses a fixed 70 s signal cycle; the primary
signal representation has no yellow observations and limited state-duration
support; the search budget is small; permutation importance uses a small
sample. Full error analysis and interpretation belong to Checkpoint 6.

**Checkpoint 6 recommendation:** inspect high-demand and post-demand residuals
by run, lane, queue level, and signal state; examine peak underprediction and
signal dependence with targeted ablations; assess robust fallbacks before
freezing a model. Keep the official test split unscored until the evaluation
plan and provisional selection are frozen.
