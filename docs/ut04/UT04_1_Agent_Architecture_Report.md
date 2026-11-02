# UT-04.1 — Repository Audit and Intelligent Multi-Agent Architecture Conception

**Project:** Intelligent Multi-Agent Traffic Management
**Work unit:** UT-04.1 (audit and conception only)
**Date:** 2026-10-30
**Status:** READY FOR ARCHITECTURE REVIEW. Nothing in this report is implemented.

> **Labelling convention.** **VERIFIED** means the statement was checked in this audit against a
> repository file, symbol or measured output, and the source is cited. **DERIVED** means it follows
> from verified facts by stated reasoning but has not been run in SUMO. **PROPOSED** marks a design
> that does not exist yet. **UNRESOLVED** marks a decision or fact that needs approval or new evidence.
> Symbolic parameters (for example `g_min`, `θ_R`, `β`) are left without values on purpose. This
> audit does not introduce any unverified timing constant.

---

## 1. Executive summary

The repository holds a complete, reproducible SUMO 1.28.0 environment (UT-01). It also holds a
TraCI observation pipeline (UT-02) and a frozen, hash-verified queue forecaster (UT-03). The forecaster
already has a live inference path that was written for UT-04: `LaneFeatureBuffer`, `intersection_batch`
and `FrozenForecaster.predict_buffers`. No agent, controller or TraCI command that changes the
simulation exists yet. All existing TraCI code is read-only.

Topology and signals are simple and identical at all four intersections, and every mapping was verified
from `network/urban.net.xml` and `config/traffic_lights.add.xml`:

- J1–J4 are 4-arm junctions. Each has four single-lane approaches with shared right, straight and left
  movements: 12 controlled links per junction, 48 in total.
- Every junction runs the static program `baseline_fixed`. It has six phases:
  `NS_green 30 s → NS_yellow 3 s → all_red 2 s → EW_green 30 s → EW_yellow 3 s → all_red 2 s`.
  The cycle is 70 s and the offset is 0. Left turns are permissive (`g`).

The audit found one constraint that drives the whole architecture.

**The frozen forecaster accepts only 14 discrete (lane state, lane-state elapsed time) pairs.** These are
red elapsed ∈ {2, 7, …, 37} s and green elapsed ∈ {5, 10, …, 30} s
(`results/ut03/package/feature_manifest.json → observed_signal_states_train`, enforced at
`src/queue_prediction/deployment.py:88-89`). Any of the following makes `predict_buffers` raise
`ValueError`, so no forecast is produced for that intersection:

- a green longer than 30 s;
- an opposing red longer than 37 s;
- a phase switch that is not on a 5-s grid;
- a yellow lane state at a 10-s sample instant.

From this the report derives a **support-preserving action space**. The DERIVED result is stated in §8.2
and must be confirmed by a SUMO run in UT-04.2. Under it, agents may only **truncate** a green service
phase, at decision instants on the 10-s sampling grid. Extensions are not allowed, and the verified
program keeps supplying the yellow, the all-red and the 30-s maximum green.

A second, more subtle limitation: the forecaster was trained only under fixed-time control. Its output is
therefore implicitly a forecast **under continuation of the fixed-time plan**. It is not a
counterfactual forecast conditioned on the agent's action. The proposed prediction-aware and cooperative
rules use it only as an anticipatory pressure signal, with an explicit saturation guard. At queues ≥ 38
vehicles the UT-03 official test MAE was 5.02 with bias −4.96, against 2.18 for persistence.

**Recommended architecture (PROPOSED):**

- Four decentralised `IntersectionAgent`s, each with local perception (the existing `LaneFeatureBuffer`
  ×4) and a `PredictionAdapter` around the unmodified `FrozenForecaster`.
- Interchangeable deterministic policies: fixed-time, reactive, forecast-informed and cooperative.
- An independent `SafetySupervisor` that has the final say on every request.
- A synchronous `MessageBus` for advisory neighbour messages.
- A single `SimulationCoordinator` that owns the only TraCI connection.
- Separate experiment logging and evaluation.

---

## 2. Verified repository inventory

The project is **not a git repository**. Integrity was checked with SHA-256 instead (§6.10, §20).

### 2.1 Required items

| Required item | Path(s) | Status |
|---|---|---|
| SUMO network | `network/urban.net.xml` (compiled, netconvert 1.28.0); sources `network/nodes.nod.xml`, `network/edges.edg.xml`, `network/connections.con.xml`; generator `scripts/build_network.py` | VERIFIED |
| SUMO configuration | `config/simulation.sumocfg` (begin 0, end 4200, step 1 s, `collision.action=warn`, `collision.check-junctions=true`, seed 42) | VERIFIED |
| Traffic-light programs | `config/traffic_lights.add.xml` (`baseline_fixed`, lines 3-34); generator `scripts/generate_traffic_lights.py`; validator `scripts/validate_traffic_lights.py`. **Also** netconvert's default program `programID="0"` embedded in `network/urban.net.xml:297-320` (42 s green / 3 s yellow, no all-red), which is inactive at runtime | VERIFIED |
| Routes / demand | `demand/generate_routes.py`; `demand/scenarios/{low,medium,high,asymmetric}.json`; UT-01 routes `routes/*.rou.xml`; UT-02 routes `data/routes/<scenario>_seed{42..46}.rou.xml` | VERIFIED |
| Intersection → lane mapping | `config/intersection_lanes.json` (incoming lanes, approach, NS/EW group, length, `tls_link_indices`) | VERIFIED |
| Lane → signal link mapping | `config/intersection_lanes.json → tls_link_indices`; cross-checked with `<connection … tl= linkIndex=>` in `network/urban.net.xml:404-451` | VERIFIED |
| Movement mapping (link → direction → outgoing lane) | **No configuration file.** Present only in `network/urban.net.xml:404-451` (attributes `dir`, `to`, `via`). Extracted in §3.3 | MISSING as a config artifact; VERIFIED from the net |
| Existing TraCI code | `scripts/run_simulation.py` (UT-01 runner, read-only), `src/traffic_data/collector.py` (UT-02 collector, read-only), `scripts/check_traci_readiness.py`, `scripts/smoke_test.py`, `scripts/validate_traffic_lights.py`, `tests/test_ut03_signal.py::test_live_buffers_reproduce_offline_features_exactly` | VERIFIED. **No `setPhase`/`setProgram`/`setRedYellowGreenState` call exists** (grep over `scripts/` and `src/`) |
| UT-02 schema and generation | `src/traffic_data/{schema,collector,features,quality,pipeline,datafiles,project}.py`; `scripts/{collect_traci,build_dataset,generate_datasets,validate_dataset,write_data_dictionary}.py`; `config/ut02_dataset.json`; `docs/ut02_data_dictionary.md`; `docs/ut02_known_limitations.md` | VERIFIED |
| UT-02 data | `data/raw/<run>_lane_observations.csv` (20 runs), `data/raw/lane_observations_all.csv`, `data/processed/supervised_lane_30s.csv`, `data/processed/splits.json`, `data/manifests/runs/*.json` | VERIFIED (read-only) |
| UT-03 feature manifest | `results/ut03/package/feature_manifest.json` (byte-identical to `results/ut03/data_preparation/feature_manifest.json`) | VERIFIED |
| Frozen model + metadata | `results/ut03/package/model.joblib`, `results/ut03/package/metadata.json`; freeze record `results/ut03/evaluation/freeze_manifest.json` | VERIFIED (hashes §6.10) |
| Deployment | `src/queue_prediction/deployment.py` (90 lines) | VERIFIED |
| Supporting UT-03 modules | `src/queue_prediction/{features,signal,modeling,data,latency,metrics}.py` | VERIFIED |
| UT-03 ↔ UT-04 interface doc | `docs/ut03_ut04_forecasting_interface.md` | VERIFIED |
| Tests | `tests/test_ut02_*.py` (6), `tests/test_ut03_*.py` (7), `tests/conftest.py`, `pytest.ini` (markers `sumo`, `data`) | VERIFIED |
| Notebooks | `notebooks/UT03_CRISP_DM.ipynb` (73 cells), `notebooks/UT03_CRISP_DM_Rebuilt.ipynb` (61 cells) | VERIFIED. **No UT-04 notebook** |
| Baseline controller results | `results/scenarios/<scenario>/seed_42[_repeat]/` (UT-01 metrics, tripinfo, queue_timeseries), `results/scenario_comparison.{csv,json}` | VERIFIED (seed 42 only; `medium` also has seed 123) |
| Python packaging (`pyproject.toml` / `setup.py`) | — | **MISSING**. The interface doc says "install the project's Python package from `src/`", but no packaging file exists. Imports work through `sys.path` insertion (`tests/conftest.py:8-10`, `src/queue_prediction/data.py:14-16`) |
| UT-04 code, docs, notebook | — | MISSING (expected; this report is the first UT-04 artifact) |
| Turning-ratio / OD-to-movement statistics | — | MISSING. They can be derived from route files but are not stored |

