# UT-01 Completion Report

## 1. Project and Phase

- **Project:** Intelligent Multi-Agent Urban Traffic Management
- **Phase:** UT-01 — SUMO Environment
- **Plan:** Urban Traffic Master Plan v1.0
- **Environment:** Windows 11, Python 3.12.12, Eclipse SUMO 1.28.0 (sumolib/traci 1.28.0)

## 2. Overall Status

**FUNCTIONALLY COMPLETE — KNOWN HIGH-DEMAND SAFETY LIMITATION**

The environment builds, runs and reproduces all four scenarios, and every structural, signal,
route, reproducibility and TraCI check passes. It is **not** fully safety-validated:
- The `high` scenario contains one reproducible junction collision whose root cause is unverified.
- Yellow and all-red adequacy is not universally validated.

## 3. Completed Checklist

| Item | Status | Evidence / remarks |
|---|---|---|
| Network design | Complete | 2×2 grid, 4 signals, 8 boundary nodes, 300 m spacing |
| Network implementation | Complete | `network/urban.net.xml` via netconvert; 48/48 checks |
| Traffic-light configuration | Complete (static) | `baseline_fixed`, 70 s cycle; 134 PASS, 5 UNVERIFIED (behavioural items) |
| Traffic-demand scenarios | Complete | 4 JSON configs, 4 valid route files; 108/108 route checks |
| Modular project organization | Complete | Separate generation / execution / validation scripts, project-relative `pathlib` paths, README commands verified |
| Simulation execution | Complete | 9 runs (4 scenarios × 2 + seed 123), all exit code 0, all vehicles arrived by 4200 s |
| Structural validation | Complete | Network, signals, routes, outputs, count reconciliation |
| Reproducibility validation | Complete | Repeat runs identical; full rebuild from source reproduced all artifacts and metrics |
| TraCI readiness | Complete (read-only access) | 13/13 checks; lane mapping `config/intersection_lanes.json` |
| Vehicle-level safety validation | **Partially complete / unresolved** | 0 collisions in smoke test, low, medium, asymmetric, medium seed 123; **1 collision in high**; root cause unverified; clearance timing not universally validated |

## 4. Files Created

| Path | Purpose |
|---|---|
| `network/nodes.nod.xml`, `edges.edg.xml`, `connections.con.xml` | Generated plain-XML network sources |
| `network/urban.net.xml` | Compiled SUMO network |
| `config/traffic_lights.add.xml` | `baseline_fixed` signal programs for J1–J4 |
| `config/simulation.sumocfg` | Base SUMO configuration (net, signals, 1 s step, 4200 s horizon, seed 42, collision settings) |
| `config/intersection_lanes.json` | Intersection → regular incoming lane mapping for UT-02 |
| `demand/scenarios/{low,medium,high,asymmetric}.json` | Scenario parameters |
| `demand/generate_routes.py` | Deterministic Poisson route generator |
| `routes/{low,medium,high,asymmetric}.rou.xml` | Seed-42 scenario routes |
| `routes/medium_seed123.rou.xml`, `routes/smoke_test.rou.xml` | Seed-variation routes; smoke-test routes |
| `scripts/build_network.py`, `validate_network.py` | Network build and structural validation |
| `scripts/generate_traffic_lights.py`, `validate_traffic_lights.py` | Signal generation and safety/timing validation |
| `scripts/smoke_test.py` | Small vehicle test of network and signals |
| `scripts/run_simulation.py` | Scenario runner, metrics, read-only TraCI queue observation |
| `scripts/validate_routes.py`, `validate_scenarios.py` | Route and run validation, comparison and Step 3 report |
| `scripts/check_traci_readiness.py` | Read-only TraCI access check, lane-mapping verification |
| `scripts/write_manifest.py` | Reproducibility manifest generator |
| `results/smoke_test/`, `results/scenarios/…`, `results/scenario_comparison.{csv,json}`, `results/traci_readiness.json` | Experiment evidence and metrics |
| `docs/step3_validation_report.md`, `network_technical_summary.md`, `reproducibility_manifest.json`, this report | Documentation |
| `README.md`, `requirements.txt` | Usage guide; dependency constraints |

`results/scenarios/low/seed_42_failed_1/` is kept on purpose as failed-run evidence: a malformed
config comment from early Step 3, which was fixed.

## 5. Architecture Decisions

- **2×2 grid:** the smallest network in which every intersection has signalized neighbours, so
  neighbour interaction is possible later. It also simulates fast and is easy to inspect.
- **Four independently identifiable signals:** one traffic light per junction (J1–J4) maps to one
  future agent per intersection.
- **One lane per direction:** a well-defined queue per approach and a small state space. The cost
  is that left-turners block the shared lane.
