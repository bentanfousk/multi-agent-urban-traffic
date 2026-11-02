# UT-02 | Completion Report for Master Orchestrator

Intelligent Multi-Agent Urban Traffic Management — UT-02: TraCI Data Collection and Prediction-Ready
Dataset Generation (Master Plan v1.0). Environment: Windows 11, Python 3.12.12, SUMO 1.28.0,
TraCI API level 22, pytest 9.0.3.

## 1. Executive Summary

UT-02 built a reusable, read-only TraCI pipeline on top of the unchanged UT-01 environment. It produced:
- **134,400 raw lane observations** from **20 completed SUMO runs** (4 scenarios × seeds 42–46);
- **129,600 prediction-ready supervised samples**: 120 s history at 10 s spacing, target = stopped-vehicle
  count 30 s ahead.

Validation results:
- 38 pytest tests passed (0 failed, 0 skipped).
- The dataset validator reports 63 PASS, 0 FAIL, 1 UNVERIFIED.
- A repeated run reproduced its raw data byte for byte.
- The UT-01 baseline files are unchanged.

The data are **not uniformly clean**:
- The known UT-01 collision (`high_seed42`, J4) is reproduced.
- A **new collision** occurs in `high_seed43` (J2).
- Two `high` runs contain gridlock **teleports**.

All affected observations are flagged and traceable to their source events, not removed.

**Status: complete with documented limitations.**

## 2. Completed Tasks

| Step | Result | Acceptance |
|---|---|---|
| 1 — Review and schema | UT-01 files verified present; lane mapping (16 regular incoming lanes, 4 per J1–J4), TLS IDs, 6-phase `baseline_fixed` program inspected; TraCI semantics measured: time convention, `getSpentDuration`, empty-lane speed sentinel 13.89, `getCollisions` duplication. Schema in `src/traffic_data/schema.py`, dictionary `docs/ut02_data_dictionary.md` | PASS |
| 2 — Collector | `src/traffic_data/collector.py`, `scripts/collect_traci.py`. Smoke run (medium, 300 s): 480/480 observations, phases match program, 0 `getSpentDuration` mismatches, return code 0, clean close | PASS |
| 3 — Features and labels | `src/traffic_data/features.py`, `scripts/build_dataset.py`; exact-timestamp windows, exact *t*+30 labels; 10 synthetic tests (offsets, labels, gaps, run/lane isolation, duplicates) | PASS |
| 4 — Dataset generation | `scripts/generate_datasets.py`; 20/20 runs completed at 4200 s, unique run IDs, seeds documented, raw / processed / manifests written | PASS |
| 5 — Quality assurance | 38 pytest tests (10 need SUMO and/or the generated data); `scripts/validate_dataset.py` A–G checks: 63 PASS / 0 FAIL / 1 UNVERIFIED | PASS |
| 6 — Safety and data quality | Collision and teleport events from TraCI and SUMO outputs, configurable impact policy, per-observation and per-sample flags with event IDs, `docs/ut02_known_limitations.md` | PASS (with open safety findings) |

## 3. Files Created or Modified

**UT-01 files modified: none.** This was verified two ways:
- the validator compares the network, config, scenario and route hashes with `docs/reproducibility_manifest.json`;
- no file outside the UT-02 additions is newer than the UT-01 completion report.

`README.md` was not changed.

