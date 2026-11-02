# UT-03 Checkpoint 7: frozen official test assessment and model packaging

**Status:** one completed official test evaluation under frozen protocol v1.0.
The selected HGB primary model was not retrained, retuned, recalibrated,
replaced, or changed after viewing test outcomes. This is not final UT-03
acceptance or a claim of UT-04 deployment readiness.

## 1. Freeze verification and execution record

Before test scoring, `scripts/ut03_final_test.py` checked the frozen
`docs/ut03_test_protocol_v1.0.md` against `freeze_manifest.json` (SHA-256
`88ac2c2062eb6cf28e8c247b56e6fff401c16aef3cec0f3294eee363eae8ebaa`),
the selected HGB joblib (`b12a3b1f17999d150455ea5d74bebb5cd1ebf7c9c6f955a5d70f2434c318c83f`),
the approved feature manifest (`3b0acf2899ba5473f3dcaafb88d933150a4024bbf7afe99e43feb0b2c08cad22`),
the official split manifest (`2830ab446a14f67b9dbda9d79fab23dd9ee27ce997e970245290fd0978af8955`),
and all UT-02 source hashes against the accepted summary. The artifact
deserialized as HGB primary, with exactly 42 ordered features, candidate
`hgb_2`, and 77,408 clean training rows. The 30 s target, 13 samples at
10 s intervals, empty-lane 13.89 m/s rule, verified lane-level signal
mapping, nonnegative postprocessing, peaks 12/5, and saturation 38 were
unchanged. No full-dataset validator was rerun.

The four official test runs are `low_seed46`, `medium_seed46`, `high_seed46`,
and `asymmetric_seed46`, each containing 6,480 supervised rows. The earlier
primary-population conflict was resolved **before scoring**: the unchanged
protocol defines all valid test rows as primary and clean rows as secondary.
Checkpoint 6's test-label-access deviation was reviewed before scoring.

The first Checkpoint 7 attempt failed after reading the test data but **before
writing predictions or calculating any scores**: the sandbox denied a Windows
worker pipe for the secondary RF comparator. Its marker is preserved at
`results/ut03/final_test_failed_attempt1/execution_state.json`. The same
script was retried outside the sandbox and completed once. The completed
`execution_state.json` records 25,920 scored rows. No other test evaluation
was run. Two display-only figures were later corrected from saved tables;
their hashes were updated in the run manifest without re-predicting or
re-scoring.

## 2. Primary and secondary results

All scores use the same rows within a population. Bias is prediction minus
observed SUMO queue; negative bias means underprediction. Queue counts are
vehicles. Cycle lag is a fixed-time diagnostic, not an adaptive guarantee.

| Population | Predictor | n | MAE | RMSE | Bias |
|---|---|---:|---:|---:|---:|
| **All valid (primary)** | Persistence | 25,920 | 1.6632 | 3.6478 | -.0301 |
| | Cycle lag | 25,920 | 1.3054 | 3.2200 | -.0756 |
| | **HGB primary** | 25,920 | **.8902** | **2.1692** | -.1633 |
| | RF primary, secondary comparison | 25,920 | .9059 | 2.2741 | -.1659 |
| | HGB no signal, secondary comparison | 25,920 | .9852 | 2.3053 | -.1731 |
| **Clean (secondary)** | Persistence | 24,688 | 1.5062 | 3.3552 | -.0399 |
| | Cycle lag | 24,688 | 1.1263 | 2.8249 | -.0938 |
| | **HGB primary** | 24,688 | **.7331** | **1.8547** | -.1001 |

On the primary population, HGB reduces MAE by **.7730 vehicles (46.5%)**
against persistence and **.4152 (31.8%)** against cycle lag. On clean rows,
the reductions are **.7731 (51.3%)** and **.3932 (34.9%)**. The secondary
candidate scores are diagnostic; the frozen model selection did not change.
The primary all-row and equal-scenario-weighted metrics coincide because
each scenario has 6,480 rows. Clean-row pooled HGB MAE is .7331, while its
equal-scenario-weighted MAE is **.8165** because the high-demand clean subset
has fewer rows.

## 3. Scenario and location results