### 2.2 Environment (VERIFIED in this session)

- Python 3.12.12, scikit-learn 1.4.2, NumPy 1.26.4, pandas 2.2.2, joblib 1.4.2. These are exactly the
  versions pinned in `results/ut03/package/metadata.json → software`.
- SUMO binary `C:\Program Files (x86)\SUMO\bin\sumo`, `SUMO_HOME` set. Run manifests record
  `SUMO 1.28.0`.

---

## 3. Verified SUMO topology and signals

### 3.1 Network

| Fact | Value | Source |
|---|---|---|
| Layout | 2×2 grid, 300 m spacing: J1 (0,300) NW, J2 (300,300) NE, J3 (0,0) SW, J4 (300,0) SE | `network/nodes.nod.xml`; `urban.net.xml:324,338,352,366` |
| Boundary nodes | N1, N2, S1, S2, E1, E2, W1, W2 (`dead_end` after netconvert) | `urban.net.xml:322-385` |
| Lanes | 1 lane per directed edge, 24 edges, speed 13.89 m/s | `network/edges.edg.xml` |
| Lane length | 285.6 m internal (between two signals); 292.8 m boundary | `config/intersection_lanes.json` |
| Observed max queue = max vehicles on a lane (UT-02, all 20 runs) | 38 on internal lanes `J1_to_J2_0, J1_to_J3_0, J2_to_J4_0, J3_to_J1_0, J4_to_J3_0`; 39 on all others | computed read-only from `data/raw/lane_observations_all.csv` |
| Vehicle type | `<vType id="passenger" vClass="passenger"/>` (SUMO defaults) | `data/routes/*.rou.xml` line 4 |

### 3.2 Junction ↔ traffic-light IDs

The audit did not assume these were equal. In `urban.net.xml` each `<junction id="Jk" type="traffic_light">`
is controlled by `<tlLogic id="Jk">`, and every controlled connection carries `tl="Jk"` with its own
junction ID. `config/intersection_lanes.json` also states `"tls_id": "Jk"`, and the UT-02 collector
asserts at runtime that `trafficlight.getIDList() == ["J1","J2","J3","J4"]` and that
`getControlledLanes(j)` equals the mapping (`src/traffic_data/collector.py:156-163`).
**Result: junction ID = TLS ID for J1–J4 (VERIFIED).**

### 3.3 Incoming lanes, controlled links and movements (VERIFIED, `urban.net.xml:404-451`)

Link indices follow the pattern N (0–2), E (3–5), S (6–8), W (9–11), each ordered right, straight,
left. "→ Jk" marks an internal lane that is an incoming lane of neighbour Jk. "exit" marks a boundary
lane.

| TLS | Incoming lane | From | Group | Link: dir → outgoing lane |
|---|---|---|---|---|
| J1 | `N1_to_J1_0` | N | NS | 0: r → `J1_to_W1` exit · 1: s → `J1_to_J3` (→J3) · 2: l → `J1_to_J2` (→J2) |
| J1 | `J2_to_J1_0` | E | EW | 3: r → `J1_to_N1` exit · 4: s → `J1_to_W1` exit · 5: l → `J1_to_J3` (→J3) |
| J1 | `J3_to_J1_0` | S | NS | 6: r → `J1_to_J2` (→J2) · 7: s → `J1_to_N1` exit · 8: l → `J1_to_W1` exit |
| J1 | `W1_to_J1_0` | W | EW | 9: r → `J1_to_J3` (→J3) · 10: s → `J1_to_J2` (→J2) · 11: l → `J1_to_N1` exit |
| J2 | `N2_to_J2_0` | N | NS | 0: r → `J2_to_J1` (→J1) · 1: s → `J2_to_J4` (→J4) · 2: l → `J2_to_E1` exit |
| J2 | `E1_to_J2_0` | E | EW | 3: r → `J2_to_N2` exit · 4: s → `J2_to_J1` (→J1) · 5: l → `J2_to_J4` (→J4) |
| J2 | `J4_to_J2_0` | S | NS | 6: r → `J2_to_E1` exit · 7: s → `J2_to_N2` exit · 8: l → `J2_to_J1` (→J1) |
| J2 | `J1_to_J2_0` | W | EW | 9: r → `J2_to_J4` (→J4) · 10: s → `J2_to_E1` exit · 11: l → `J2_to_N2` exit |
| J3 | `J1_to_J3_0` | N | NS | 0: r → `J3_to_W2` exit · 1: s → `J3_to_S1` exit · 2: l → `J3_to_J4` (→J4) |
| J3 | `J4_to_J3_0` | E | EW | 3: r → `J3_to_J1` (→J1) · 4: s → `J3_to_W2` exit · 5: l → `J3_to_S1` exit |
| J3 | `S1_to_J3_0` | S | NS | 6: r → `J3_to_J4` (→J4) · 7: s → `J3_to_J1` (→J1) · 8: l → `J3_to_W2` exit |
| J3 | `W2_to_J3_0` | W | EW | 9: r → `J3_to_S1` exit · 10: s → `J3_to_J4` (→J4) · 11: l → `J3_to_J1` (→J1) |
| J4 | `J2_to_J4_0` | N | NS | 0: r → `J4_to_J3` (→J3) · 1: s → `J4_to_S2` exit · 2: l → `J4_to_E2` exit |
| J4 | `E2_to_J4_0` | E | EW | 3: r → `J4_to_J2` (→J2) · 4: s → `J4_to_J3` (→J3) · 5: l → `J4_to_S2` exit |
| J4 | `S2_to_J4_0` | S | NS | 6: r → `J4_to_E2` exit · 7: s → `J4_to_J2` (→J2) · 8: l → `J4_to_J3` (→J3) |
| J4 | `J3_to_J4_0` | W | EW | 9: r → `J4_to_S2` exit · 10: s → `J4_to_E2` exit · 11: l → `J4_to_J2` (→J2) |

Outgoing lanes are `J1_to_{N1,W1,J2,J3}_0`, `J2_to_{N2,E1,J1,J4}_0`, `J3_to_{S1,W2,J1,J4}_0` and
`J4_to_{S2,E2,J2,J3}_0`. Each junction also has internal waiting lanes for permissive left turns
(`:Jk_12_0 … :Jk_15_0`, `urban.net.xml:324`). Both UT-02 collisions happened on such an internal
lane (`:J4_15_0`, `:J2_15_0`).

### 3.4 Neighbour connectivity (VERIFIED)

