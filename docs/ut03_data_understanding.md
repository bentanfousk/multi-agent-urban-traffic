# UT-03 Checkpoint 3 — CRISP-DM Data Understanding

Descriptive analysis of the accepted UT-02 supervised dataset. No model was fitted, no
hyperparameter was tuned, and no UT-02 artifact was modified.

**Reproduce:** `python scripts/ut03_data_understanding.py`. It writes 10 figures, 23 tables and
`summary.json` to `results/ut03/data_understanding/`; rerunning gives byte-identical outputs.
The executed notebook section is `notebooks/UT03_CRISP_DM.ipynb`, §2. Code:
`src/queue_prediction/data.py` (typed loader) and `src/queue_prediction/eda.py` (analyses and figures).

**Analysis population:** the training split unless stated otherwise. Validation and test are
described only in the quality-flag and split-comparison sections, for documentation. No test-set
finding is used to change any approved or pending decision.

## 1. Dataset verification [verified]

| Check | Result |
|---|---|
| Samples / runs / lanes / intersections | 129,600 / 20 / 16 / J1–J4 |
| Runs per scenario | low 5, medium 5, high 5, asymmetric 5 |
| Samples per run | 6,480 (every run) |
| Anchor range | 130–4170 s; label offset 30 s for every sample; 0 duplicate keys |
| Official split | train 12 runs / 77,760 · validation 4 / 25,920 · test 4 / 25,920 |
| Column types | Explicit, from the UT-02 schema; `collision_affected` kept as a string |
| Peak thresholds re-derived from clean training targets | P95 = 12, P90 = 5, matching the specification |

## 2. Target distribution (training) [verified]

| Scenario | Mean | Zero share | P90 | P95 | Max | Share ≥ 5 | Share ≥ 12 |
|---|---|---|---|---|---|---|---|
| low | 0.11 | 90.5 % | 0 | 1 | 4 | 0.0 % | 0.0 % |
| medium | 0.43 | 75.8 % | 2 | 2 | 11 | 0.8 % | 0.0 % |
| high | 6.32 | 34.5 % | 20 | 24 | 39 | 40.1 % | 21.1 % |
| asymmetric | 0.44 | 76.9 % | 2 | 3 | 14 | 1.2 % | 0.03 % (6 samples) |

- **By lane (Figure 2).** In `high`, mean targets differ more than tenfold between lanes:
  `E1_to_J2_0` 16.1, `J2_to_J4_0` 12.9, `J3_to_J1_0` 11.1, against `W1_to_J1_0` 1.4 and `N1_to_J1_0` 1.7.
  In `asymmetric`, the EW lanes have the highest means, as expected from the demand split.
- **By intersection.** Tables in `tables/target_by_intersection.csv`.
- **Extremes.** The maximum, 39, occurs repeatedly on `high_seed43` `E1_to_J2_0` in *clean* samples.

## 3. Time series (Figure 3) [verified]

- In low, medium and asymmetric, queues form and clear within single cycles (0–7 vehicles).
- In `high_seed42`, the NS approach `J2_to_J4_0` builds up to about 30 vehicles in the second half
  of the hour. The collision-affected window at J4 (from about 3480 s) is visible.

## 4. Predictor–target relationships (clean training samples; descriptive only)

| Predictor | Observation |
|---|---|
| `queue_lag_0` | Monotonic conditional mean (Figure 4); Spearman ρ = 0.40 |
| `queue_lag_4` (*t* − 40 s) | ρ = **0.64**, the highest of all lags; `queue_lag_11` (*t* − 110 s) ρ = 0.61 |
| `vehicle_count_lag_k` | ρ 0.41–0.58; lag 0 = 0.58 |
| `mean_speed_lag_k` (non-empty lanes) | ρ −0.19 (lag 0) to −0.46 (lag 4). Low non-zero speeds go with long future queues |
| `arrivals_10s` | ρ = 0.34; mean target rises from 1.3 (0 arrivals) to 6.4 (4 arrivals) |
| `tls_phase_index`, `phase_elapsed_s` | ρ = 0.08 and −0.04 on their own |
| Lane position in the cycle (Figure 6) | Strong pattern. Example: NS lanes 5 s into EW green average 1.20 vehicles at *t* and 3.12 at *t* + 30; at the end of NS green, 1.04 → 2.38 |

**Interpretation (descriptive).** The 30 s target is driven by where the lane will be in its
signal cycle at *t* + 30. Under the fixed 70 s cycle, the queue one cycle earlier (*t* + 30 − 70 =
*t* − 40) resembles the target more than the current queue does.

## 5. Missing speed [verified]

- `mean_speed_lag_k` is null exactly when `vehicle_count_lag_k == 0`, for all 13 lags and all
  splits (0 violations). The missingness is structural ("no vehicles"), not measurement loss.
- Null share at lag 0 (train): low 67.3 %, medium 35.5 %, asymmetric 37.9 %, high 10.6 %.
- No values were imputed in this checkpoint.

## 6. Congestion peaks (training)

| Threshold | Peak samples | P(peak at *t*+30 \| peak at *t*) | Share of peaks that are onsets (no peak at *t*) |
|---|---|---|---|
| ≥ 12 (primary) | 3,983 (high 3,977; asymmetric 6) | 0.66 | 0.34 |
| ≥ 5 (sensitivity) | 8,006 | 0.74 | 0.26 |

