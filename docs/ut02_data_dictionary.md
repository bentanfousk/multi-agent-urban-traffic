# UT-02 Data Dictionary

Generated from `src/traffic_data/schema.py` by `scripts/write_data_dictionary.py`.

## Observation unit and files

| Dataset | One record = | File |
|---|---|---|
| Raw lane observations | simulation run × intersection × incoming lane × simulation timestamp | `data/raw/<run_id>_lane_observations.csv`, combined in `data/raw/lane_observations_all.csv` |
| Supervised samples | simulation run × intersection × incoming lane × anchor time *t* | `data/processed/supervised_lane_30s.csv` |

Only the 16 regular incoming lanes listed in `config/intersection_lanes.json` (4 per intersection
J1–J4) are observation units. Outgoing lanes and SUMO internal (`:`) lanes are never prediction targets.

## Measurement conventions

- **Sampling convention.** The collector advances SUMO in 1 s steps. After each `simulationStep()` it reads
  the actual TraCI time `T = traci.simulation.getTime()`. An observation is stored when `T` is a multiple of
  10 s: T = 10, 20, …, 4200 for the 4200 s horizon, i.e. 420 per lane.
  - The initial state at T = 0 (before any step) is not stored.
  - Vehicle quantities describe the state at T.
  - The signal phase reported at T is the one applied during [T − 1, T). In SUMO, the phase that starts
    at program time 30 s is first reported at T = 31.
