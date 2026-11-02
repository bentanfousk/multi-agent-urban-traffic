# UT-03 Checkpoint 6: validation evaluation and robustness

**Status:** validation-only model assessment complete. No model was retrained
or retuned, no official test prediction or performance score was produced,
and no UT-04 controller was implemented. The UT-02 integrity recheck did
parse all supervised rows, including test labels; see the disclosed protocol
deviation below. Tables and figures are under `results/ut03/evaluation/`.

## Inputs and integrity

The accepted 42-column feature order, deterministic missing-speed and signal
reconstruction policies, four saved CP5 models, and official split manifest
were reused. The analysis verified all model and manifest SHA-256 values
against the CP5 run manifest, reconstructed every 13-point history from the
four raw validation runs, checked t+30 target alignment, and reproduced a
scenario-balanced sample of saved predictions from loaded artifacts. There
are **25,920 clean validation rows**, 6,480 in each of four runs. The
evaluation code reads only the saved validation predictions and the four
official validation raw files. `analysis_manifest.json` records input and
output hashes and `test_scored: false`.

## Overall and scenario errors

Signed bias is mean prediction minus true future queue. Values are vehicles.
The six predictors share exactly the same validation rows.

| Predictor | MAE | RMSE | Bias | Abs. error p95 | Abs. error max |
|---|---:|---:|---:|---:|---:|
| Persistence | 1.3671 | 3.0295 | +.0042 | 7.0000 | 26.0000 |
| Cycle lag | .8512 | 1.9343 | +.0079 | 4.0000 | 23.0000 |
| RF primary | **.5331** | 1.2973 | +.0344 | 2.6869 | 19.6222 |
| RF no signal | .5857 | 1.3578 | +.0271 | 2.8694 | 19.0411 |
| HGB primary | .5410 | **1.2628** | +.0250 | **2.5565** | **16.6843** |
| HGB no signal | .6164 | 1.3695 | +.0200 | 2.8302 | 19.5551 |

HGB primary MAE by scenario is **.1058 low, .2926 medium, 1.4818 high,
.2837 asymmetric**. RF primary is better in the first, second and fourth
(.0816, .2669, .2663), while HGB is better in high demand (RF 1.5178).
HGB's highest intersection MAE is J4 **.6954**, versus J1 .4531, J2 .5443,
J3 .4711. Its hardest lanes are `E1_to_J2_0` **.8234** and `J3_to_J4_0`
**.8191**. Full per-run, scenario, intersection, lane and absolute-error
quantiles are in the named CSV tables. The worst HGB errors cluster in the
high-demand run around t=3,080–3,440 s.

## Peaks, severity and direction

The approved threshold **12** has **1,107** validation targets, all from the
single high-demand run; threshold **5** has **2,544**. Peak recall is the
fraction of actual peaks predicted at or above the same threshold.

| Predictor | Peak-12 MAE | RMSE | Bias | Recall | Peak-5 MAE | Bias | Recall |
|---|---:|---:|---:|---:|---:|---:|---:|
| Persistence | 7.4101 | 8.8150 | -4.8284 | .5285 | 6.0126 | -2.2539 | .7024 |
| Cycle lag | 4.0090 | 5.2021 | -1.4616 | .7706 | 3.6906 | -1.2307 | .7634 |
| RF primary | 2.7447 | 3.8233 | -1.2887 | .8022 | 2.3681 | -.8121 | **.8318** |
| HGB primary | **2.6829** | **3.7245** | **-1.1182** | **.8058** | **2.3405** | **-.7979** | .8133 |

HGB severity MAE is .2010 for target 0 (n=18,008), .8288 for 1–4
(n=5,368), 2.0768 for 5–11 (n=1,437), 2.5645 for 12–19 (n=727),
2.7805 for 20–29 (n=360), and **5.2299 for 30–37 (n=20)**. HGB and RF
underpredict **all 20** in 30–37; HGB bias there is -5.2299. There are **zero
targets >=38** on validation, so capacity-saturation error is not evaluable.
During queue growth (n=6,170), HGB bias is -.5635; during decline (n=5,599)
it is +.5080. Stable queues (n=14,151) are easier; persistence is exact on
that retrospective category by definition. These categories use future values
only after prediction for diagnostic grouping.

## Post-demand and signal dependence

For post-demand targets <=4, HGB MAE is .0411 low, .0514 medium and .0491
asymmetric (928 rows each); persistence is .0194, .0431 and .0345. HGB's bias
is positive in each (.0391, .0423, .0442), consistent with residual small
positive predictions after queues dissipate. In high demand's low-queue
post-demand subset (n=716), HGB MAE .469 is lower than persistence 1.385.
This diagnosis does not prompt model adjustment at this checkpoint.