```mermaid
graph LR
  J1 -- "J1_to_J2_0 (285.6 m)" --> J2
  J2 -- "J2_to_J1_0" --> J1
  J1 -- "J1_to_J3_0" --> J3
  J3 -- "J3_to_J1_0" --> J1
  J2 -- "J2_to_J4_0" --> J4
  J4 -- "J4_to_J2_0" --> J2
  J3 -- "J3_to_J4_0" --> J4
  J4 -- "J4_to_J3_0" --> J3
```

The neighbour sets are N(J1) = {J2, J3}, N(J2) = {J1, J4}, N(J3) = {J1, J4} and N(J4) = {J2, J3}.
There are no diagonal links. Horizontal internal lanes are EW approaches at both ends. Vertical internal
lanes are NS approaches at both ends. DERIVED: free-flow travel time on an internal lane is
285.6 / 13.89 ≈ 20.6 s, excluding junction traversal.

### 3.5 Signal program (VERIFIED, `config/traffic_lights.add.xml:3-34`)

All four `tlLogic` elements are `type="static" programID="baseline_fixed" offset="0"` and are identical
(asserted by `tests/test_ut03_signal.py::test_program_is_the_verified_baseline`).

| Index | Name | Duration (s) | State (12 links) | Role |
|---|---|---|---|---|
| 0 | `NS_green` | 30 | `GGgrrrGGgrrr` | green service (NS) |
| 1 | `NS_yellow` | 3 | `yyyrrryyyrrr` | change interval |
| 2 | `all_red_1` | 2 | `rrrrrrrrrrrr` | clearance |
| 3 | `EW_green` | 30 | `rrrGGgrrrGGg` | green service (EW) |
| 4 | `EW_yellow` | 3 | `rrryyyrrryyy` | change interval |
| 5 | `all_red_2` | 2 | `rrrrrrrrrrrr` | clearance |

- **Timing type:** fixed-time (static), not actuated. The cycle is 70 s and there is no offset
  coordination (all offsets are 0).
- **Valid transition sequence:** the cyclic order 0→1→2→3→4→5→0. `validate_traffic_lights.py:251-277`
  checks that green ends only through yellow, that yellow never returns to green, and that every
  green-to-green change passes through yellow and all-red.
- **Green service phases:** exactly two, 0 (NS) and 3 (EW). Opposing approaches are green together.
  Left turns are permissive `g`, and there are no protected-left phases.
- **Runtime activation:** both `baseline_fixed` and the net's program `0` are loaded. Program
  `baseline_fixed` was active at every sampled step of all 20 UT-02 runs: the collector flags
  `active program is not baseline_fixed` as `invalid` (`collector.py:188,227-228`) and no `invalid`
  status occurred (`data/manifests/runs/*.json`). Program `0` must never be activated.
- **Constraints relevant to adaptive control:**
  1. The yellow time (3 s) and all-red time (2 s) are not universally safety-validated
     (`docs/ut02_known_limitations.md §6`; smoke test marks them UNVERIFIED).
  2. Permissive left-turners can remain inside the junction past clearance. This is linked to both
     high-demand collisions, root cause unverified. More frequent transitions mean more clearance
     events (Risk R5).
  3. The forecaster's signal support (§6.6) is tied to this exact timing.

---

## 4. Verified UT-02 observation contract

Source of truth: `src/traffic_data/schema.py:52-87` (raw) and `:105-128` (supervised). Collector:
`src/traffic_data/collector.py:174-243`.

| Column | Type | Definition (VERIFIED) |
|---|---|---|
| `run_id`, `scenario_id`, `seed` | string, string, int | run identifiers |
| `sim_time_s` | int | `traci.simulation.getTime()` after `simulationStep()`; recorded when `T % 10 == 0` (`collector.py:219`); the state at T is the one applied during [T−1, T) |
| `intersection_id`, `lane_id`, `approach`, `approach_group` | string | from `config/intersection_lanes.json` |
| `queue_count` | int | `lane.getLastStepHaltingNumber` (SUMO halting: speed < 0.1 m/s), vehicles, not metres |
| `vehicle_count` | int | `lane.getLastStepVehicleNumber` |
| `mean_speed_mps` | float, nullable | `lane.getLastStepMeanSpeed` rounded to 4 d.p.; **null when `vehicle_count == 0`** (`collector.py:237`) |
| `tls_phase_index` | int 0..5 | `trafficlight.getPhase` (subscription) |
| `phase_elapsed_s` | int ≥ 1 | phase-change history tracked every 1 s, cross-checked with `getSpentDuration` (`collector.py:184-190`) |
| `arrivals_10s` | int | count of vehicle IDs present at a step but not at the previous step, summed over (t−10, t] (`collector.py:193-197`); includes insertions and teleport re-insertions |
| `collision_affected` | "true"/"false"/"unknown" | quality policy (`quality.py:69-105`) |
| `quality_status` | enum | `clean < teleport_affected < collision_affected < collision_unknown < incomplete_run < invalid` |
| `quality_reason` | text | — |

- **Signal-state representation in UT-02:** phase index plus phase elapsed time only. The state string
  is not stored. Lane-level state is reconstructed offline (`signal.reconstruct`) or tracked live
  (`LaneSignalTracker`).
- **Sampling alignment:** samples at T ∈ {10, 20, …, 4200}. Because of the 70-s cycle, the samples only
  ever see phases {0, 3, 5}, with phase elapsed {10, 20, 30}, {5, 15, 25} and {2} respectively
  (computed read-only from `data/raw/lane_observations_all.csv`). **No yellow phase was ever sampled.**
- **Missing values:** only `mean_speed_mps` on empty lanes. Missing speed on an occupied lane is
  `invalid` (`quality.py:54-57`).
- **Collisions and teleports:** per-step `getCollisions`, `getStartingTeleportIDList` and
  `getEndingTeleportIDList`, cross-checked against `collisions.xml`. The flag windows
  [t−70 s, t+140 s] are an analysis assumption (`config/ut02_dataset.json → collision_policy`).
  Observed: 2 collisions (`high_seed42`, `high_seed43`) and teleports in `high_seed43` and
  `high_seed46`.
- **Lane and intersection association:** static, from the mapping file. The collision junction comes
  from the internal-lane prefix (`quality.junction_of_lane`).

**Existing observations versus additional measurements proposed for UT-04 (PROPOSED):**

| Needed by | Existing (UT-02 / live buffer) | Additional for UT-04 |
|---|---|---|
| Forecaster | queue, vehicle count, mean speed, arrivals, TLS state string per 1 s (live buffer) | — (contract fixed) |
| Policies | queue per lane, lane state and elapsed | current phase index, `getProgram`, `getSpentDuration` per step (TLS supervision) |
| Cooperation | neighbour's incoming-lane queue (measured by the neighbour) | message-borne shared-lane status; optional per-vehicle next edge (`vehicle.getRoute`/`getRouteIndex`) for turning shares (UNRESOLVED Q6) |
| Evaluation | tripinfo, summary, statistics, collisions (SUMO outputs) | per-epoch decision log, requested vs applied actions, forecast status, online forecast error, emergency stops |

---

## 5. Verified versus proposed versus unresolved evidence