| Path | Purpose |
|---|---|
| `src/traffic_data/schema.py` | Column definitions (single source for writers, validator, dictionary) |
| `src/traffic_data/collector.py` | Read-only TraCI collector (1 s stepping, 10 s sampling, events) |
| `src/traffic_data/features.py` | Exact-timestamp history windows and *t*+30 labels |
| `src/traffic_data/quality.py` | Quality statuses, collision/teleport impact policy |
| `src/traffic_data/pipeline.py` | Run collection, dataset build, run-level splits |
| `src/traffic_data/datafiles.py`, `project.py`, `__init__.py` | Deterministic CSV/JSON I/O, hashing; paths and reuse of UT-01 modules |
| `scripts/collect_traci.py` | CLI: collect one run |
| `scripts/build_dataset.py` | CLI: raw → supervised dataset, splits, summary |
| `scripts/generate_datasets.py` | CLI: whole seed plan + dataset (keeps existing runs unless `--overwrite`) |
| `scripts/validate_dataset.py` | Dataset validation A–G, collision traceability, UT-01 integrity |
| `scripts/write_data_dictionary.py` | Generates `docs/ut02_data_dictionary.md` |
| `config/ut02_dataset.json` | Seed plan, sampling, collision policy, split |
| `tests/conftest.py`, `tests/test_ut02_{labels,quality,schema,splits,timestamps,reproducibility}.py`, `pytest.ini` | Test suite (`sumo` / `data` markers) |
| `data/routes/*.rou.xml` (20) | Route files per scenario/seed (UT-01 generator) |
| `data/raw/<run_id>_lane_observations.csv` (20), `data/raw/lane_observations_all.csv` | Raw observations |
| `data/raw/runs/<run_id>/` (20) | SUMO outputs per run (tripinfo, summary, statistics, collisions, log) as evidence |
| `data/processed/supervised_lane_30s.csv`, `splits.json`, `dataset_summary.json` | Supervised dataset, run-level split, counts and hashes |
| `data/manifests/runs/<run_id>.json` (20), `ut02_runs.json`, `validation_report.json` | Run manifests, validation results |
| `docs/ut02_data_dictionary.md`, `docs/ut02_known_limitations.md`, this report | Documentation |

## 4. Dataset Dimensions

| Item | Value |
|---|---|
| Runs | 20 (all `completed`, horizon 4200 s reached, SUMO exit code 0) |
| Scenarios | 4 (low, medium, high, asymmetric) |
| Unique seeds | 5 (42, 43, 44, 45, 46), each used for routes and SUMO |
| Intersections / incoming lanes | 4 / 16 |
| Raw observations | 134,400 (6,720 per run = 16 lanes × 420 samples at 10 … 4200 s) |
| Supervised samples | 129,600 (6,480 per run = 16 × 405 anchors at 130 … 4170 s; 32,400 per scenario) |
| Windows not created (boundary) | 4,800 (3,840 without full history, 960 without label) |
| Missing timestamps | 0 |
| Invalid observations | 0 |
| Raw quality | clean 133,116 · collision_affected 136 · teleport_affected 1,148 |
| Sample quality | clean 128,016 · collision_affected 196 · teleport_affected 1,388 |
| Split (runs / samples) | train 12 / 77,760 · validation 4 / 25,920 · test 4 / 25,920 |

## 5. Quality and Validation

| Suite | Executed | PASS | FAIL | SKIPPED / UNVERIFIED |
|---|---|---|---|---|
| `python -m pytest` (38 tests: 28 unit, 10 SUMO/data integration) | yes | 38 | 0 | 0 skipped |
| `python scripts/validate_dataset.py` | yes | 63 | 0 | 1 UNVERIFIED (split reliability), 5 INFO |

- **Timestamps:**
  - All raw times are multiples of 10 s, with no duplicate run/lane/time keys.
  - Completed runs have every sample from 10 to 4200 s on all 16 lanes.
  - Phase and elapsed time match the `baseline_fixed` schedule at all 134,400 observations.
- **Label offset:** `target_time_s − anchor_time_s = 30` for every sample. Every label equals the raw queue at
  exactly *t*+30, and every lag *k* equals the raw value at exactly *t*−10·*k* (checked for all samples).
- **Leakage:**
  - Predictors are exactly the 39 lag columns plus phase, elapsed time, arrivals and approach.
  - All are verified against raw data at or before the anchor.
  - Windows never cross runs or lanes.
  - Every run is in exactly one split.
- **Reproducibility:**
  - Re-collecting `low_seed42` reproduced the raw CSV byte for byte (validator and pytest), along with the
    normalized SUMO outputs.
  - Building samples twice, or from reversed input order, gives identical output.
  - The seed-42 route files are identical to the UT-01 routes.
- **Scenario coverage:** 5 runs per scenario. Every scenario is present in train, validation and test, and
  every lane has an equal sample count.

## 6. Safety Limitation

| Run | Event | Flags |
|---|---|---|
| `high_seed42` | Collision, J4, SUMO t = 3546 s (TraCI 3547 s), `high_02180` × `high_02049`, lane `:J4_15_0`. UT-01 event, reproduced exactly | 84 raw / 144 samples collision_affected |
| `high_seed43` | **New** collision, J2, SUMO t = 4149 s, `high_02314` × `high_02303`, lane `:J2_15_0`; preceded by 2 jam teleports at J2 | 52 raw / 52 samples collision_affected; 156 raw / 156 samples teleport_affected |
| `high_seed46` | 10 teleports (3 jam, 7 yield) between t ≈ 3094 s and 4175 s; no collision | 992 raw / 1,232 samples teleport_affected |