| Scenario | n all | HGB MAE | HGB RMSE | Persistence MAE | Cycle-lag MAE |
|---|---:|---:|---:|---:|---:|
| Low | 6,480 | .1112 | .2267 | .2213 | .1809 |
| Medium | 6,480 | .3140 | .5374 | .7605 | .5261 |
| High | 6,480 | **2.7825** | 4.2420 | 4.8525 | 3.9273 |
| Asymmetric | 6,480 | .3529 | .6982 | .8184 | .5873 |

The high-demand run supplies most of the pooled error. Its HGB bias is
**-.7018**, indicating underprediction. Its clean subset has 5,248 rows
and HGB MAE **2.4878**. Each scenario is only one independent test run.

All four intersections have 6,480 primary rows. HGB MAE is **.8309 J1,
.8928 J2, .9090 J3, .9279 J4**. Each of the 16 incoming lanes has 1,620
rows; the hardest are `E1_to_J2_0` **1.3014**, `E2_to_J4_0` **1.2250**,
and `J2_to_J1_0` **1.2151**. Full per-lane counts, errors and bias are in
`all_by_lane.csv` and `clean_by_lane.csv`.

## 4. Peaks, saturation, growth and quality sensitivity

| Population | n | HGB MAE | RMSE | Bias | Recall | Persistence MAE | Cycle-lag MAE |
|---|---:|---:|---:|---:|---:|---:|---:|
| Target >=12, all | 2,980 | 4.1385 | 5.5735 | **-2.0412** | .8933 | 6.0114 | 5.7138 |
| Target >=5, all | 4,289 | 3.6555 | 5.0446 | **-1.4534** | .8967 | 5.8944 | 5.2143 |
| Target >=12, clean | 2,047 | 3.9680 | 5.4674 | **-1.9095** | .8671 | 6.5784 | 5.9233 |
| Target >=5, clean | 3,230 | 3.3882 | 4.7822 | **-1.3416** | .8718 | 6.1381 | 5.1718 |
| Target >=38, all | **419** | **5.0188** | 6.5726 | **-4.9557** | 1.0000 at threshold 12 | **2.1814** | 6.1289 |

The saturated targets are 172 queues of 38 and 247 of 39, all in the
high-demand run; **217 are clean and 202 teleport-affected**. HGB
underpredicts 96.7% of these rows and performs materially worse than
persistence on this predefined diagnostic subset. This is a material
UT-04 risk and does not trigger model replacement under the freeze. These
queue values are SUMO lane measurements; the data do not by themselves
establish physical network gridlock.

HGB MAE/bias on retrospective queue growth (n=6,540) is **1.6588/-1.1642**;
on decline (n=5,732) **1.3611/+.7297**; on stable queues (n=13,648)
**.3241/-.0587**. Post-demand rows (n=3,712) have HGB MAE **1.0612** and
bias **-.3103**. These labels use the future target only for retrospective
evaluation, never as features.

The primary population includes **1,232 teleport-affected** rows, all in
high demand; no test row is collision-affected. HGB MAE on the affected
rows is **4.0380** (bias **-1.4287**), versus persistence **4.8093** and
cycle lag **4.8953**. The clean subset has 24,688 rows. Teleports can
alter both observed queue dynamics and the eventual label; affected rows
remain reported as recorded SUMO outcomes rather than silently removed.
There are no yellow lane-state anchors; supported-state coverage and full
signal/time breakdowns are saved in the result tables.

## 5. Run-aware uncertainty and latency

HGB minus persistence MAE by whole run is **-.1101 low, -.4465 medium,
-2.0700 high, -.4654 asymmetric**. Versus cycle lag it is **-.0697,
-.2120, -1.1448, -.2344**. The 2,000-replicate, seed-42 whole-run
bootstrap gives descriptive 95% percentile intervals **[-1.6641, -.1989]**
for the pooled primary MAE difference versus persistence and
**[-.9116, -.1108]** versus cycle lag. Only four runs are independent,
one per scenario; overlapping windows and lanes are dependent. The flagged
subset is confined to one run, so its bootstrap interval is degenerate and
does not measure independent-run uncertainty. No statistical significance
claim is made.

The warm, in-process four-lane benchmark used 300 repetitions, excluded
model loading, and measured stages separately on the recorded Windows host
(Python 3.12.12, sklearn 1.4.2, NumPy 1.26.4, pandas 2.2.2, joblib 1.4.2).
For a 4×42 batch, feature construction median/p95/worst is
**.1523/.2627/1.7320 ms**; HGB inference is
**15.9661/23.7522/197.1542 ms**. The selected joblib is **246,187 bytes**.
The measured maximum combined stages remain under the provisional 1 s
intersection budget on this host. No inference is made about other hardware.