No validation observation has a yellow lane state; the two observed states
are green (n=11,104, HGB MAE .5720) and red (n=14,816, MAE .5177).
Elapsed-state bins have HGB MAE .5604, .4995, .5034 and .6594 for 0–10,
11–20, 21–30 and 31–40 s respectively. The final bin is hardest.
On exactly the same validation rows, removing signal features raises HGB MAE
by **.0755 overall**, **.1338 high demand**, **.2461 on threshold-12 peaks**,
and **.2215 on threshold-5 peaks**. The RF increases are .0526 overall,
.0832 high, .1603 peak-12. This is evidence of fixed-time validation
association, not evidence that signals will generalize under adaptive UT-04
timing. `queue_lag_4` and both signal features can encode the current 70 s
cycle; unobserved durations/states remain a deployment risk.

## Interpretability

Grouped permutation importance uses the same 400 scenario-balanced
validation rows (100 per scenario, seed 42) and three repeats for RF and HGB.
It jointly permutes each feature family with one row permutation. The MAE
increase for HGB is **1.3165 vehicle-count history, .5194 queue history,
.3839 current signal, .0204 speed history, .0169 arrivals**. RF's corresponding
increases are **1.3088, .7913, .4416, .1474, .0234**. HGB's leading
individual signals are `vehicle_count_lag_0` **1.3626**, `queue_lag_4`
**.4422**, `lane_signal_elapsed_s` **.3134**, and `lane_signal_green`
**.1933**. These are predictive associations on a bounded sample; correlated
lags redistribute individual importance, family and individual values are
not additive, and no causal signal effect is inferred.

## Run-aware uncertainty and latency

HGB minus persistence MAE differs by **-.4138 asymmetric, -2.3790 high,
-.1027 low, -.4090 medium**. HGB minus cycle lag is -.1903, -.7619, -.0691,
-.2196 respectively. The paired overall differences are **-.8261** versus
persistence and **-.3102** versus cycle lag. Descriptive 2,000-resample
whole-run bootstrap percentile intervals are **[-1.8865, -.1805]** and
**[-.6190, -.1067]**. HGB minus RF is **+.0078** overall, with interval
**[-.0210, +.0249]**. The four runs, one per scenario, are the independent
units; lane-time rows and overlapping windows do not support strong
significance claims. Exact per-run comparisons are in `paired_by_run.csv`.

CP5's warm, in-process four-lane benchmark had 300 repetitions, excluded
model loading, and timed feature construction separately. On this Windows 11
host (Python 3.12.12, sklearn 1.4.2), HGB primary construction median/p95/max
is **.1075/.1530/.4471 ms**; inference is **6.5572/10.5505/49.9902 ms**.
RF primary inference is **25.5021/37.0260/75.1788 ms**. HGB artifact size
is **246,187 bytes** versus RF **17,714,632 bytes**. All recorded combined
maxima are below the provisional 1 s per-intersection target on this host;
this is not a guarantee on untested UT-04 hardware.

## Selection and frozen procedure

The predeclared CP5 rule treats candidates within 2% overall validation MAE
as tied, then weighs high-demand and peak outcomes, bias, CV stability,
latency and signal dependence. RF's .5331 overall MAE is 1.5% below HGB's
.5410. HGB has lower overall RMSE, high-demand and peak-12 MAE, less negative
peak bias, similar mean run-grouped CV MAE (.60441 versus .60425), faster
inference, and a much smaller artifact. Its no-signal ablation degrades more,
which is a real adaptive-control risk; the fixed-time validation data cannot
resolve that risk. **Recommendation: freeze HGB primary as the selected
candidate**, consistent with the declared rule, while documenting this risk
and the high-queue underprediction. This is not deployment readiness.

`docs/ut03_test_protocol_v1.0.md` fixes the artifact hash, exact ordered
schema, preprocessing, postprocessing, primary/secondary populations,
baselines, metrics, thresholds, run-aware uncertainty, latency and integrity
checks before the official test assessment. Subsequent test results cannot
retune or replace the selected model.

## Reproducibility and remaining limits

`scripts/ut03_evaluation.py` regenerates the tables, five figures, and a
SHA-256 output manifest. The CRISP-DM notebook's five new code cells ran
without errors; earlier accepted cell sources retained SHA-256
`aa6a90ee27af5017dc8c6182656c3061cfd9d5d0d88dd439f2ed746f93a5ea37`.
The full suite passed **90 tests** (one environment warning). The existing
UT-02 validator reported **61 PASS, 0 FAIL, 2 UNVERIFIED**. **Protocol
deviation:** that validator reads the full supervised CSV and compares
target values to raw future queues for all splits, including the official
test split. This was an unnecessary target read given the Checkpoint 6 stop
condition. It did not compute model predictions, test errors, or summary
performance, and no test values were used in model selection. Future
pre-test integrity checks should compare file hashes without parsing test
labels. Main limits are one validation run per scenario, peaks only in one
run, no validation saturation examples or yellow state, fixed-time signal
dependence, 30–37 underprediction, and small post-demand positive predictions.

**Next checkpoint recommendation:** execute the frozen protocol once on the
official test split, report all primary and secondary populations, and do not
revise model choice using those results. Do not declare final UT-03 acceptance
until that assessment is reviewed.
