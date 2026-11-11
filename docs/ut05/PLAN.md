# UT-05 Execution Plan — Extended Scenarios

Goal: `notebooks/UT05_Extended_Scenarios.ipynb`, same style as UT-04 (code in `src/`, notebook only runs
and displays; written by `scripts/write_ut05_notebook.py`, executed with nbconvert). New code in
`src/ut05/`, entry points `scripts/run_ut05_*.py`, results in `results/ut05/`.
**No UT-01..UT-04 file is edited** — everything is a subclass, a new file or a new path.

## Verified facts from probes (before planning)

| Probe | Result | Consequence |
|---|---|---|
| `trafficlight.setPhaseDuration(J1, 20)` at T=20 (SUMO 1.28) | next switch 30 → 40, spent duration **not reset**, still green at T=40, yellow observed at T=41 | EXTEND = `setPhaseDuration(tls, 10)` at a decision epoch keeps the green to the next epoch, keeps `timing_inconsistent` and the 10 s grid valid; yellow/all-red still play in full |
| netconvert `--sidewalks.guess --crossings.guess` on the UT-01 plain files | 48 vehicle connections identical (same link indices 0–11, same dirs), road lane becomes `_1`, sidewalk `_0`, lengths identical; 4 crossings/TLS at link 12–15, 6.4 m long | Agents can keep **logical** lane IDs (`X_0`) through an alias map → frozen forecaster usable unchanged |
| netconvert default TLS | 37 s green + 5 s ped-clearance + 3 s yellow, no all-red | Replace by our own 6-phase program with UT-04 timing (30/3/2) |

## A. Emergency vehicles — time box 2 h (top priority)

1. `src/ut05/routes.py`: merge an existing route file (medium/high, seeds 50–54; 50–52 read from
   `results/ut04/routes/`, 53–54 generated with the unchanged UT-01 generator into `results/ut05/routes/`)
   with a `vType id="ambulance" vClass="emergency" color="1,0,0" guiShape="emergency"` and 8 ambulances at
   t = 600, 900, …, 2700 s cycling 4 routes that cross 2 junctions: W1→J1→J2→E1, N1→J1→J3→S1,
   E2→J4→J3→W2, S2→J4→J2→N2. Sorted by depart. No bluelight device: the ambulance obeys signals, so
   signal priority is what helps it.
2. `src/ut05/emergency.py`:
   - `EmergencyMessage` (schema `ut05.emergency_eta.v1`: sender, receiver, t, vehicle, arrival lane at
     receiver, ETA s) through a second `CommunicationBroker` subclass (same one-epoch delay).
   - `PriorityPolicy(CooperativePolicy)` mode `priority`: ambulance on own incoming lane → if its group is
     red request SWITCH, if green and green would end before next epoch request EXTEND, else HOLD;
     no ambulance but ETA message with ETA ≤ 40 s → same rule for the lane it will arrive on (pre-clear);
     otherwise cooperative.
   - `EmergencySafetySupervisor(SignalSafetySupervisor)`: new action EXTEND, approved only if: priority
     mode, adaptive, program/phase/state/timing/grid checks pass, an ambulance is confirmed on that
     green's lanes by the coordinator, and total green ≤ `max_emergency_green_s` = 60. Command =
     `setPhaseDuration(tls, 10)`. Post-command check: next switch = T+10 at T+1, else FALLBACK_FIXED.
     SWITCH path unchanged (min green, yellow, all-red all kept).
3. `src/ut05/coordinator.py:ExtendedCoordinator(SimulationCoordinator)`: own run loop with per-epoch
   ambulance perception (`vehicle.getTypeID`, `getLanePosition`, `getSpeed`, `getRoute`, `getRouteIndex`) and
   logging of emergency events.
4. `scripts/run_ut05_emergency.py`: medium + high × seeds 50–54 × {fixed, reactive, cooperative, priority}.
5. Metrics: ambulance travel time, stops (`waitingCount`), time stopped (`waitingTime`) from tripinfo filtered
   by `vType=ambulance`; non-ambulance mean time loss / waiting; EXTEND count; reactive-fallback % and
   forecast-status counts inside ambulance windows [depart, arrival].

## B. Pedestrians — time box 2.5 h

1. `scripts/build_ut05_peds_network.py` → `network/ut05_peds/`: netconvert with sidewalks + crossings,
   our 6-phase TLS (crossings green with the parallel vehicle green, red in yellow/all-red, turning
   links `g`), new lane mapping json with physical→logical alias, ped sumocfg.
