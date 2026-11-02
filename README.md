# Intelligent Multi-Agent Urban Traffic Management — UT-01 SUMO Environment

University project building a multi-agent traffic-light control system on top of the
[Eclipse SUMO](https://eclipse.dev/sumo/) microscopic traffic simulator.
This repository currently contains **UT-01 (Phase 1: SUMO Environment)** of the
Urban Traffic Master Plan v1.0: a reproducible 2×2 urban grid, fixed-time baseline
signals, four traffic-demand scenarios, a scenario runner and automated validation.

> **Status: functionally complete, with a known high-demand safety limitation.**
> The `high` scenario contains one reproducible junction collision (t = 3546 s, J4).
> It is documented, not fixed; see [Known limitations](#14-known-limitations) and
> [`docs/UT-01_Completion_Report.md`](docs/UT-01_Completion_Report.md).

## 1. Project overview

The long-term goal is to predict short-term queue lengths at signalized intersections
and let intersection agents use those predictions. UT-01 provides the simulation
environment those later phases depend on. It does not contain any prediction models,
agents or adaptive control.

## 2. UT-01 scope and objectives

- Build a small, fully reproducible signalized road network.
- Provide a fixed-time baseline signal program (`baseline_fixed`) whose phase states are
  statically checked against the junction conflict data.
- Generate four configurable demand scenarios (low, medium, high, asymmetric).
- Run scenarios, collect metrics (throughput, delay, stopped-vehicle queues, safety).
- Validate structure, signals, routes, runs and reproducibility automatically.
- Confirm that the data UT-02 needs can be read through TraCI.

## 3. Network architecture

```text
       N1                 N2
       |                  |
W1 --- J1 -------------- J2 --- E1
       |                  |
W2 --- J3 -------------- J4 --- E2
       |                  |
       S1                 S2
```

- 4 signalized intersections J1–J4, 8 boundary nodes, 300 m spacing.
- 12 two-way roads = 24 directed edges `<from>_to_<to>`, one lane per direction (24 lanes).
- Speed limit 13.89 m/s (50 km/h), right-hand traffic, no U-turns.
- 48 controlled turning movements (left, straight, right on every approach).
- Signals: static program `baseline_fixed`, identical at J1–J4, 70 s cycle:
  NS green 30 s → NS yellow 3 s → all-red 2 s → EW green 30 s → EW yellow 3 s → all-red 2 s.
  Left turns are permissive (`g`) and yield to opposing traffic.

Details: [`docs/network_technical_summary.md`](docs/network_technical_summary.md).

## 4. Installation prerequisites

1. Eclipse SUMO **1.28.0** (provides `sumo`, `netconvert`, `sumolib`, `traci`).
2. Python **3.10+** (tested with 3.12.12).
3. Make `sumo`/`netconvert` available on `PATH` and set `SUMO_HOME` to the SUMO
   installation directory. Either add `%SUMO_HOME%\tools` to `PYTHONPATH` (tested setup)
   or `pip install -r requirements.txt` (sumolib/traci 1.28.0).

Check:

```powershell
sumo --version
python -c "import sumolib, traci; print('ok')"
```

## 5. Versions

| Component | Version used |
|---|---|
| SUMO / netconvert | 1.28.0 |
| Python | 3.12.12 |
| sumolib / traci | 1.28.0 (bundled with SUMO) |
| Other Python packages | none (standard library only) |

## 6. Project structure

```text
urban-traffic/
├── network/                  # Network sources and compiled network
│   ├── nodes.nod.xml  edges.edg.xml  connections.con.xml   (generated sources)
│   └── urban.net.xml                                          (netconvert output)
├── config/
│   ├── traffic_lights.add.xml     # baseline_fixed programs for J1–J4
│   ├── simulation.sumocfg         # base SUMO configuration (net, signals, timing, safety)
│   └── intersection_lanes.json    # intersection → regular incoming lane mapping (for UT-02)
├── demand/
│   ├── generate_routes.py         # deterministic Poisson route generator
│   └── scenarios/{low,medium,high,asymmetric}.json
├── routes/                        # generated route files (*.rou.xml)
├── scripts/
│   ├── build_network.py           validate_network.py
│   ├── generate_traffic_lights.py validate_traffic_lights.py
│   ├── smoke_test.py              # small vehicle test of network + signals
│   ├── run_simulation.py          # scenario runner and metrics
│   ├── validate_routes.py         validate_scenarios.py
│   ├── check_traci_readiness.py   # read-only TraCI access check for UT-02
│   └── write_manifest.py          # docs/reproducibility_manifest.json
├── results/
│   ├── smoke_test/                # Step 2.5 evidence
│   ├── scenarios/<scenario>/seed_<seed>[_repeat]/   # one directory per run
│   ├── scenario_comparison.csv/.json
│   └── traci_readiness.json
└── docs/                          # reports, technical summary, manifest
```

## 7. Network generation

```powershell
python scripts/build_network.py      # writes network/*.xml and compiles network/urban.net.xml
```

Rebuilding only changes the timestamp comment in `urban.net.xml`.

## 8. Traffic-light generation

```powershell
python scripts/generate_traffic_lights.py   # writes config/traffic_lights.add.xml
```

State strings are derived from the network's actual link indices and right-of-way data.

## 9. Scenario (route) generation

```powershell
python demand/generate_routes.py --all                       # routes/<scenario>.rou.xml, seed from JSON (42)
python demand/generate_routes.py --scenario medium --seed 123 # routes/medium_seed123.rou.xml
```

Edit `demand/scenarios/<name>.json` to change rate, entry weights, period, seed or horizon.

## 10. Simulation

```powershell
python scripts/run_simulation.py --scenario low --seed 42
python scripts/run_simulation.py --all --seed 42
python scripts/run_simulation.py --all --seed 42 --run-id repeat   # separate output directory
python scripts/smoke_test.py                                        # Step 2.5 vehicle smoke test
```

The runner regenerates the scenario's route file (byte-identical for the same seed), runs
SUMO with `config/simulation.sumocfg`, observes it with read-only TraCI and writes all
outputs of a run to its own directory. A previous failed run is kept as `..._failed_<n>`.

## 11. Validation

```powershell
python scripts/validate_network.py          # 48 checks
python scripts/validate_traffic_lights.py   # 134 checks + 5 UNVERIFIED items
python scripts/validate_routes.py           # 108 checks
python scripts/validate_scenarios.py        # needs the runs above; exits 1 (known collision)
python scripts/check_traci_readiness.py     # 13 checks
python scripts/write_manifest.py
```

`validate_scenarios.py` is **expected to exit with status 1**: it reports the known
high-demand collision as 2 FAIL checks (seed_42 and its repeat) and one UNVERIFIED root
cause. It also writes `results/scenario_comparison.*` and
`docs/step3_validation_report.md`.

## 12. Output locations

| Output | Location |
|---|---|
| Per-run SUMO outputs (tripinfo, summary, statistics, collisions, log) | `results/scenarios/<scenario>/seed_<seed>[_<run-id>]/` |
| Per-run metrics and run metadata | `.../metrics.json`, `.../run_metadata.json` |
| Stopped-vehicle time series (per intersection, NS/EW) | `.../queue_timeseries.csv` |
| Collision trace (high scenario) | `results/scenarios/high/seed_42/collision_1_trace.csv` |
| Scenario comparison | `results/scenario_comparison.csv`, `results/scenario_comparison.json` |
| Reports | `docs/step3_validation_report.md`, `docs/UT-01_Completion_Report.md` |
| Reproducibility manifest | `docs/reproducibility_manifest.json` |

## 13. Reproducibility

- One seed drives both route generation (Python `random.Random(seed)`) and SUMO (`--seed`);
  the default is 42.
- The same seed, network and configuration produce byte-identical route files and identical
  normalized SUMO outputs. Normalization removes XML comments, the wall-clock
  `<performance>` element and per-step `duration` attributes.
- Every scenario was run twice; `validate_scenarios.py` compares the runs. A full rebuild from
  source (network → signals → routes → runs) reproduced all stored metrics.
- `docs/reproducibility_manifest.json` lists versions, file hashes, seeds and settings.

## 14. Known limitations

- **One reproducible collision in `high` (seed 42, t = 3546 s, J4).** A permissive left-turner
  stayed inside the junction beyond its green and clearance interval and collided with a
  left-turner of the next phase. The root cause of the in-junction stall is **unverified**
  (exit-lane spill-back was ruled out). This is a documented open safety failure, not a safe outcome.
- The yellow (3 s) and all-red (2 s) times are not universally safety-validated.
- Permissive left turns share the single lane with through traffic and can block it; SUMO's
  gap acceptance for them is conservative.
- Passenger cars only; SUMO default driver model; no pedestrians.
- Fixed shortest-path (minimum-hop) routes; no rerouting.
- One demand realisation per scenario (plus one seed-variation run).
- No adaptive signal control and no agents or communication (later phases).

## 15. Preparation for UT-02

- Network `network/urban.net.xml`; signals `config/traffic_lights.add.xml` (`baseline_fixed`);
  base config `config/simulation.sumocfg`; scenarios `demand/scenarios/*.json`; routes `routes/*.rou.xml`.
- Intersection → incoming-lane mapping: `config/intersection_lanes.json` (16 regular lanes, 4 per
  intersection, internal lanes excluded).
- Provisional stopped-vehicle definition: speed < 0.1 m/s on a regular incoming lane of a
  controlled intersection; unit = vehicles (not metres). **To be confirmed in UT-02.**
- `scripts/check_traci_readiness.py` shows that TLS IDs, phases, states, lane vehicle and
  halting counts, speeds and time are readable through TraCI.
- Collision-affected intervals of the `high` scenario must be identifiable and flagged in any
  dataset built from it.