## 6. Packaging, reproducibility and limits

`results/ut03/package/model.joblib` is byte-identical to the frozen selected
artifact; `feature_manifest.json` is byte-identical to the approved manifest.
`metadata.json` records hashes, version requirements, serialization, input
and output semantics, results references and known limitations. The
`FrozenForecaster` interface checks hashes/schema on load, uses the accepted
feature builder, returns four nonnegative finite queue forecasts for
t+30 s, and handles incomplete histories and invalid inputs as documented
in `docs/ut03_ut04_forecasting_interface.md`. The package reproduced frozen
model predictions on validation inputs. It does not implement control.

`results/ut03/final_test/predictions.csv` preserves row identifiers,
observed targets, quality metadata, and the selected and reference
predictions. Its hash and every result-table/figure hash are in
`run_manifest.json`; raw-test history and target alignment were verified
against the four official raw runs during the single completed assessment.
`peak_subset_metrics.csv` completes the protocol's peak RMSE for the clean
secondary subset from the saved predictions, with no further model inference.
Accepted UT-01/UT-02 source and split hashes remained unchanged. The
notebook's new cells read saved results; reusable logic remains in Python
modules.

Remaining limitations: one independent test run per scenario; high-demand
teleports; fixed-time signal training and untested adaptive-control timing;
no yellow anchor states; severe underprediction at queues >=38; limited
independent-run uncertainty; and latency measured on one host. The no-signal
model is not a validated adaptive fallback. These are UT-04 integration and
final-acceptance review items, not permission to retune on the test split.

## 7. Files and verification commands

Created `src/queue_prediction/deployment.py` and `test_figures.py`;
`scripts/ut03_final_test.py`, `ut03_refresh_test_figures.py`,
`ut03_complete_peak_rmse.py`, `write_ut03_final_notebook.py`,
`update_ut03_final_notebook_peak_rmse.py`, and
`execute_ut03_final_notebook.py`; `tests/test_ut03_final_test.py`;
`docs/ut03_ut04_forecasting_interface.md` and this report; the
`results/ut03/package/` directory; and the completed
`results/ut03/final_test/` result set. Modified only the accepted CRISP-DM
notebook by appending and executing the Checkpoint 7 section. The failed
attempt marker is preserved under `final_test_failed_attempt1/`. Accepted
UT-01/UT-02 data, the frozen protocol, freeze manifest, and selected original
model artifact were not modified.

- `python -m pytest -q tests/test_ut03_final_test.py` before scoring:
  **5 passed** on validation inputs.
- `python scripts/ut03_final_test.py` inside sandbox: **infrastructure
  failure**, Windows worker-pipe access denied before any score was written.
- Same command outside sandbox: **one completed score**, 25,920 rows.
- `python scripts/ut03_refresh_test_figures.py`: corrected two display-only
  plots from saved tables; no model inference or score recomputation.
- `python scripts/ut03_complete_peak_rmse.py`: derived the frozen peak RMSE
  table once from saved predictions; no model inference.
- `python scripts/execute_ut03_final_notebook.py`: **5 new code cells,
  0 errors**; earlier accepted cell sources retained SHA-256
  `7b5a8cc5b77c69b60822dfa3f59f9c67dc33f9dbe5c31f27c24d8bcccf62ba55`.
- `python -m pytest -q`: **96 passed**, one environment warning about
  physical-core detection. Final focused integrity tests: **6 passed**.
- Post-run SHA-256: package model equals original frozen model; package
  feature manifest equals approved manifest; protocol, split, supervised
  data, and combined raw data match their accepted hashes. All **17** UT-01
  files in the accepted reproducibility manifest also match. The result test
  verifies every hash recorded in `run_manifest.json` without rescoring.

**Recommendation for final UT-03 acceptance review:** accept the frozen
one-time evaluation as the test evidence, retain HGB primary as the selected
artifact, and require an explicit plan for saturation/unsupported-state
handling and adaptive-policy validation before UT-04 uses forecasts for
control. Do not declare UT-03 fully complete until that review.
