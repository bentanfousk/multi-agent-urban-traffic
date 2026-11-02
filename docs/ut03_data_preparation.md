# UT-03 Checkpoint 4: Leakage-Safe Data Preparation

CRISP-DM Data Preparation for the 30 s lane queue forecast.
- No Random Forest or Gradient Boosting model was trained.
- The test split was checked only structurally (shape, hash, population counts). No prediction was scored on it.
- UT-01 and UT-02 artifacts and the Checkpoint 3 outputs are unchanged.

**Reproduce:**
- `python scripts/ut03_data_preparation.py` writes `results/ut03/data_preparation/`.
- Tests: `python -m pytest`.
- Notebook: §3 of `notebooks/UT03_CRISP_DM.ipynb`.

## 1. Final feature list

| Set | Columns (exact order) |
|---|---|
| **primary** (42) | `queue_lag_0` … `queue_lag_12`, `vehicle_count_lag_0` … `vehicle_count_lag_12`, `mean_speed_lag_0` … `mean_speed_lag_12`, `arrivals_10s`, `lane_signal_green`, `lane_signal_elapsed_s` |
| **no_signal** ablation (40) | the same without `lane_signal_green` and `lane_signal_elapsed_s` |

- Lag *k* is the value at *t* − 10·*k* s; `lag_0` is the anchor time *t*.
- **Excluded from X:** `run_id`, `seed`, `scenario_id`, `split`, `intersection_id`, `lane_id`, `approach`,
  `approach_group`, `anchor_time_s`, `target_time_s`, `target_queue_t_plus_30`, `collision_affected`,
  `quality_status`, `quality_reason`, `tls_phase_index`, `phase_elapsed_s`.
- Meta columns are kept outside X for grouping, auditing and evaluation.

## 2. Architecture (`src/queue_prediction/`)

| Module | Role |
|---|---|
| `data.py` | Typed read-only loader of the UT-02 dataset and the official split (from Checkpoint 3) |
| `signal.py` | Lane signal state from the TLS state string; offline reconstruction; live `LaneSignalTracker` |
| `features.py` | `FeatureBuilder` (stateless scikit-learn transformer), `make_xy` → (X, y, meta), empty-lane speed fill, live `LaneFeatureBuffer` + `intersection_batch` (UT-04 path) |
| `populations.py` | Masks: all, clean, flagged, collision, teleport, post-demand, demand period, peak ≥ 12, peak ≥ 5, saturated ≥ 38 |
| `metrics.py` | MAE, RMSE, Peak-MAE, peak bias, peak recall, skill, breakdowns, run-cluster bootstrap |
| `reference.py` | M0 Persistence (`queue_lag_0`), diagnostic cycle-lag (`queue_lag_4`) |
| `latency.py` | Four-lane batch benchmark: input construction and inference timed separately |

**Preprocessing has no learned parameters.**
- `FeatureBuilder.fit` only validates the column allowlist.
- The speed fill is a fixed rule.
- Signal features come from the static program file and the lane mapping.
- Inside a cross-validation pipeline, refitting per fold is therefore trivially leakage-free.
- Any future learned step (none is needed for trees) must be fitted on training folds only.

## 3. Signal features: verification evidence

**Lane state.** Read from the TLS state string at the lane's own link indices
(`config/intersection_lanes.json`):
- green if any link is `G` or `g`;
- otherwise yellow if any link is `y`;
- otherwise red.

All four intersections run the identical `baseline_fixed` program. Durations are 30, 3, 2, 30, 3, 2 s
(verified from `config/traffic_lights.add.xml`).

**Elapsed time in the lane state.**
- **Offline:** `phase_elapsed_s` plus the programmed durations of the immediately preceding phases that show the
  same lane state. It does *not* assume `phase_elapsed_s` equals the lane-state time.
  Example: an NS lane at phase 3 + 5 s has been red for 2 + 5 = 7 s.
  This is exact because the UT-02 validator confirmed that phase and elapsed time follow the schedule at all
  134,400 observations. The longest lane state is 37 s, so every anchor (≥ 130 s) has a fully observed state.
- **Live (UT-04):** `LaneSignalTracker.update(T, getRedYellowGreenState(tls))` after every 1 s step. A change
  seen at time T started at T − 1, so elapsed = T − start. Same convention as `getSpentDuration`.