2. `src/ut05/peds_topology.py`: loader that cross-checks net/TLS/mapping like `load_topology`, classifies
   phases on vehicle links only, returns the same `Intersection` objects (logical lane IDs) + crossings.
3. Perception subclass: subscribe physical lanes, return readings under logical IDs; ignore walking
   areas in `getControlledLanes`; per epoch read persons on crossings and waiting persons per crossing
   (`edge.getLastStepPersonIDs`, `person.getNextEdge`, `person.getWaitingTime`).
4. `PedestrianSafetySupervisor`: veto SWITCH while a person is on a crossing that is green
   (`ped_on_crossing`); min green ≥ crossing length / 1.2 m/s when peds waited (`ped_min_green`).
   Policy `ped_coop(CooperativePolicy)`: waiting score of the red group + w_p × waiting peds; SWITCH
   forced when max ped wait ≥ X s (default 60).
5. Demand: vehicle medium routes (edges unchanged) + persons via `randomTrips.py --pedestrians` at
   2 levels (≈ 400 and 1200 ped/h), seeds 50–54.
6. Experiments: {cooperative, ped_coop} × 2 ped levels × 5 seeds; sweep w_p ∈ {0, 1, 3, 6} × 3 seeds at
   high ped level. Forecaster via aliasing; if broken after 30 min → reactive-based ped policy only.
7. Metrics: ped waiting/time loss mean + p95 (tripinfo `personinfo/walk`), vehicle waiting, emergency
   braking/stops, collisions (SUMO statistics), vetoes `ped_on_crossing`.

## C. Light RL proof-of-concept — time box 2 h, only after A and B

`src/ut05/rl.py`: shared tabular Q-learning over 4 agents, state = (queue bucket NS, queue bucket EW,
green group, elapsed bucket, ambulance flag), actions HOLD/SWITCH, supervisor as shield (vetoed = HOLD),
reward −Σ stopped − w_e·(ambulance stopped). Training on 1200 s episodes, seeds 60–69 (train only),
base network + ambulance routes (no pedestrians on that network → w_p term inactive, stated).
libsumo is **not usable** here (DLL load fails) → TraCI only. Evaluation on seeds 50–54 vs reactive and
cooperative (reuses A runs, same files).

## Notebook structure

0. Goal + scenario table; 1. What is reused from UT-04; 2. Emergency (setup, rule, experiment,
table + plot, reading); 3. Pedestrians (same + trade-off curve); 4. RL PoC (learning curve + eval);
5. Six team scenarios + sumo-gui commands; 6. Limitations. Any missing result prints **PENDING**.

## Six named test scenarios (one per team member)

| # | Name | Story | Command | Key metric | Visual |
|---|---|---|---|---|---|
| 1 | Rush hour baseline | Fixed time collapses at high demand; cooperative agents cope | `python scripts/run_multi_agent.py --mode cooperative --scenario high --seed 50 --gui` | mean waiting (UT-04 data) | long queues on fixed vs shorter with agents |
| 2 | Ambulance, normal traffic | Ambulance crosses 2 junctions; agents turn lights green ahead | `python scripts/run_ut05_emergency.py --demo --mode priority --scenario medium --seed 50` | ambulance travel time & stops | red vehicle, lights switching ahead of it |
| 3 | Ambulance, rush hour | Same at high demand: holds beyond 30 s, forecast falls back | `python scripts/run_ut05_emergency.py --demo --mode priority --scenario high --seed 50` | ambulance stops, EXTEND count, fallback % | green held while ambulance passes |
| 4 | Safe crossing | Pedestrians cross; supervisor refuses to cut a green with people on the crossing | `python scripts/run_ut05_peds.py --demo --mode ped_coop --ped-level high --seed 50` | `ped_on_crossing` vetoes, ped p95 wait | pedestrians on zebra while cars wait |
| 5 | Pedestrian vs car trade-off | Weight w_p trades vehicle delay for pedestrian waiting | `python scripts/run_ut05_peds.py --sweep` | ped wait vs vehicle wait curve | trade-off plot |
| 6 | Learning agent with shield | Q-learning agent learns HOLD/SWITCH; supervisor still blocks unsafe actions | `python scripts/run_ut05_rl.py --demo --seed 50` | learning curve; eval vs rules | learning curve + shield veto counts |

---

## Critique