| # | Claim | Status | Evidence |
|---|---|---|---|
| E1 | J1–J4 junction ID = TLS ID | VERIFIED | `urban.net.xml:297-366,404-451`; `collector.py:156-163` |
| E2 | 4 incoming single-lane approaches per TLS, 3 links each | VERIFIED | `intersection_lanes.json`; `urban.net.xml:404-451` |
| E3 | Identical 6-phase static program, 70-s cycle, offset 0 | VERIFIED | `traffic_lights.add.xml:3-34`; `tests/test_ut03_signal.py:22-24` |
| E4 | Only 2 green service phases (0, 3); permissive lefts | VERIFIED | same |
| E5 | `baseline_fixed` active in all UT-02 runs; net program `0` inactive | VERIFIED (empirical) | collector program check; 0 `invalid` statuses |
| E6 | Forecaster signal support = 14 pairs | VERIFIED | feature manifest; `deployment.py:48,88-89`; loaded in this session |
| E7 | Model hash, manifest hash, protocol hash match metadata | VERIFIED | §6.10 |
| E8 | Live buffer reproduces offline features exactly | VERIFIED by existing test, **not re-run here** (`@pytest.mark.sumo`) | `tests/test_ut03_signal.py:48-94` |
| E9 | Non-SUMO deployment and signal tests pass | VERIFIED in this session (16 passed, 1 SUMO test deselected) | `tests/test_ut03_final_test.py`, `tests/test_ut03_signal.py` |
| E10 | Official test MAE 0.8902 | VERIFIED | `results/ut03/final_test/comparisons.csv` (0.890169) |
| E11 | Saturated (≥38) MAE 5.0188, bias −4.9557, persistence 2.1814 | VERIFIED | `results/ut03/final_test/all_by_severity.csv` |
| E12 | Truncate-only, 10-s-grid decisions keep all sampled signal pairs in support | DERIVED | §8.2; needs SUMO replay |
| E13 | `setPhase` at TraCI time T makes the new phase active during [T, T+1) | UNRESOLVED (SUMO semantics, not verified in repo) | needed for E12 |
| E14 | Forecasts remain accurate under truncated greens | UNRESOLVED (never observed in training) | `metadata.json → limitations` |
| E15 | Agents, supervisor, messages, coordinator | PROPOSED | §7–§14 |
| E16 | Turning shares per movement | MISSING | — |

---

## 6. Verified UT-03 deployment contract

### 6.1 Import paths

The `src/` directory must be on `sys.path`. There is no installable package (§2.1).

```python
from queue_prediction.deployment import FrozenForecaster          # src/queue_prediction/deployment.py:23
from queue_prediction.features import LaneFeatureBuffer, intersection_batch, FeatureBuilder, FEATURE_SETS
from queue_prediction.signal import load_lane_links, load_program, LaneSignalTracker, lane_state
```

Importing `queue_prediction.data` inserts `PROJECT_ROOT/src` into `sys.path` and imports
`traffic_data.{datafiles,schema}` (`data.py:14-18`). `signal.py` reads
`config/intersection_lanes.json` and `config/traffic_lights.add.xml` relative to `PROJECT_ROOT`.

### 6.2 Callable signatures (VERIFIED)

| Symbol | Signature | Behaviour |
|---|---|---|
| `FrozenForecaster.__init__` | `(model_path, feature_manifest_path, model_sha256, feature_manifest_sha256)` | SHA-256 check of both files; manifest `primary` list must equal `features.FEATURE_SETS["primary"]` and have length 42; artifact must be `hist_gradient_boosting`/`primary` with identical ordered names; loads `supported_signal_pairs` (`deployment.py:31-50`) |
| `FrozenForecaster.from_package` | `(package_dir) -> FrozenForecaster` | reads `metadata.json`; requires `model_id == "hgb_primary"` (`:52-59`) |
| `predict_matrix` | `(matrix: DataFrame[42 ordered cols] or ndarray n×42) -> ndarray[n]` | schema/width/finite checks in `modeling.predict_artifact` (`modeling.py:118-130`); clip to ≥ 0; raises on non-finite or negative output (`deployment.py:61-65`) |
| `predict_rows` | `(anchor_rows: DataFrame) -> ndarray` | **offline** path: `FeatureBuilder("primary")`. Signal state is reconstructed from `tls_phase_index`/`phase_elapsed_s` **assuming `baseline_fixed` durations** (`features.py:66-82`, `signal.py:72-86`). **Invalid for adaptive-control logs** |
| `predict_buffers` | `(buffers: list[LaneFeatureBuffer] of length 4) -> None or (list[str] lane_ids sorted, ndarray[4])` | **live** path, see §6.4 (`deployment.py:71-90`) |
| `LaneFeatureBuffer.__init__` | `(lane_id, link_indices, feature_set="primary", begin_s=0.0)` | `features.py:130-138` |
| `.on_step` | `(traci_time, vehicle_ids, tls_state)` | must be called **every 1-s step**: counts entries and updates `LaneSignalTracker` (`:140-144`) |
| `.on_sample` | `(traci_time, halting, vehicles, mean_speed)` | every 10 s **after** `on_step` of the same T; stores `(T, q, n, v)` with v rounded to 4 d.p. or 13.89 if empty; latches arrivals and resets the counter (`:146-150`) |
| `.features` | `() -> ndarray[42] or None` | None if < 13 samples, any gap ≠ 10 s, or no signal observation (`:152-169`) |
| `intersection_batch` | `(buffers) -> None or (lane_ids, 4×42)` | sorts by `lane_id` (`:172-177`) |

### 6.3 Feature order (VERIFIED, `features.py:27-34`; manifest)

The order is `queue_lag_0..12` (13), then `vehicle_count_lag_0..12` (13), then `mean_speed_lag_0..12` (13),
then `arrivals_10s`, `lane_signal_green` (0/1) and `lane_signal_elapsed_s` (int s). That is 42 features.
Lag k means time t − 10k. These are excluded from the matrix: identifiers, `approach`, `approach_group`,
absolute times, target, quality columns, `tls_phase_index` and `phase_elapsed_s`.

### 6.4 Live four-lane prediction behaviour (VERIFIED, `deployment.py:71-90`)

`predict_buffers` runs these checks in order:

1. `len(buffers) != 4` → `ValueError("...exactly four incoming lanes")`.
2. Duplicate lane → `ValueError`.
3. Lane missing from `load_lane_links()` → `ValueError("unknown incoming lane")`.
4. Lanes from more than one intersection → `ValueError`.
5. `intersection_batch` returns None (cold start, gap, or no signal observed yet) → **return `None`**.
6. Any lane state not in {green, red}, i.e. yellow → `ValueError("unsupported lane signal state")`.
7. Any `(lane_signal_green, lane_signal_elapsed_s)` ∉ supported pairs →
   `ValueError("lane signal state/duration outside training support")`.
8. `predict_matrix`, which returns non-negative, unrounded, uncapped floats aligned with the returned
   **sorted** lane IDs.

The four-lane constraint is hard-coded. It matches this network (every TLS has exactly four incoming
lanes, VERIFIED) but would not support any other lane count.

### 6.5 Cold start, history and missing data

- Thirteen contiguous samples are required (t−120 … t). The first forecast is possible at T = 130 s. A
  gap invalidates the window until 13 new contiguous samples exist.
- `LaneSignalTracker` starts `censored = True` and counts elapsed time from `begin_s` until the first
  observed state change (`signal.py:89-106`). `features()` does **not** check `censored`. This is
  harmless at T ≥ 130 under the baseline, because every lane state changes within 37 s. **An agent
  restarted mid-run would produce wrong elapsed values until its first observed change.**
- Missing arrivals are not detected. If `on_step` is skipped, arrivals are silently undercounted. The
  coordinator must guarantee one `on_step` per lane per 1-s step.

### 6.6 Signal-state reconstruction and out-of-distribution detection

The only existing out-of-distribution (OOD) check is the lane signal-state support check:

```
S = {(red, 2), (red, 7), (red, 12), (red, 17), (red, 22), (red, 27), (red, 32), (red, 37),
     (green, 5), (green, 10), (green, 15), (green, 20), (green, 25), (green, 30)}
```