- **Queue (prediction target).** `queue_count` = `traci.lane.getLastStepHaltingNumber(lane)`: the number of
  vehicles on the lane with speed < 0.1 m/s (SUMO's halting threshold).
  - It is a **count of stopped vehicles, not a queue length in metres**.
  - It counts every halted vehicle on the lane, whether it is waiting at the signal, blocked or yielding.
  - UT-01 verified that it equals a direct per-vehicle speed check (speed < 0.1 m/s) at every step.
- **Mean speed.** SUMO returns the lane speed limit (13.89 m/s) for an empty lane. The collector stores
  **null** whenever `vehicle_count = 0`; it never writes 0 or 13.89 for an empty lane.
- **Arrivals.** `arrivals_10s` counts lane entry events in (T − 10, T].
  - At every 1 s step, the lane's vehicle-ID set is compared with the previous step; each new ID is one entry.
  - Entries include vehicles inserted directly onto boundary entry lanes.
  - Lane changes cannot create entries (one lane per edge).
  - A vehicle needs far more than 1 s to traverse a 285 m lane, so no entry is missed between steps.
  - This is not the change in occupancy (`vehicle_count`).
  - Teleport re-insertions would count as entries; teleports are flagged by `quality_status`. None
    occurred in the generated runs.
- **Phase elapsed.** `phase_elapsed_s` comes from the phase-change history tracked at every 1 s step from
  T = 0, not from `T mod 70`. It is cross-checked against `traci.trafficlight.getSpentDuration` at every step.
- **Missing values.** Empty CSV cells are nulls and are never converted to 0. In the supervised data only the
  `mean_speed_lag_k` columns can be null (empty lane at that time). Windows with a missing timestamp or
  missing label are not created at all; nearest-timestamp matching is never used.
- **Quality statuses** (least to most severe): `clean`, `teleport_affected`, `collision_affected`, `collision_unknown`, `incomplete_run`, `invalid`.
  - A sample takes the most severe status of its 13 history observations and its label observation.
  - The collision-impact interval is a configurable analysis assumption (`config/ut02_dataset.json`);
    see `docs/ut02_known_limitations.md`.

## Raw lane observations

| Column | Type | Unit | Source | Frequency | Nullable | Valid range | Interpretation | Known limitations |
|---|---|---|---|---|---|---|---|---|
| `run_id` | string | - | collector: `<scenario>_seed<seed>` | per run | no | unique per run | Identifier of one SUMO simulation run; the grouping unit for splits. |  |
| `scenario_id` | string | - | scenario JSON `name` | per run | no | low, medium, high, asymmetric | Demand scenario of the run. |  |
| `seed` | integer | - | collector argument | per run | no | >= 0 | Seed used for route generation and for SUMO (`--seed`); both equal by design. | Runs of `medium` and `asymmetric` with the same seed share departure times (common random numbers). |
| `sim_time_s` | integer | s | traci.simulation.getTime() after simulationStep() | every 10 s of simulated time | no | 10, 20, ..., horizon | Simulation time of the observation. The state is the one at the end of the step that advanced the clock to this time. | Signal state at this time was applied during the step [t-1, t). |
| `intersection_id` | string | - | config/intersection_lanes.json | static | no | J1, J2, J3, J4 | Signalized intersection the lane leads into (TraCI TLS ID). |  |
| `lane_id` | string | - | config/intersection_lanes.json | static | no | 16 regular incoming lanes | SUMO lane ID of the incoming lane (primary observation unit). | Internal `:` lanes and outgoing lanes are never observation units. |
| `approach` | string | - | config/intersection_lanes.json | static | no | N, S, E, W | Side of the intersection the lane arrives from. |  |
| `approach_group` | string | - | config/intersection_lanes.json | static | no | NS, EW | Signal group serving the lane (NS green in phase 0, EW green in phase 3). |  |
| `queue_count` | integer | vehicles | traci.lane.getLastStepHaltingNumber | every 10 s of simulated time | no | >= 0, <= vehicle_count | Stopped vehicles on the lane: SUMO halting count, speed < 0.1 m/s. | Count of vehicles, not queue length in metres; includes vehicles stopped for any reason. |
| `vehicle_count` | integer | vehicles | traci.lane.getLastStepVehicleNumber | every 10 s of simulated time | no | >= 0 | Vehicles on the lane at the observation time. |  |
| `mean_speed_mps` | float | m/s | traci.lane.getLastStepMeanSpeed | every 10 s of simulated time | yes | 0 .. ~15.3 when vehicle_count > 0; null when vehicle_count = 0 | Mean speed of the vehicles on the lane. | SUMO returns the lane speed limit (13.89) for an empty lane; that sentinel is stored as null, never as 0 or 13.89. Speeds can exceed the limit by up to ~10% (SUMO speedDev 0.1). |
| `tls_phase_index` | integer | - | traci.trafficlight.getPhase | every 10 s of simulated time | no | 0..5 | Phase of the intersection's `baseline_fixed` program: 0 NS green, 1 NS yellow, 2 all-red, 3 EW green, 4 EW yellow, 5 all-red. |  |
| `phase_elapsed_s` | integer | s | phase-change history tracked every 1 s step (cross-checked against traci.trafficlight.getSpentDuration) | every 10 s of simulated time | no | 1 .. phase duration | Seconds the current phase has been active at sim_time_s. |  |
| `arrivals_10s` | integer | vehicles | lane vehicle-ID sets compared every 1 s step | every 10 s of simulated time | no | >= 0 | Lane entry events in (t-10, t]: vehicle IDs present on the lane at a step but not at the previous step. Includes vehicles inserted (departing) onto boundary entry lanes. | Teleport re-insertions onto a lane would count as entries; they are flagged via quality_status. One lane per edge, so lane changes cannot create entries. |
| `collision_affected` | string | - | quality policy applied to collision events (SUMO collision-output and TraCI getCollisions) | every 10 s of simulated time | no | true, false, unknown | Whether the observation lies in a configured collision-impact interval of its intersection. | The impact interval is a configurable analysis assumption, not a measured fact. |
| `quality_status` | string | - | quality policy | every 10 s of simulated time | no | clean, teleport_affected, collision_affected, collision_unknown, incomplete_run, invalid | Most severe applicable data-quality status. |  |
| `quality_reason` | string | - | quality policy | every 10 s of simulated time | yes | free text | Why the status is not `clean` (e.g. event ID and window); empty when clean. |  |

## Supervised samples (30 s-ahead)

History convention: `lag_0` = *t*, `lag_k` = *t* − 10·k s, `lag_12` = *t* − 120 s (13 samples covering
120 s inclusive). Target: `target_queue_t_plus_30` = `queue_count` at exactly *t* + 30 s.
With samples at 10 … 4200 s, valid anchors are 130 … 4170 s, i.e. 405 anchors per lane and run.
Predictors (the `PREDICTOR_FIELDS` in the schema) are the lag columns plus `tls_phase_index`,
`phase_elapsed_s`, `arrivals_10s`, `approach` and `approach_group`; all are known at the anchor time.

| Column | Type | Unit | Source | Frequency | Nullable | Valid range | Interpretation | Known limitations |
|---|---|---|---|---|---|---|---|---|
| `run_id` | string | - | collector: `<scenario>_seed<seed>` | per run | no | unique per run | Identifier of one SUMO simulation run; the grouping unit for splits. |  |
| `scenario_id` | string | - | scenario JSON `name` | per run | no | low, medium, high, asymmetric | Demand scenario of the run. |  |
| `seed` | integer | - | collector argument | per run | no | >= 0 | Seed used for route generation and for SUMO (`--seed`); both equal by design. | Runs of `medium` and `asymmetric` with the same seed share departure times (common random numbers). |
| `intersection_id` | string | - | config/intersection_lanes.json | static | no | J1, J2, J3, J4 | Signalized intersection the lane leads into (TraCI TLS ID). |  |
| `lane_id` | string | - | config/intersection_lanes.json | static | no | 16 regular incoming lanes | SUMO lane ID of the incoming lane (primary observation unit). | Internal `:` lanes and outgoing lanes are never observation units. |
| `approach` | string | - | config/intersection_lanes.json | static | no | N, S, E, W | Side of the intersection the lane arrives from. |  |
| `approach_group` | string | - | config/intersection_lanes.json | static | no | NS, EW | Signal group serving the lane (NS green in phase 0, EW green in phase 3). |  |
| `anchor_time_s` | integer | s | raw sim_time_s | per sample | no | 130 .. horizon - 30 | Prediction time t; every predictor is measured at or before t. |  |
| `target_time_s` | integer | s | anchor_time_s + 30 | per sample | no | anchor + 30 | Time of the label observation. |  |
| `queue_lag_0 … queue_lag_12` | integer | vehicles | raw `queue_count` at anchor_time_s − 10·k (exact match) | per sample | no | as raw `queue_count` | `queue_count` observed 10·k s before the anchor (k = 0 … 12). |  |
| `vehicle_count_lag_0 … vehicle_count_lag_12` | integer | vehicles | raw `vehicle_count` at anchor_time_s − 10·k (exact match) | per sample | no | as raw `vehicle_count` | `vehicle_count` observed 10·k s before the anchor (k = 0 … 12). |  |
| `mean_speed_lag_0 … mean_speed_lag_12` | float | m/s | raw `mean_speed_mps` at anchor_time_s − 10·k (exact match) | per sample | yes | as raw `mean_speed_mps` | `mean_speed_mps` observed 10·k s before the anchor (k = 0 … 12). | null only when the lane was empty |
| `tls_phase_index` | integer | - | raw tls_phase_index at anchor | per sample | no | 0..5 | Signal phase at the anchor time. |  |
| `phase_elapsed_s` | integer | s | raw phase_elapsed_s at anchor | per sample | no | 1 .. phase duration | Elapsed time in the current phase at the anchor time. |  |
| `arrivals_10s` | integer | vehicles | raw arrivals_10s at anchor | per sample | no | >= 0 | Lane entries in (t-10, t]. |  |
| `target_queue_t_plus_30` | integer | vehicles | raw queue_count at anchor_time_s + 30 | per sample | no | >= 0 | Prediction target: stopped-vehicle count 30 s after the anchor. | Exact timestamp match only; samples without an observed label are not created. |
| `collision_affected` | string | - | raw collision_affected over [anchor-120, anchor+30] | per sample | no | true, false, unknown | true if any history or label observation is collision-affected; unknown if any is unknown. |  |
| `quality_status` | string | - | most severe raw status over [anchor-120, anchor+30] | per sample | no | clean, teleport_affected, collision_affected, collision_unknown, incomplete_run, invalid | Sample-level data-quality status. |  |
| `quality_reason` | string | - | quality policy | per sample | yes | free text | Which part of the window (history and/or label) caused a non-clean status. |  |