**Time vs deadline.** A ≈ 2 h code + ~20 min runs (40 runs × ~2–3 min, 6 in parallel on 12 cores).
B is the riskiest: building and validating a new net/TLS/mapping plus person perception ≈ 2.5 h + runs.
C needs ~40 training episodes × ~30 s ≈ 20–30 min of compute on top of ~1 h code. Total ≈ 6–7 h:
feasible but no slack — runs must go to the background while the next part is coded.

**What will most likely break.**
- *Topology checks*: `load_phases` fails on crossings (yellow ≠ green link sets) and
  `verify_and_subscribe` fails on walking areas → handled by new loader/perception (not by editing).
- *State strings*: 16 chars; supervisor `state_mismatch` compares the full string → our TLS program must
  be the only source of truth for both the net and the supervisor (generated from one script).
- *Forecaster*: EXTEND puts held junctions outside support (green > 30 s, red > 37 s) → UNSUPPORTED →
  reactive fallback. This is expected and will be logged. In the ped network the alias trick should keep
  it VALID; if lane-length/flow shift makes it misbehave we still report it.
- *SUMO behaviour on single-lane roads*: the ambulance **cannot overtake**; it is stuck behind the
  queue in front of it. Signal priority helps only by flushing that queue. Without the bluelight device
  ambulances obey red lights (by design here). Ambulance insertion can be delayed if the entry lane is
  full (`departDelay`) — report it separately.
- *Pedestrians*: crossing is 6.4 m → 6.4/1.2 = 5.3 s < min green 10 s, so the ped-min-green rule will
  be **non-binding**; say so instead of hiding it. Turning vehicles must yield to pedestrians (`g`);
  SUMO may log emergency braking — report it as a measured number, not a conflict count.
- *Ped wait measurement*: `walk` elements in tripinfo give `timeLoss` (and possibly not waitingTime) →
  use measured TraCI waiting at crossings as backup.

**Fairness.**
- A: every mode on the identical merged route file per (scenario, seed), SHA-256 checked; ambulances at
  identical times. Fair.
- B: both modes on the same ped net + same vehicle and person files. Ped-unaware `cooperative` on the
  ped net is the baseline (not the UT-04 net, which has no pedestrians). Fair.
- C: RL trained on seeds 60–69 only; evaluated on 50–54 with the same files as A. Fair, but the RL
  training horizon (1200 s) differs from evaluation (4200 s) — state it.
- Seeds 53–54 are new route files (UT-04 only had 50–52); same generator, same protocol.

**Cut order if late.** (1) RL evaluation on 4200 s → evaluate on 1200 s only; (2) RL entirely
(scenario 6 becomes "Safety audit": veto reasons across all UT-05 runs); (3) ped weight sweep → 2
values; (4) ped high level only; (5) A high demand only. Never cut: same-seed pairing, PENDING marks.

## Revised plan (after critique)

1. **A first, fully** (ambulance routes → priority policy/EXTEND supervisor → 40 runs in background).
   Added `reactive` to A modes so C can reuse A's runs as its evaluation baseline.
2. **B with logical-lane aliasing** (decided from the probe, not by trial and error); ped-min-green rule
   implemented but reported as non-binding; X default 60 s; sweep w_p ∈ {0, 1, 3, 6} with 3 seeds.
3. **C only after A and B results are on disk**; libsumo excluded (broken DLL); 1200 s episodes,
   evaluation on 1200 s horizon for all compared controllers (RL, reactive, cooperative on the same
   1200 s files) to keep the comparison fair, instead of reusing the 4200 s A runs.
4. Notebook built last from saved results, executed end-to-end; any missing result → PENDING.
5. Effects smaller than the per-seed spread are reported as "no clear difference".

## Execution log — deviations from the revised plan (recorded after running)

| Change | When / why | Effect on fairness |
|---|---|---|
| Pedestrian forced-switch default X: 60 s → 30 s; sweep X ∈ {20, 30, 60} | dev seed 47 showed max pedestrian wait 40 s, so 60 s could never fire; changed before evaluation seeds ran | none (set on dev seed) |
| RL evaluation got an extra baseline `always_switch` | added **after** inspecting the learned greedy policy, which requests SWITCH at every epoch; needed to read the RL result honestly | same files and seeds as the other modes |
| RL episodes: 80 (plan: ~40–60) | runs took ~4 s each, so more were affordable | none |
| Evaluation seeds 53–54 generated into `results/ut05/routes/base/` | UT-04 only had 50–52 | same UT-01 generator |
| Nothing was cut | A, B and C finished inside their time boxes | — |