There is no check on feature magnitudes, saturation, quality flags or collision/teleport proximity. The
forecaster has no knowledge of the future signal plan. Its training labels were generated under the
fixed-time continuation, so the forecast means "the queue in 30 s if the fixed-time plan continues". It
is not action-conditioned.

### 6.7 Error handling

All contract violations raise `ValueError`. `features.UnexpectedMissingValue`, a subclass of
`ValueError`, is raised on the offline path. The interface doc
(`docs/ut03_ut04_forecasting_interface.md:63-73`) assigns fallback behaviour to UT-04 and says that
fallback is **not** model switching. In particular `hgb_no_signal` is not a validated fallback.

### 6.8 Accuracy limits relevant to control (VERIFIED, official test, `results/ut03/final_test/`)

| Population | n | HGB MAE | HGB bias | Persistence MAE |
|---|---|---|---|---|
| all | 25 920 | 0.8902 | — | 1.6632 |
| target 30–37 | 326 | 5.7466 | −4.8928 | 6.4939 |
| target ≥ 38 (saturated) | 419 | 5.0188 | −4.9557 | 2.1814 |
| lane red | 14 816 | 0.8425 | −0.1271 | 1.8572 |
| lane green | 11 104 | 0.9537 | −0.2116 | 1.4042 |

### 6.9 Latency (VERIFIED from the interface doc, recorded host)

Four-lane inference took 15.97 ms median, 23.75 ms p95 and 197.15 ms max. Batch construction took
0.15 ms median. With one forecast per intersection per 10 s, four sequential calls stay far below the
10-s epoch.

### 6.10 Artifact integrity (VERIFIED, read-only `sha256sum`)

| File | SHA-256 | Matches |
|---|---|---|
| `results/ut03/package/model.joblib` | `b12a3b1f…c318c83f` | `metadata.json`, `freeze_manifest.json`, `results/ut03/modeling/models/hgb_primary.joblib` |
| `results/ut03/package/feature_manifest.json` | `3b0acf28…08cad22` | `metadata.json`, `freeze_manifest.json`, `data_preparation/feature_manifest.json` |
| `docs/ut03_test_protocol_v1.0.md` | `88ac2c20…eae8ebaa` | `metadata.json → frozen_protocol_sha256` |
| `config/traffic_lights.add.xml`, `config/intersection_lanes.json`, `network/urban.net.xml` | `fe915d42…`, `99a5771f…`, `d2ca9195…` | `input_file_hashes` in `data/manifests/runs/*.json` |

`FrozenForecaster.from_package("results/ut03/package")` loaded successfully. It reports
`HistGradientBoostingRegressor`, candidate `hgb_2`, 77 408 training rows and 42 features.

---

## 7. Overall multi-agent architecture (PROPOSED)

```mermaid
flowchart TB
  subgraph SUMO["SUMO 1.28.0 (config/simulation.sumocfg, baseline_fixed)"]
    NET[(urban.net.xml + traffic_lights.add.xml)]
  end
  COORD["SimulationCoordinator<br/>sole TraCI owner, 1 s loop"]
  SUMO <-->|"TraCI: subscriptions (read)<br/>setPhase (write, approved only)"| COORD
  TOPO["TopologyRegistry<br/>(intersection_lanes.json + net, validated vs TraCI)"]
  BUS["MessageBus<br/>(synchronous, advisory)"]
  SAFE["SafetySupervisor<br/>(independent; final authority)"]
  LOG["ExperimentLogger"]
  EVAL["Evaluation (offline, separate)"]
  subgraph AGENTS["Intersection agents"]
    A1["Agent J1"]
    A2["Agent J2"]
    A3["Agent J3"]
    A4["Agent J4"]
  end
  FF["FrozenForecaster<br/>(results/ut03/package, unchanged)"]
  TOPO --> COORD
  TOPO --> AGENTS
  COORD -->|"LocalObservation (own 4 lanes + own TLS)"| AGENTS
  AGENTS <-->|"NeighborMessage"| BUS
  AGENTS -->|"ActionRequest"| SAFE
  SAFE -->|"ApprovedAction / veto"| COORD
  AGENTS -. "PredictionAdapter (read-only use)" .-> FF
  COORD --> LOG
  AGENTS --> LOG
  SAFE --> LOG
  LOG --> EVAL
```

Design principles:

1. **Decentralised decision, centralised I/O.** Each agent sees only its own four incoming lanes and its
   own TLS. One coordinator owns TraCI. This avoids several TraCI clients and keeps the command order
   deterministic.
2. **Requested ≠ applied.** Agents emit requests. Only the supervisor-approved subset becomes TraCI
   commands. The applied SUMO transition is observed on the next step and logged separately.
3. **The model is untouched.** The adapter calls only `predict_buffers` and treats every failure as a
   status, never as an exception that reaches the policy.

---

## 8. Internal intersection-agent design (PROPOSED)

```mermaid
flowchart LR
  OBS["LocalObservation (1 s)"] --> PER["Perception<br/>4 × LaneFeatureBuffer<br/>+ raw rolling history<br/>+ TLS state monitor"]
  PER --> PA["PredictionAdapter<br/>wraps predict_buffers<br/>status: OK / COLD_START /<br/>OUT_OF_SUPPORT / INVALID / SATURATED"]
  PER --> BEL["Belief state<br/>q, n, v, a, σ, e per lane;<br/>green group, green elapsed"]
  PA --> BEL
  INBOX["Inbox (NeighborMessage)"] --> BEL
  BEL --> POL["Policy (pluggable)<br/>FixedTime | Reactive |<br/>ForecastInformed | Cooperative"]
  POL --> REQ["ActionRequest {HOLD, SWITCH}"]
  BEL --> OUTBOX["Outbox (NeighborMessage)"]
  REQ --> SUP["→ SafetySupervisor (external)"]
```

### 8.1 Observation and action spaces

For agent i ∈ {J1, J2, J3, J4} with incoming lanes Lᵢ (|Lᵢ| = 4, VERIFIED) and groups
Lᵢ^NS and Lᵢ^EW (2 lanes each, VERIFIED), the local observation at epoch t is:

$$
o_i(t) = \Big(\{q_l(t), n_l(t), v_l(t), a_l(t), \sigma_l(t), e_l(t)\}_{l \in L_i},\; p_i(t),\; d_i(t),\; \hat{q}_i(t),\; s_i(t),\; \mathcal{M}_i(t)\Big)
$$

- q is the halting count, n the vehicle count, v the mean speed and a the arrivals in (t−10, t].
- σ ∈ {green, yellow, red} is the lane state and e is the lane-state elapsed time.
- p is the phase index ∈ {0, …, 5} and d = `getSpentDuration`.
- q̂ ∈ ℝ₊⁴ ∪ {∅} is the forecast and s the forecast status.
- 𝓜 is the set of received messages.

**Action space (PROPOSED):** 𝒜 = {HOLD, SWITCH}.

- HOLD sends no TraCI command, so `baseline_fixed` continues and ends the green after its programmed
  30 s.
- SWITCH is a request to end the current green service phase early. If approved, it is applied as
  `setPhase(tls, y(p))` with y(0) = 1 and y(3) = 4, which are the verified yellow indices.
- SUMO then runs the programmed yellow (3 s), all-red (2 s) and opposite green (30 s).

No other phase index, state string or duration is ever written. The agent never commands a green
directly.

### 8.2 Support-preservation result (DERIVED, must be verified in UT-04.2)

**Assumptions:**

- (A1) The sample instants are T ∈ 10ℕ (VERIFIED).
- (A2) The live lane-state elapsed time is e = T − s, where s is the switch time and the state at T was
  applied during [T−1, T) (`signal.py:89-106`, VERIFIED).