The ≥ 12 threshold is effectively a high-demand-only event. In medium and asymmetric, 79 % of
≥ 5 peaks are onsets, so they are not visible in the current queue.

## 7. Quality flags [verified]

| Run | Split | Status | Samples | Mean target (flagged / clean, same run) |
|---|---|---|---|---|
| `high_seed42` | train | collision_affected | 144 | 10.9 / 5.4 |
| `high_seed43` | train | collision_affected | 52 | 25.9 / 8.9 |
| `high_seed43` | train | teleport_affected | 156 | **1.7** / 8.9 |
| `high_seed46` | test | teleport_affected | 1,232 | 21.4 / 10.8 |

- Which part of the window is flagged: `high_seed42` 60 history only, 12 label only, 72 both.
  `high_seed43` 48 label only, 160 both. `high_seed46` 240 history only, 96 label only, 896 both.
- Teleport-affected samples in `high_seed43` have *low* targets, because SUMO removed the stuck vehicles.
- Figure 8 shows **clean** samples at the 38–39 lane limit outside the flagged windows in
  `high_seed43` and `high_seed46`. The flags cover the windows around events, not all gridlock.

## 8. Post-demand observations (training)

| Scenario | Mean target, demand / post (≥ 3600 s) | Zero share, demand / post |
|---|---|---|
| low | 0.13 / 0.01 | 89.0 % / 99.4 % |
| medium | 0.50 / 0.03 | 72.1 % / 98.2 % |
| high | 6.46 / 5.50 | 29.7 % / 62.9 % |
| asymmetric | 0.51 / 0.05 | 73.3 % / 97.9 % |

- 2,784 post-demand samples per scenario in training, plus 576 training samples whose anchor is
  before 3600 s but whose label is after.
- Low, medium and asymmetric drain almost immediately (Figure 9).
- High-demand queues grow throughout the demand hour (non-stationary) and take several minutes
  to drain.

## 9. Split differences (documentation only)

| Scenario | KS train vs validation | KS train vs test | Mean target train / validation / test |
|---|---|---|---|
| low | 0.003 | 0.005 | 0.11 / 0.11 / 0.12 |
| medium | 0.010 | 0.023 | 0.43 / 0.42 / 0.46 |
| high | 0.050 | **0.248** | 6.32 / 5.24 / **12.81** |
| asymmetric | 0.008 | 0.025 | 0.44 / 0.42 / 0.55 |

`high_seed46` (test) is much more congested than the high training and validation runs. Its
P95 is 38, against 24 in training and 20 in validation. The official split is unchanged.

## 10. Unexpected results

1. **Seasonal lag structure.** Lag 4 (*t* − 40 s) is more correlated with the target than lag 0.
   Plain persistence ignores this.
2. **Lane storage saturation.** Targets reach 38–39 vehicles, the full-lane capacity, in high
   demand. Such queues spill back to the upstream junction.
3. **Gridlock in clean samples.** Saturated periods occur outside the flagged event windows.
   This supports the UT-02 unverified assumption that the unflagged parts of gridlocked runs may
   not be representative.
4. **Test distribution shift in `high`.** KS 0.248, with the test mean double the training mean.
5. **Teleport-affected samples have depressed targets.** Vehicles removed by teleport do not count
   as queue.

## 11. Limitations

- Purely descriptive analysis: correlations and conditional means are not causal and do not
  measure predictive performance.
- Spearman and KS statistics treat autocorrelated samples as independent. They are reported as
  descriptive magnitudes without p-values.
- Signal-state analysis uses the `baseline_fixed` phase-to-approach mapping (descriptive only).
  It is not a deployable feature definition.
- Time series show one seed and two lanes; other lanes and seeds are summarised only in tables.
- Only 5 runs per scenario, with one validation and one test run each.

## 12. Recommendations for Checkpoint 4 (require approval)

These are recommendations only; none of them changes a feature or modelling decision.

1. **Keep the full 13-lag history.** Lags around one and two cycles back carry the most
   information, so lags must not be truncated.
2. **Report a cycle-aware naive reference** (*ŷ* = `queue_lag_4`, the queue one cycle before the
   target time) alongside the locked Persistence baseline, as an additional *descriptive* reference.
   It does not replace Persistence. **Needs approval.** Like option C in Checkpoint 2, it is valid
   only under fixed-time control.
3. **Signal features (decision D1 pending).** Figure 6 shows the cycle position carries the target
   pattern. The lane-level signal state (Checkpoint 2, option B) remains the recommended,
   control-agnostic representation.
4. **Evaluation populations.**
   - Confirm clean-sample evaluation as the primary population.
   - Report `high` separately, given the test shift.
   - Add a "saturated" indicator (y or `queue_lag_0` ≥ 38) to evaluation reports, so full-lane
     gridlock is visible even in clean samples. Reporting only, not a feature.
5. **Speed fill (D5 pending).** The structural null pattern supports a constant fill (13.89 m/s)
   with no separate indicator.
6. **Post-demand samples (D4 pending).** Keep them, and report them separately, because their
   distribution differs strongly.

**Next step: Checkpoint 4, Data Preparation.**
- Implement the approved feature builder as a reusable module (the same code path for UT-04
  inference), including signal features, the speed fill and population filters.
- Implement the metrics and latency harness with unit tests.
- Compute the Persistence baseline on the validation split.
- No ML training until the preparation is verified.
