# UT-02 Known Limitations

Scope: the UT-02 data pipeline (`src/traffic_data/`, `scripts/collect_traci.py`, `build_dataset.py`,
`generate_datasets.py`, `validate_dataset.py`) and the dataset generated with `config/ut02_dataset.json`
(4 scenarios × seeds 42–46 = 20 runs).

## 1. Simulation safety: collisions

Both collisions were detected by TraCI `getCollisions()` and by SUMO's own `collisions.xml`, which agree
for every run. The evidence is kept in `data/raw/runs/<run_id>/` and in the run manifests.

| Run | SUMO time | First observed (TraCI time) | Junction / lane | Vehicles | Status |
|---|---|---|---|---|---|
| `high_seed42` | 3546 s | 3547 s | J4, `:J4_15_0` | `high_02180` × `high_02049` | Known UT-01 event, reproduced exactly |
| `high_seed43` | 4149 s | 4150 s | J2, `:J2_15_0` | `high_02314` × `high_02303` | **New in UT-02** |

- Both collisions occur on an internal lane of the same type: the second internal segment of
  a junction's EW left turn. This is consistent with the UT-01 finding: a permissive left-turner can
  stay inside the junction beyond the clearance interval. The root cause remains **unverified**.
  The `high_seed43` collision follows two "jam" teleports at J2 (t = 4147 s and 4149 s).
- No collisions occurred in any `low`, `medium` or `asymmetric` run, or in `high` seeds 44, 45 and 46.
  These runs are verified collision-free *for SUMO's collision detection*
  (`collision.check-junctions=true`, default thresholds). This is not proof of real-world safety.
- The network, signal programs and safety settings were **not** modified to remove the collisions.

## 2. Simulation validity: teleports in the high scenario

SUMO teleports a vehicle that has waited longer than `time-to-teleport` (300 s, the default). Teleports mean
the high-demand network gridlocks in some runs:

| Run | Teleports (SUMO `statistics.xml`) | Reasons |
|---|---|---|
| `high_seed43` | 2 | jam ×2 (both at J2 just before the collision) |
| `high_seed46` | 10 | jam ×3, yield ×7 (t ≈ 3094–4175 s) |

- UT-01 ran only seed 42 and saw no teleports. UT-02 shows the `high` scenario is close to or beyond
  network capacity for some demand realisations.
- After a teleport the simulated state no longer matches physical traffic: vehicles vanish and reappear
  downstream, and a re-insertion onto a monitored lane counts as an arrival.
- Three of the five `high` runs (seeds 42, 43 and 46) contain collisions and/or teleports.

## 3. Quality-flag policy (analysis assumptions)

| Event | Scope | Interval flagged | Basis |
|---|---|---|---|
| Collision | incoming lanes of the collision junction | [t_event − 70 s, t_event + 140 s] | **Assumption**: one cycle before (the UT-01 victim had been stalled 35 s before impact), two cycles after |
| Teleport start or end | all 16 lanes | [t_event − 70 s, t_event + 140 s] | **Assumption**; network scope because the collector does not track the teleporting vehicle's lane |

- `t_event` is the TraCI time at which the event was first observed.
- Both interval widths and the collision scope are configurable in `config/ut02_dataset.json`.
- They are *not* measured impact durations. Effects outside the interval, e.g. at neighbouring junctions
  after a collision, are not flagged.
- Flagged observations keep their original values; nothing is deleted or imputed.
- A supervised sample takes the most severe status of its 13 history observations and its label observation.
  `quality_reason` states whether the history, the label or both are affected.
- Flagged counts: raw 136 collision-affected and 1,148 teleport-affected out of 134,400.
  Samples 196 collision-affected and 1,388 teleport-affected out of 129,600.
- Statuses `collision_unknown`, `incomplete_run` and `invalid` are implemented and tested but did not occur.
  Every run completed, and collision information was verified for every run.

## 4. Measurement limitations

- **Queue = stopped vehicles, not metres.** `queue_count` is SUMO's halting count (speed < 0.1 m/s).
  It counts vehicles stopped for any reason: at a red signal, yielding as a permissive left-turner, blocked
  behind a left-turner, or in gridlock.
- **Signal timing convention.** The phase reported at TraCI time T was applied during [T − 1, T).
  The validator checks this against the `baseline_fixed` schedule at all 134,400 observations.
- **Mean speed** is null on empty lanes, replacing SUMO's 13.89 m/s sentinel. Speeds can exceed the limit
  by about 10 % (SUMO default `speedDev` 0.1).
- **Arrivals** are lane entry events detected by comparing vehicle-ID sets every 1 s. They include insertions
  on boundary lanes and teleport re-insertions (flagged runs only).
- **Partial windows at run boundaries.** The first 12 and last 3 sample times of each lane cannot anchor a
  sample (no full 120 s history or no t + 30 label). 4,800 windows are not created by design.
- `traci` has no separate package version: it is bundled with SUMO 1.28.0, and TraCI API level 22 is recorded.

## 5. Demand independence and splits

- Each seed regenerates the routes **and** seeds SUMO, so runs of one scenario with different seeds are
  independent demand realisations. Seed 42 reproduces the UT-01 route files byte for byte.
- `medium` and `asymmetric` with the **same seed share departure times** (common random numbers; same rate,
  same random-draw sequence). They are correlated, which is why the split assigns seeds, not runs, to splits.
- Run-level split: seeds 42–44 train (12 runs), 45 validation (4 runs), 46 test (4 runs), every scenario in
  every split. With only 5 runs per scenario, validation and test hold **one run per scenario**, so split
  metrics will have high variance (marked UNVERIFIED by the validator).
- The `high` test run (`high_seed46`) is the most teleport-affected run (1,232 of its 6,480 samples flagged).
  Unfiltered high-demand test results would be dominated by gridlock behaviour.
- Consecutive samples of one lane share 12 of their 13 history values. Samples are strongly autocorrelated
  and must never be split randomly.

## 6. Other limitations inherited from UT-01

- Fixed minimum-hop routes, passenger cars only, SUMO default driver model, no pedestrians.
- Fixed-time signals only; the yellow (3 s) and all-red (2 s) times are not universally safety-validated.
- Permissive left turns share the single lane and can block through traffic.
- Data files total about 83 MB; there is no version control in the repository.

## 7. Unverified assumptions

- Root cause of both junction collisions.
- Collision and teleport impact-interval widths (Section 3).
- Whether observations outside the flagged intervals of runs with gridlock (`high_seed43`, `high_seed46`)
  are representative of realistic traffic.
- Statistical adequacy of 5 runs per scenario for model selection.