- (A3) Yellow lasts 3 s and all-red lasts 2 s (VERIFIED).
- (A4) A SWITCH approved at TraCI time T makes the yellow active from s = T (UNRESOLVED, E13).
- (A5) SWITCH is only issued at T ∈ 10ℕ, and HOLD lets the program end greens at start + 30.

**Claim.** For T ≥ 130 every sampled lane pair (σ, e) lies in S, and no lane is yellow at a sample
instant.

**Sketch.**

- Every green start is either a program boundary or T + 5 after a SWITCH at T. Under A3–A5 every switch
  instant is therefore ≡ 0 (mod 5).
- *Green lane:* the green starts at s_g ≡ 0 (mod 5), so e = T − s_g ≡ 0 (mod 5) with 1 ≤ e ≤ G ≤ 30.
  Hence e ∈ {5, …, 30}.
- *Red lane:* the red starts at the end of its yellow, s_r ≡ 3 (mod 5), so e ≡ 2 (mod 5). The red lasts
  2 + G_opp + 3 + 2 = G_opp + 7 ≤ 37. Hence e ∈ {2, …, 37}.
- *Yellow:* a lane is yellow at T only if T − s_y ∈ {1, 2, 3}, which is impossible because
  T − s_y ≡ 0 (mod 5). ∎

**Consequences.**

1. **Extending a green beyond 30 s breaks support at the green lane** (e = 35) **or at the opposing red
   lane** (e > 37). The forecaster would raise `ValueError` for the whole intersection. A policy that
   needs forecasts must therefore be truncate-only.
2. **Switching off the 5-s grid breaks support.** Decisions must be aligned with the 10-s samples, which
   is also when fresh forecasts exist.
3. **Membership in S is necessary but not sufficient.** Training never contained a green shorter than
   30 s, so a pair such as (green, 10) followed by an early yellow is a new dynamic (Risk R4).

### 8.3 Phase-transition model with agent requests (VERIFIED states; PROPOSED triggers)

```mermaid
stateDiagram-v2
  [*] --> P0_NS_green
  P0_NS_green --> P1_NS_yellow: program timeout 30 s
  P0_NS_green --> P1_NS_yellow: approved SWITCH (setPhase 1)
  P1_NS_yellow --> P2_all_red: 3 s (program)
  P2_all_red --> P3_EW_green: 2 s (program)
  P3_EW_green --> P4_EW_yellow: program timeout 30 s
  P3_EW_green --> P4_EW_yellow: approved SWITCH (setPhase 4)
  P4_EW_yellow --> P5_all_red: 3 s (program)
  P5_all_red --> P0_NS_green: 2 s (program)
```

---

## 9. Perception and observation contract (PROPOSED, built on VERIFIED calls)

Per 1-s step, the coordinator reads through subscriptions, as `collector.py:38-39,164-166` already does:

- for each of the 16 lanes: `LAST_STEP_VEHICLE_ID_LIST`, `LAST_STEP_VEHICLE_NUMBER`,
  `LAST_STEP_VEHICLE_HALTING_NUMBER`, `LAST_STEP_MEAN_SPEED`;
- for each TLS: `getRedYellowGreenState`, `TL_CURRENT_PHASE`, `TL_CURRENT_PROGRAM`,
  `getSpentDuration`;
- for the simulation: collisions, starting/ending teleports, emergency stops.

The coordinator then calls, for each agent i and each lane l ∈ Lᵢ:

```
buffer[l].on_step(T, vehicle_ids[l], tls_state[i])               # every step, in this order
if T % 10 == 0:
    buffer[l].on_sample(T, halting[l], vehicle_number[l], mean_speed[l])
```

This is exactly the call sequence of the verified equivalence test (`tests/test_ut03_signal.py:74-90`).
The `LocalObservation` dataclass (PROPOSED) carries the raw values plus quality flags:
`collision_near_i`, `teleport_active` and `program_ok`.

---

## 10. Frozen-prediction integration contract (PROPOSED adapter, VERIFIED target)

```python
class PredictionAdapter:                     # PROPOSED; wraps, never modifies, FrozenForecaster
    def __init__(self, forecaster, lane_ids, saturation_threshold):   # threshold: UNRESOLVED (§17)
        ...
    def forecast(self, buffers, t) -> Forecast:
        try:
            result = forecaster.predict_buffers(buffers)               # deployment.py:71
        except ValueError as exc:                                      # all contract violations
            return Forecast(t, status=classify(exc), values=None, reason=str(exc))
        if result is None:
            return Forecast(t, status="COLD_START", values=None)
        lane_ids, yhat = result                                        # sorted lane IDs
        values = dict(zip(lane_ids, yhat))                             # map by ID, never by position
        saturated = {l for l in lane_ids if buffers_by_id[l].samples[-1][1] >= saturation_threshold}
        return Forecast(t, status="SATURATED" if saturated else "OK", values=values,
                        saturated_lanes=saturated)
```

`classify` maps the verified messages: "outside training support" → `OUT_OF_SUPPORT`; "unsupported lane
signal state" → `YELLOW_AT_SAMPLE`; otherwise `INVALID_INPUT`.

**Contract rules:**

- Call it at most once per agent per 10-s epoch, after all `on_sample` calls of that T.
- Never call `predict_rows` or `FeatureBuilder` on adaptive-control data. Their signal reconstruction
  assumes `baseline_fixed` durations.
- For online accuracy monitoring, log (t, lane, q̂) and join it with q at t + 30 from the same run.

---

## 11. Reactive decision rule (PROPOSED)

Let g be the green group being served, h the other group, e_g the green elapsed time and
D_x(t) = Σ_{l ∈ Lᵢ^x} q_l(t). At each epoch t ∈ 10ℕ, t ≥ t_warm (UNRESOLVED; ≥ 130 recommended for
comparability):

$$
\text{SWITCH} \iff p \in \{0,3\} \;\wedge\; e_g \ge g_{\min} \;\wedge\; \Big[\big(D_g = 0 \wedge D_h > 0\big) \;\vee\; \big(D_h - D_g \ge \theta_R\big)\Big]
$$

Otherwise the rule returns HOLD, and the program still ends the green at 30 s. The rule needs no
forecast, so it is the control condition for measuring the added value of prediction. Here g_min ∈ 5ℕ
(UNRESOLVED) and θ_R ≥ 1 vehicle (UNRESOLVED, tuned only on non-evaluation seeds).

---

## 12. Prediction-aware decision rule (PROPOSED)

The per-lane anticipated pressure falls back to the measurement whenever the forecast is unavailable or
known to be biased:

$$
P_l(t) = \begin{cases}
\hat{q}_l(t{+}30) & s_i = \text{OK} \\
\max\big(q_l(t), \hat{q}_l(t{+}30)\big) & s_i = \text{SATURATED},\ l \text{ saturated} \\
q_l(t) & \text{otherwise (cold start, OOD, invalid)}
\end{cases}
$$

$$
C_x(t) = \sum_{l \in L_i^x} \big[(1-\lambda)\,q_l(t) + \lambda\,P_l(t)\big], \qquad \lambda \in [0,1]
$$

$$
\text{SWITCH} \iff p \in \{0,3\} \;\wedge\; e_g \ge g_{\min} \;\wedge\; C_h(t) - C_g(t) \ge \theta_F
$$

**Interpretation.** For the red group h, q̂ is the queue expected if h stays red until its fixed-time
turn, which measures *accumulating need*. For the green group g, q̂ is the residual queue expected under
continued green, which measures *unfinished service*. The rule uses the forecast as an exogenous
pressure signal, never as an evaluation of "what happens if I switch". The model cannot answer that
counterfactual (§6.6). Using persistence or max(q, q̂) at saturation is supported by E11. It is a
measurement substitution, not model switching. With λ = 0 the rule reduces exactly to the reactive rule.

---

## 13. Safety supervisor and fallback design (PROPOSED)