- **Fixed-time baseline:** a deterministic, transparent `baseline_fixed` program (identical, offset 0)
  serves as the reference for later adaptive control.
- **Four configurable scenarios:** low, medium, high and asymmetric (75 % East–West entries),
  defined in JSON. Poisson arrivals, 3600 s demand, 4200 s fixed horizon.
- **Reproducible random seeds:** one seed (default 42) drives route generation and SUMO. Route
  files are byte-identical for the same inputs.
- **Modular Python/SUMO implementation:** generation, execution and validation are separate
  scripts that can be rerun independently. TraCI is used read-only.

## 6. Tests and Results

| Test (command) | PASS | FAIL | UNVERIFIED | Result |
|---|---:|---:|---:|---|
| Network validation (`validate_network.py`) | 48 | 0 | 0 | exit 0 |
| Traffic-light validation (`validate_traffic_lights.py`) | 134 | 0 | 5 | exit 0; UNVERIFIED items are behavioural (vehicle yielding, collision-freedom under traffic, clearance adequacy, left-turn capacity, pedestrians/coordination) |
| Smoke test (`smoke_test.py`, Step 2.5) | 24 | 0 | 2 | 120/120 vehicles arrived, all 48 movements driven, 0 collisions / emergency braking / teleports; UNVERIFIED: permissive waits without a reported foe, general clearance-timing adequacy |
| Route validation (`validate_routes.py`) | 108 | 0 | 0 | exit 0; byte-identical regeneration |
| Scenario validation (`validate_scenarios.py`) | 163 | **2** | 1 | exit 1 (expected): FAIL = high collision in seed_42 and seed_42_repeat; UNVERIFIED = root cause of the in-junction stall |
| TraCI readiness (`check_traci_readiness.py`) | 13 | 0 | 0 | exit 0 |
| **Total** | **490** | **2** | **8** | |

**Known failing checks (expected, open):**
- `run/high/seed_42: No collisions` — junction collision at t = 3546 s in J4, `high_02180` × `high_02049`, lane `:J4_15_0`.
- `run/high/seed_42_repeat: No collisions` — the same collision, reproduced.

**Scenario reproducibility:**
- For all four scenarios, a repeat run with seed 42 gave an identical route file, identical
  normalized `tripinfo`/`summary`/`statistics`/`collisions` outputs, an identical queue time
  series and identical metrics.
- Seed 123 (medium) generated different, valid demand: 1190 vs 1152 vehicles.

**Final integration checks (Step 5):**
- **Rebuild from source in an isolated copy of the project:** ran `build_network.py` →
  `generate_traffic_lights.py` → `generate_routes.py --all` (and seed 123) →
  `run_simulation.py --all --seed 42` → `smoke_test.py`, all with exit 0.
  - Network sources, signal file and all 6 route files were byte-identical.
  - `urban.net.xml` was identical apart from netconvert's timestamp comment.
  - All 4 scenario `metrics.json` files and the smoke-test metrics were identical.
- **Validators run in place:** all 151 existing project files were byte-identical afterwards, so no
  evidence was overwritten.
- **Metrics and per-intersection queues readable:** `queue_timeseries.csv` (columns J1–J4, NS, EW)
  and `metrics.json` (per-intersection and per-lane queues) were read successfully for every run.

## 7. Scenario Comparison

Seed 42, values checked against `results/scenarios/<scenario>/seed_42/metrics.json` (all match).

| Scenario | Vehicles | Mean waiting (s) | Mean stopped | Collisions |
|---|---:|---:|---:|---:|
| Low | 384 | 16.2 | 1.7 | 0 |
| Medium | 1152 | 24.9 | 7.4 | 0 |
| High | 2417 | 150.5 | 88.4 | 1 |
| Asymmetric | 1152 | 26.5 | 7.9 | 0 |

How the columns are defined:
- **Vehicles** = generated = inserted = arrived (no vehicles remained at 4200 s).
- **Mean stopped** = mean number of stopped vehicles on the 16 incoming lanes over [0, 3600) s.

Additional measured values:

| Scenario | Mean trip duration (s) | Mean time loss (s) | Max stopped |
|---|---:|---:|---:|
| Low | 96.9 | 27.9 | 13 |
| Medium | 109.9 | 40.5 | 23 |
| High | 297.2 | 227.7 | 198 |
| Asymmetric | 112.0 | 42.6 | 27 |

The scenarios are measurably distinct:
- Waiting time, trip duration and stopped vehicles all increase from low to medium to high.
- Asymmetric holds 78.6 % of its stopped vehicles on East–West approaches, against 55.4 % in medium.

These are single-seed results; the medium vs asymmetric difference in particular needs more seeds
before it can be treated as significant.

## 8. Known Limitations