**Evidence:**
- **Unit tests:** state rules, reconstruction cases (7 parametrised), and the tracker's state-change timing.
- **SUMO equivalence test** (`test_ut03_signal.py::test_live_buffers_reproduce_offline_features_exactly`):
  - `medium_seed42` replayed in SUMO for 400 s through the live code path;
  - **all 448 live feature vectors (16 lanes × anchors 130 … 400 s) are exactly equal** to the offline vectors
    built from the UT-02 dataset, including both signal features;
  - the tracker equals the reconstruction at every uncensored sample (> 480 checks).
- **Spot check:** 500 random samples from all splits; every lag, anchor feature, signal feature and label equals
  the UT-02 raw record at the exact timestamp (0 mismatches).

**Coverage limit.** At 10 s sampling, the training data contain only 14 (green, elapsed) combinations:
- green at 5, 10, 15, 20, 25, 30 s;
- red at 2, 7, 12, 17, 22, 27, 32, 37 s;
- **no yellow**.

## 4. Missing values

- Verified rule: `mean_speed_lag_k` is null exactly when `vehicle_count_lag_k == 0`.
- Such values are filled with **13.89 m/s**, the speed limit of all 16 incoming lanes in `network/urban.net.xml`
  (verified with sumolib).
- A missing speed on an occupied lane, a speed on an empty lane, or any other missing value raises
  `UnexpectedMissingValue`; nothing is filled silently.
- The live buffer applies the same rule and rounds speeds to 4 decimals, as UT-02 stores them.

## 5. Split preservation and leakage checks (script: 16 PASS, 0 FAIL)

- The official assignment is read from `data/processed/splits.json` (never written): 12/4/4 runs, and no run in
  two splits.
- Windows come only from UT-02 rows, which UT-02 validated as single run/lane windows. The live buffer refuses
  windows with gaps.
- Every feature is a lag with *k* ≥ 0 or an anchor-time observation. No target-derived or quality column enters X
  (allowlist enforced in code and tests).
- The peak thresholds 12 and 5 are recomputed from **clean training** targets and match the specification.
  No test statistic is used anywhere.
- Determinism: the feature-matrix hashes are identical for shuffled input, for both feature sets in all splits.

## 6. Evaluation populations (counts; test counts are documentation only)

| Split | all | clean | flagged | post-demand | peak ≥ 12 | peak ≥ 5 | saturated ≥ 38 |
|---|---|---|---|---|---|---|---|
| train | 77,760 | 77,408 | 352 | 11,136 | 4,106 | 8,183 | 188 |
| validation | 25,920 | 25,920 | 0 | 3,712 | 1,107 | 2,544 | 0 |
| test | 25,920 | 24,688 | 1,232 | 3,712 | 2,980 | 4,289 | 419 |

Saturated samples are not excluded automatically. All masks are used for filtering and reporting only.

## 7. Reference predictors: official validation split only

Validation has no quality flags, so clean = all (25,920 samples).

| Predictor | MAE | RMSE | Peak-MAE ≥ 12 | Bias ≥ 12 | Recall ≥ 12 | Peak-MAE ≥ 5 | Bias ≥ 5 |
|---|---|---|---|---|---|---|---|
| M0 Persistence (`queue_lag_0`) | 1.367 | 3.030 | 7.41 | −4.83 | 0.53 | 6.01 | −2.25 |
| Cycle-lag (`queue_lag_4`), diagnostic | 0.851 | 1.934 | 4.01 | −1.46 | 0.77 | 3.69 | −1.23 |

| Scenario | Persistence MAE / RMSE | Cycle-lag MAE / RMSE |
|---|---|---|
| low | 0.209 / 0.532 | 0.175 / 0.489 |
| medium | 0.702 / 1.228 | 0.512 / 1.054 |
| high | 3.861 / 5.763 | 2.244 / 3.527 |
| asymmetric | 0.698 / 1.306 | 0.474 / 1.084 |

**Post-demand observations** (anchor ≥ 3600 s, 928 per scenario), MAE persistence / cycle-lag:
- low 0.019 / 0.024;
- medium 0.043 / 0.063;
- asymmetric 0.035 / 0.039;
- high 2.93 / 1.80.