The supervisor is a separate module. It does not import any policy, it reads the TLS state from the
coordinator rather than from the agent, and its decision is final.

| Check | Condition for approving SWITCH | Basis |
|---|---|---|
| S1 action set | request ∈ {HOLD, SWITCH} | §8.1 |
| S2 phase | `getPhase(tls)` ∈ {0, 3} and `getRedYellowGreenState` equals `baseline_fixed[p].state` | VERIFIED program |
| S3 program | `getProgram(tls) == "baseline_fixed"` (never program `0`) | §3.5 |
| S4 minimum green | e_g ≥ g_min | UNRESOLVED value |
| S5 grid | T mod 10 == 0 and current phase start ≡ 0 (mod 5) | §8.2 |
| S6 single command | at most one command per TLS per step | determinism |
| S7 incident lock | no collision at this junction or teleport in the network within T_lock (UNRESOLVED) | `docs/ut02_known_limitations.md` |
| S8 mode | agent not in FALLBACK | below |

**Post-application verification.** At T + 1 the supervisor requires `getPhase == y(p)` and
`getRedYellowGreenState == baseline_fixed[y(p)].state`. If either fails, the agent is put in
`FALLBACK_FIXED` and the event is logged.

**Fallback modes:**

| Mode | Trigger | Behaviour |
|---|---|---|
| `ADAPTIVE` | normal | policy decides, supervisor filters |
| `REACTIVE_ONLY` | forecast status not OK or SATURATED | policy receives P_l = q_l, so prediction drops out |
| `FALLBACK_FIXED` | verification failure, incident lock, unexpected program, or any coordinator exception | always HOLD, so the TLS runs `baseline_fixed` unchanged |

---

## 14. Neighbour communication schema (PROPOSED)

Messages are advisory, carry facts and never commands, and are exchanged synchronously at each 10-s
epoch. Shared lanes come from §3.4.

```json
{
  "schema": "ut04.neighbor_message.v1",
  "sender": "J1",
  "receiver": "J2",
  "sim_time_s": 1230,
  "sender_mode": "ADAPTIVE",
  "downstream_lane": {
    "lane_id": "J2_to_J1_0",
    "queue": 7,
    "vehicle_count": 11,
    "observed_max_vehicles": 39,
    "forecast_q_t_plus_30": 9.4,
    "forecast_status": "OK",
    "lane_signal_state": "red",
    "lane_signal_elapsed_s": 17,
    "spillback": false
  },
  "upstream_release": {
    "target_lane_id": "J1_to_J2_0",
    "green_group": "NS",
    "feeding_links": [2, 6, 10],
    "feeding_links_green": [2, 6],
    "queued_on_feeding_lanes": 5,
    "green_remaining_upper_bound_s": 15
  }
}
```

- `downstream_lane` is the lane the receiver feeds, which is the sender's incoming lane.
- `upstream_release` describes the sender's outflow into the receiver's incoming lane. Its
  `feeding_links` come from §3.3 (for J1 → J2: N1 left = 2, J3_to_J1 right = 6, W1 straight = 10).
- `observed_max_vehicles` is the empirical maximum (§3.1), not a computed capacity.
- `green_remaining_upper_bound_s` is 30 − e_g under the truncate-only design, because the agent may end
  the green earlier.

**Validation rules:**

- The receiver checks the schema, the sender ∈ N(i), and `sim_time_s == t`.
- A stale or missing message is treated as absent, and the agent behaves as non-cooperative for that
  neighbour.
- Messages never bypass the supervisor.

---

## 15. Cooperative decision rule (PROPOSED)

Let M(l) be the three movements of lane l (§3.3), o(m) the outgoing lane of movement m, and I the set of
internal outgoing lanes. Then

$$
B_x(t) = \sum_{l \in L_i^x} \frac{1}{|M(l)|} \sum_{m \in M(l)} \mathbb{1}\big[o(m) \in I \wedge \text{spill}_{o(m)}(t)\big]
$$

$$
R_x(t) = \sum_{l \in L_i^x \cap \text{internal}} \text{release}_l(t)
$$

The two terms are:

- B_x (*downstream blocking*): the share of group x's movements that feed a spilled-back neighbour lane.
  Here spill_o is defined as q_o ≥ ρ · observed_max_o, with ρ UNRESOLVED.
- R_x (*expected platoon*): release_l is the upstream neighbour's `queued_on_feeding_lanes` when its
  feeding links are green, and 0 otherwise.

The group score and decision are

$$
K_x(t) = C_x(t) - \beta\,B_x(t) + \gamma\,R_x(t)
$$

$$
\text{SWITCH} \iff p \in \{0,3\} \;\wedge\; e_g \ge g_{\min} \;\wedge\; K_h(t) - K_g(t) \ge \theta_C
$$

The uniform weight 1/|M(l)| is an explicit assumption, because turning shares are MISSING (Q6). With
β = γ = 0 the rule reduces to the forecast-informed rule. The two terms are related to the up/down
pressure difference of max-pressure control, simplified to fit the truncate-only action space.

**Pseudocode, one agent at one epoch:**

```text
on_epoch(t):                                    # t % 10 == 0
    f   ← adapter.forecast(buffers, t)
    out ← build_messages(own lanes, f, phase)   # phase 1 of epoch: publish
    bus.publish(out)
    ---- barrier (all four agents published) ----
    in  ← bus.receive(self, t)                  # phase 2: decide
    req ← policy.decide(belief(o_i(t), f, in))  # HOLD | SWITCH
    return ActionRequest(self.id, t, req, rationale)
```

---

## 16. SUMO/TraCI interaction sequence (PROPOSED)

```mermaid
sequenceDiagram
  participant S as SUMO
  participant C as Coordinator
  participant A as Agents J1..J4
  participant B as MessageBus
  participant V as SafetySupervisor
  participant L as Logger
  loop every 1 s step
    C->>S: simulationStep()
    S-->>C: T, subscriptions (lanes, TLS), collisions, teleports
    C->>A: on_step(T, ids, tls_state) for 16 lanes
    alt T % 10 == 0
      C->>A: on_sample(T, q, n, v)
      A->>A: PredictionAdapter.forecast()
      A->>B: publish NeighborMessage
      B-->>A: deliver after barrier
      A->>V: ActionRequest (HOLD/SWITCH)
      V->>V: checks S1–S8
      V-->>C: approved commands
      C->>S: trafficlight.setPhase(tls, 1 or 4)
      C->>L: requests, approvals, vetoes, forecasts, messages
    end
    C->>V: post-check previous commands (T+1)
    C->>L: applied transitions (cause: AGENT_SWITCH | PROGRAM_TIMEOUT)
  end
```

Ordering guarantees:

- Agents are processed in sorted order J1 to J4.
- Messages are built from pre-decision observations only, so the result does not depend on processing
  order.
- Only the coordinator calls TraCI setters.

---

## 17. Proposed Python module organisation (PROPOSED)

The new package is `src/traffic_agents/`. Nothing in `src/queue_prediction/` or `src/traffic_data/` is
edited.

```
src/traffic_agents/
    __init__.py
    contracts.py           # dataclasses: LaneObservation, LocalObservation, Forecast, NeighborMessage,
                           #   ActionRequest, ApprovedAction, AppliedTransition, DecisionRecord
    topology.py            # loads intersection_lanes.json + urban.net.xml (sumolib); movement table §3.3;
                           #   neighbour map §3.4; validates against TraCI at start (read-only)
    perception.py          # owns 4 LaneFeatureBuffer + raw history per agent
    prediction_adapter.py  # §10
    policies/
        base.py            # Policy protocol: decide(belief) -> HOLD | SWITCH
        fixed_time.py      # always HOLD (must reproduce baseline exactly)
        reactive.py        # §11
        forecast.py        # §12
        cooperative.py     # §15
    messaging.py           # synchronous MessageBus, schema validation
    safety.py              # SafetySupervisor §13 (no policy imports)
    agent.py               # IntersectionAgent
    coordinator.py         # SimulationCoordinator (sole TraCI user)
    logging.py             # ExperimentLogger (JSONL/CSV, hashes)
scripts/ut04_run_controller.py, scripts/ut04_evaluate.py
tests/test_ut04_*.py
config/ut04_controllers.json  # symbolic parameters once approved
```