1. **One reproducible high-demand collision.** It occurs in `high`, seed 42, at t = 3546 s at J4.
   - A permissive left-turner (`high_02049`, NS) stayed inside J4 17 s after its green ended, beyond
     the 3 s yellow and 2 s all-red.
   - It then moved at the same time as an EW left-turner (`high_02180`). SUMO's junction
     right-of-way gives no priority between these never-co-green movements.
   - Evidence: `results/scenarios/high/seed_42/collision_1_trace.csv`.
   - This is an accepted, documented limitation for closing UT-01. **It is not a safe outcome.**
2. **Unverified root cause.** Two opposing through vehicles stalled inside J4 for about 20 s while
   their exit lane was far from full (at most 5 of about 38 vehicles), so exit spill-back is ruled
   out. The SUMO-internal reason is unverified.
3. **Yellow (3 s) and all-red (2 s) timing is not universally safety-validated.** It was checked
   statically and with a single small smoke test.
4. **Single-lane left-turn blocking.** Permissive left-turners share the lane with through traffic,
   and SUMO's gap acceptance for them is conservative (20+ s waits observed).
5. **Passenger cars only**, with the SUMO default driver model.
6. **Shortest-path routing:** fixed minimum-hop routes, no rerouting.
7. **Limited random-seed coverage:** one realisation per scenario, plus one seed-variation run.
8. **No pedestrians.**
9. **No adaptive traffic-light control.**
10. **No agent communication.**

## 9. UT-02 Handoff Requirements

| Item | Value |
|---|---|
| Simulation network | `network/urban.net.xml` |
| Signal configuration | `config/traffic_lights.add.xml`, program `baseline_fixed` (static, 70 s cycle) |
| Base SUMO config | `config/simulation.sumocfg` (add `-r <route file>` and output paths) |
| Scenario configurations | `demand/scenarios/{low,medium,high,asymmetric}.json` |
| Route files | `routes/{low,medium,high,asymmetric}.rou.xml` (seed 42); `routes/medium_seed123.rou.xml` |
| Route generation | `python demand/generate_routes.py --scenario <name> --seed <seed>` |
| TraCI traffic-light IDs | `J1`, `J2`, `J3`, `J4` (12 controlled links each, phases 0–5) |
| Incoming lane mapping | `config/intersection_lanes.json`. Regular lanes only, 4 per intersection: J1 {`N1_to_J1_0`, `J2_to_J1_0`, `J3_to_J1_0`, `W1_to_J1_0`}; J2 {`N2_to_J2_0`, `E1_to_J2_0`, `J4_to_J2_0`, `J1_to_J2_0`}; J3 {`J1_to_J3_0`, `J4_to_J3_0`, `S1_to_J3_0`, `W2_to_J3_0`}; J4 {`J2_to_J4_0`, `E2_to_J4_0`, `S2_to_J4_0`, `J3_to_J4_0`} |
| Verified TraCI reads | `trafficlight.getIDList/getControlledLanes/getPhase/getRedYellowGreenState/getProgram`, `lane.getLastStepVehicleNumber/getLastStepHaltingNumber/getLastStepVehicleIDs`, `vehicle.getSpeed`, `simulation.getTime` |
| Provisional stopped-vehicle definition | Vehicle travelling below 0.1 m/s on a regular incoming lane of a controlled intersection; unit = vehicles, not metres. Equals SUMO's lane halting count (verified). **Must be formally confirmed in UT-02.** |
| Random seeds | Primary 42 (routes and SUMO); 123 used for seed variation |
| Existing queue outputs | `results/scenarios/<scenario>/seed_42/queue_timeseries.csv` (1 s, per intersection and NS/EW); per-lane means and maxima in `metrics.json` |
| Reproducibility data | `docs/reproducibility_manifest.json` |
| Outstanding limitations | Section 8 (in particular the open `high` collision) |

**Locked prediction specifications (unchanged):**

| Parameter | Value |
|---|---|
| Target | Future stopped-vehicle queue count |
| Forecast horizon | 30 seconds |
| Observation window | 120 seconds |
| Sampling interval | 10 seconds |
| Training data | SUMO-generated |
| Models | Persistence, Random Forest, Gradient Boosting |

## 10. Recommended Next Phase

UT-02 should implement the controlled data-collection pipeline and dataset validation, using the
TraCI identifiers, the lane mapping and the provisional queue definition above (formally confirmed
at the start of UT-02).

**Collision-affected simulation intervals must be identifiable and flagged in later datasets.**
- At minimum, flag every observation window that overlaps the `high` seed-42 collision at t = 3546 s
  at J4.
- Any new collision found in further runs must be flagged the same way.
- High-demand data must not be assumed automatically safe or valid for model evaluation.