After demand ends, cycle-lag is worse than persistence in low, medium and asymmetric: queues drain, and the
queue one cycle earlier overstates them.

**Uncertainty** of MAE(cycle-lag) − MAE(persistence) = −0.516:
- 95 % run-cluster bootstrap [−1.260, −0.081], from **4 runs**;
- lane-series bootstrap [−0.732, −0.331], from 64 series. This one is optimistic because lanes within a run are
  correlated.

The validation and test evidence each consist of only four independent runs, one per scenario.

Skill of cycle-lag against persistence: 0.377.

**Limitations of the cycle-lag reference:**
- It works only because every intersection runs the same fixed 70 s cycle (*t* − 40 = *t* + 30 − 70).
- Under UT-04 adaptive control there is no fixed cycle, so it has no meaning. It is a diagnostic benchmark for this
  network, not a deployment assumption or candidate model.
- Its advantage disappears after demand ends.

## 8. Latency (four-lane batch, model loading excluded)

| Stage | Median | p95 |
|---|---|---|
| Input construction (`intersection_batch` from live buffers) | ≈ 0.10 ms | ≈ 0.27–0.35 ms |
| Inference, reference predictors | ≈ 0.001 ms | ≈ 0.001–0.004 ms |

The timings are environment-dependent and stored in `latency_reference_predictors.json`, which is excluded from
determinism checks.

## 9. Tests

- `python -m pytest`: **78 passed** (current Codex recheck).
  - 38 UT-02 tests.
  - 8 from Checkpoint 3.
  - 32 Checkpoint 4 tests: `test_ut03_signal.py` (11, including the SUMO equivalence test), `test_ut03_preparation.py` (14),
    `test_ut03_metrics.py` (7).
- They cover:
  - split integrity;
  - the column allowlist and excluded columns;
  - lag semantics and target alignment;
  - leakage (no future values);
  - the missing-speed rule and its errors;
  - signal reconstruction and live equivalence;
  - populations;
  - both reference predictors (DataFrame and plain-array input);
  - metrics, against hand-computed values;
  - determinism and the absence of learned state;
  - cold start, gap handling, four-lane batches, and live no-signal operation without signal observations;
  - the latency harness.

## 10. Reproducibility evidence

- Rerunning the script reproduced all 10 deterministic outputs byte for byte.
- Feature-matrix SHA-256 values are listed in `feature_manifest.json`.
- The notebook executed with 23 code cells and 0 errors.
- UT-02 `validate_dataset.py --skip-reproduce`: 61 PASS, 0 FAIL.
- No file in `data/` or the Checkpoint 3 outputs changed, and no UT-01/UT-02 code or configuration was modified.

## 11. Unresolved risks

1. **Signal-feature extrapolation in UT-04.** Training covers only 14 fixed-time (state, elapsed) combinations and
   no yellow state. Adaptive control will produce unseen values, so models using the signal features may degrade.
   The no_signal ablation is the fallback.
2. **Fixed-cycle structure.** Learned models can exploit lag 4 and lag 11 (one and two cycles back) in the same way
   cycle-lag does. That structure transfers to UT-04 only if the cycle stays near 70 s.
3. **Thin evaluation.** Four validation runs and four test runs, one per scenario. Scenario-level results rest on a
   single run each.
4. **The `high` test run** (`high_seed46`) is more congested than the training runs and includes 419 saturated and
   1,232 flagged samples. Test results for high will be dominated by it.
5. **Master Plan v1.0** is still not in the repository.

## 12. Recommendation for Checkpoint 5

Train Random Forest and Gradient Boosting on clean training samples with the **primary** feature set, plus the
**no_signal** ablation.
- Tune hyperparameters with run-grouped cross-validation inside the 12 training runs and/or on the 4 validation runs
  only.
- Compare on validation against **both** references: Persistence as the locked baseline, cycle-lag as the diagnostic
  bar.
- Report per scenario, post-demand, peak metrics and latency.
- Keep the test split untouched until the model choice is frozen.

**Needs approval:**
- the hyperparameter search space and budget;
- whether scikit-learn `GradientBoostingRegressor` or `HistGradientBoostingRegressor` represents "Gradient Boosting".