---

## 18. Future controller comparison methodology (PROPOSED)

**Controllers (2×2 factorial plus baseline):**

| ID | Forecast | Messages |
|---|---|---|
| C0 fixed-time (agents always HOLD) | — | — |
| C1 reactive | no | no |
| C2 forecast-informed | yes | no |
| C3 cooperative-reactive | no | yes |
| C4 cooperative-forecast | yes | yes |

**Pre-registration.** A UT-04 protocol document is frozen and hashed before any evaluation run, in the
same way as `docs/ut03_test_protocol_v1.0.md`. It fixes the parameters, seeds, metrics and analysis.

**Sanity gate.** Under C0, tripinfo and summary normalised hashes must equal those of an uncontrolled run
with the same seed. This shows the agent framework itself is transparent.

**Seeds.**

- Seeds 42–46 belong to the UT-02 dataset. Their demand realisations were used to train and test the
  forecaster.
- Controller evaluation should use **fresh seeds** with routes generated by the unchanged
  `demand/generate_routes.py`. The seed list is UNRESOLVED (Q4).
- Parameters are tuned on a disjoint tuning seed set.
- Every controller sees identical route files per seed (common random numbers), which allows paired
  analysis.

**Metrics:**

| Category | Metrics |
|---|---|
| Efficiency | mean and p95 travel time, time loss and waiting time (tripinfo), throughput, mean and p95 halting per lane |
| Congestion | samples with q ≥ observed max − 1, i.e. spillback |
| Safety | collisions, teleports, emergency stops, number of yellow onsets per hour (exposure) |
| Control | requests, approvals, vetoes by reason, applied transitions by cause |
| Prediction health | share of epochs with OK forecasts, OOD count, online MAE vs persistence by signal state and saturation |

**Analysis.** Paired per-seed differences against C0, with bootstrap confidence intervals, reported per
scenario. Factorial contrasts (C2 − C1, C3 − C1, C4 − C2) separate the value of prediction from the value
of communication.

---

## 19. Technical risks and limitations

| ID | Risk | Severity | Mitigation (PROPOSED) |
|---|---|---|---|
| R1 | Out-of-support signal pairs make the forecaster unavailable | High | truncate-only, 10-s grid, S5; log OOD count |
| R2 | Forecast is conditioned on fixed-time continuation, not on the action | High | use only as pressure signal; λ ablation; online error monitoring |
| R3 | Severe underprediction at q ≥ 30 (bias ≈ −4.9) | High | saturation guard max(q, q̂); report by severity |
| R4 | Truncated greens are new dynamics even inside S | Medium–High | online MAE by (σ, e); compare with persistence |
| R5 | More yellow onsets increase exposure of permissive left-turners (both collisions were on left-turn internal lanes) | High (safety) | g_min; incident lock; count yellow onsets; report collisions per controller |
| R6 | High-demand gridlock and teleports | Medium | report flagged populations separately; S7 |
| R7 | Cold start (T < 130 s) and history gaps | Low | HOLD until warm; buffers never reset mid-run |
| R8 | `LaneSignalTracker` censoring not exposed | Medium on restart | never restart agents mid-run; adapter checks `tracker.censored` |
| R9 | Offline `FeatureBuilder` assumes `baseline_fixed` durations | Medium | prohibit `predict_rows` on UT-04 logs |
| R10 | Four-lane interface is hard-coded | Low here | topology check at start |
| R11 | `setPhase` timing semantics unverified (E13) | High (R1 depends on it) | first UT-04.2 checkpoint test |
| R12 | Missed `on_step` undercounts arrivals silently | Medium | coordinator asserts one call per lane per step |
| R13 | Few seeds lead to wide confidence intervals | Medium | power analysis before choosing seed count |
| R14 | No packaging; no version control | Low–Medium | `sys.path` convention; hash manifests |
| R15 | Truncate-only cannot give a heavy group more than 30 s of green | Design limitation | accepted trade-off for forecaster validity (Q1) |

---

## 20. Unresolved questions

| ID | Question | Recommendation |
|---|---|---|
| Q1 | Action space: truncate-only (forecaster stays in support) or also allow extension (reactive only)? | Truncate-only for every controller, for a fair comparison |
| Q2 | g_min value from {5, 10, 15, …} s | Approve explicitly with a safety rationale |
| Q3 | Decision epochs every 10 s (at samples) or every 5 s | Every 10 s, at fresh forecasts |
| Q4 | Evaluation seeds and tuning seeds | Fresh, disjoint, pre-registered |
| Q5 | Message delivery: same epoch or one-epoch delay | Same-epoch synchronous, with delay as a robustness variant |
| Q6 | May the coordinator read per-vehicle routes to estimate turning shares? | Not in the first version; uniform 1/3 |
| Q7 | T_lock, ρ, θ_R, θ_F, θ_C, λ, β, γ values | Tune only on tuning seeds |
| Q8 | Does `setPhase` at T apply from [T, T+1)? | Verify in an isolated scratch SUMO run (UT-04.2) |
| Q9 | Should a packaging file (`pyproject.toml`) be added? | Optional; outside UT-04.1 |
| Q10 | Re-run the SUMO-marked equivalence test before UT-04.2? | Yes, read-only |

---

## 21. UT-04.1 approval checklist

- [ ] Inventory and MISSING items (§2) accepted.
- [ ] Topology, link and movement tables (§3.3–3.4) accepted as the UT-04 ground truth.
- [ ] Phase indices 0–5 and the yellow mapping y(0) = 1, y(3) = 4 accepted.
- [ ] Deployment contract (§6) accepted, unchanged.
- [ ] Support-preservation result (§8.2) accepted as a hypothesis to verify first.
- [ ] Action space {HOLD, SWITCH}, truncate-only (Q1).
- [ ] Safety checks S1–S8 and fallback modes accepted.
- [ ] Message schema v1 accepted.
- [ ] Module layout (§17) accepted; no edits to `queue_prediction`/`traffic_data`.
- [ ] Comparison methodology and pre-registration requirement accepted.
- [ ] Decisions on Q1–Q10 recorded.

---

## 22. First implementation checkpoint (proposed for UT-04.2, after approval)

**Checkpoint 4.2-A: read-only foundations and shadow forecasting.**

1. `contracts.py`, `topology.py` and tests: reproduce §3.3–3.4 from the net and mapping, with a TraCI
   start-up cross-check.
2. `perception.py` and `prediction_adapter.py` in **shadow mode** under `baseline_fixed`, with no
   commands. Criteria:
   - forecast status is OK at every epoch with T ≥ 130 in clean periods;
   - adapter forecasts on a replayed UT-02 run equal `predict_buffers` exactly.
3. Run the existing `@pytest.mark.sumo` equivalence test.
4. An isolated scratch-directory SUMO probe of `setPhase` timing semantics (Q8), writing nothing to
   `data/` or `results/`.
5. Sanity gate: an all-HOLD coordinator reproduces the uncontrolled baseline hashes.

Signal-changing policies are not started until 4.2-A is accepted.

---

### Audit integrity note

All accepted files were only read. SHA-256 hashes of all 577 project files were taken before writing this
report and compared afterwards. The only new files are under `docs/ut04/`.