The `high_seed43` sample counts are equal because a sample affected by both events takes the more severe
`collision_affected` status.

- Collision flags name their source event (e.g. `high_seed42#c1`), and the event is recorded in the run
  manifest with SUMO's `collisions.xml`.
- TraCI and `collisions.xml` agree in all 20 runs. The 17 runs with neither collisions nor teleports
  contain only clean observations.
- No run lacks collision information, so `collision_unknown` does not occur. It remains implemented, so
  missing coverage is never reported as collision-free.
- The impact interval (junction scope, [t − 70 s, t + 140 s]) is a configurable **analysis assumption**.
- Unresolved:
  - root cause of both left-turn junction collisions;
  - gridlock in 2 of 5 high-demand runs;
  - yellow and all-red adequacy.

## 7. Open Issues

- **No failed tests.**
- **Unverified assumptions:**
  - impact-interval widths;
  - collision root cause;
  - representativeness of the unflagged parts of gridlocked runs;
  - statistical adequacy of 5 runs per scenario.
- **Reproducibility limits:**
  - verified on this machine only (Windows, Python 3.12.12, SUMO 1.28.0);
  - other SUMO or Python versions may change the simulation or `random` draws;
  - per-run manifests contain the TraCI port and absolute output paths, which are metadata and not
    compared.
- **Missing dependencies:** none. The pipeline uses the standard library plus sumolib/traci; pytest is
  needed only for tests.
- **Demand correlation:** `medium` and `asymmetric` with the same seed share departure times; the split
  keeps each seed in one split.

## 8. UT-03 Handoff Requirements

| Item | Value |
|---|---|
| Supervised dataset | `data/processed/supervised_lane_30s.csv` (SHA-256 `460db3ac2d4c…`) |
| Raw observations | `data/raw/lane_observations_all.csv` (SHA-256 `179cad6a19db…`) |
| Split | `data/processed/splits.json`: train seeds 42–44, validation 45, test 46 (all scenarios) |
| Definitions | `docs/ut02_data_dictionary.md`, `src/traffic_data/schema.py` (`PREDICTOR_FIELDS`, `TARGET_FIELD`) |
| Target | `target_queue_t_plus_30` = SUMO halting count (vehicles, speed < 0.1 m/s) on the lane at *t* + 30 s |
| Predictors | `queue_lag_0…12`, `vehicle_count_lag_0…12`, `mean_speed_lag_0…12` (lag *k* = *t* − 10·*k*), `tls_phase_index`, `phase_elapsed_s`, `arrivals_10s`, `approach`, `approach_group` |
| Regenerate | `python scripts/generate_datasets.py` (skips existing runs), then `python scripts/validate_dataset.py` |

Requirements for UT-03:
- **Split by run only**, using `splits.json`; never split samples randomly, because windows overlap.
- Fit all preprocessing (imputation, scaling, encoding) on the training runs only.
- `mean_speed_lag_k` is null on empty lanes; the imputation choice must be documented, not silently 0.
- **Quality filtering:** report metrics on `quality_status == "clean"` as the primary result. Report the
  effect of including flagged samples separately.
  - Never train on flagged samples without stating it.
  - Keep `high` results separate: the high test run (seed 46) is heavily teleport-affected.
- **Persistence baseline:** prediction = `queue_lag_0` (queue at *t*).
- **Random Forest / Gradient Boosting:** same features and splits as the persistence baseline.
- **Evaluation:**
  - report per scenario and overall;
  - with one validation and one test run per scenario, give run-level spread rather than a single number;
  - hyperparameters may be tuned only on the validation runs.
- UT-02 did **not** train or evaluate any model.

## 9. Final Acceptance Recommendation

**ACCEPTED WITH DOCUMENTED LIMITATIONS**

Justification:
- All six steps meet their acceptance gates with executed evidence: 38/38 tests, 63 validator PASS with
  0 FAIL, byte-identical repeat collection, unchanged UT-01 baseline, and exact label and lag verification
  over the full dataset.
- The limitations are documented rather than hidden. The dataset contains collision- and teleport-affected
  high-demand data (3 of 5 high runs) whose root causes are unverified. These samples are flagged and
  traceable, but the high-demand scenario is not a safety-validated basis for model evaluation.
- The split has only one validation and one test run per scenario.
