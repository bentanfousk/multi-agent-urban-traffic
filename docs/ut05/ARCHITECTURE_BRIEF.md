# UT-04 Architecture Brief (for the UT-05 presentation)

Plain-language guide to the accepted UT-04 system. Every claim cites `file.py:function` and line
numbers (as of commit `c80d7cb`). Paths are relative to the project root.

---

## 1. Big picture

```mermaid
flowchart LR
    SUMO[(SUMO 1.28<br/>2x2 grid J1-J4)] -- "TraCI subscriptions<br/>(every 1 s)" --> PER[TraciPerception]
    PER --> COORD[SimulationCoordinator<br/>owns the only TraCI connection]
    COORD -- "observe_step / observe_sample" --> AG[IntersectionAgent x4<br/>J1 J2 J3 J4]
    AG -- "13x10 s lane history" --> AD[FrozenForecastAdapter]
    AD -- "42 features x 4 lanes" --> FC[[Frozen UT-03 HGB<br/>FrozenForecaster]]
    FC -- "queue at t+30 s or status" --> AD
    AD -- "ForecastResult(status, values)" --> AG
    BR[CommunicationBroker<br/>1-epoch delay] -- "NeighborMessage (t-10)" --> AG
    AG -- "compose_messages (t)" --> BR
    AG -- "request HOLD / SWITCH" --> SUP[SignalSafetySupervisor]
    SUP -- "Verdict: approved + veto reason" --> COORD
    COORD -- "setPhase(tls, yellow)<br/>only if approved" --> SUMO
    COORD --> MET[MetricsCollector<br/>decisions.csv, summary.json]
```

1. SUMO simulates the 2×2 grid; only the **coordinator** talks to it (TraCI).
2. Every 1 s the coordinator reads lanes and lights and feeds the 4 **agents**.
3. Every 10 s each agent asks the frozen **forecaster** (UT-03) for queues 30 s ahead, reads its neighbours' **messages**, and *requests* HOLD or SWITCH.
4. The **safety supervisor** approves or vetoes each request; only an approved SWITCH becomes a TraCI command (enter the yellow of the current green).
5. Everything (requests, vetoes, statuses, queues, trips) is logged by **metrics** for the experiment.

---

## 2. Simulation loop

Entry points: `scripts/run_multi_agent.py:main` (L57-76, one run) and
`scripts/run_ut04_experiments.py:main` (L107-215, matched-seed batch). Both build a
`SimulationCoordinator` (`src/multi_agent/coordinator.py:SimulationCoordinator.__init__`, L55-77).

**SUMO start.** The command line is the accepted UT-01 one (`scripts/run_simulation.py:sumo_command`,
L130-146: `-c config/simulation.sumocfg -r <route> --seed <seed> --end 4200 --tripinfo-output ...`),
reused by `coordinator.py:SimulationCoordinator.sumo_command` (L80-85).

**Every 1 s step** (`coordinator.py:SimulationCoordinator.run`, L122-150):
1. `conn.simulationStep()` (L123), then `perception.read()` (L124) returns a `StepSnapshot`.
2. Write the phase of each TLS to `phase_trace.csv` (L126).
3. Detect phase changes; record the observed phase start (`t-1`) and whether a green ended because of an
   AGENT command or the PROGRAM timeout (L128-133).
4. Build a `SignalView` per TLS (L134-135) and run `supervisor.verify` (L136): a command issued at T must
   show its yellow at T+1.
5. Collisions → `supervisor.report_collision` (incident lock) (L137-144); teleports are logged only (L145-146).
6. `agent.observe_step` for each agent (L147-148): updates the lane signal trackers and vehicle-entry counts.
7. If `t % 10 == 0` → decision epoch `_epoch` (L149-150).

**Every 10 s epoch** (`coordinator.py:SimulationCoordinator._epoch`, L188-209):
1. `agent.observe_sample` (L189-190) appends (queue, vehicles, speed) to each lane history; `metrics.sample` (L191).
2. For each agent: deliver previous-epoch messages (cooperative only, L195) → `agent.decide` (L196) →
   `supervisor.review` (L197) → if approved SWITCH, `_apply` = `conn.trafficlight.setPhase(tls, yellow)`
   (L87-92, L199-201) → `metrics.decision` (L202).
3. Cooperative only: every agent publishes its messages for t+10 (L205-207).

**Who owns TraCI and why.** Only the coordinator (`coordinator.py` module docstring L1-13; `agent.py`
docstring L4-5: "The agent never touches TraCI"). One owner means one clock, one place where commands
are sent, and the supervisor can verify every command against what SUMO actually shows. Agents are
pure Python objects that can be unit-tested without SUMO.

---

## 3. Agent

Class: `src/multi_agent/agent.py:IntersectionAgent` (L38-116).

**Perception — exact TraCI calls** (`src/multi_agent/perception.py`):
- Subscriptions set once in `TraciPerception.verify_and_subscribe` (L50-61):
  - lanes: `LAST_STEP_VEHICLE_ID_LIST`, `LAST_STEP_VEHICLE_NUMBER`, `LAST_STEP_VEHICLE_HALTING_NUMBER`,
    `LAST_STEP_MEAN_SPEED` (L11-12);
  - lights: `TL_CURRENT_PHASE`, `TL_CURRENT_PROGRAM`, `TL_RED_YELLOW_GREEN_STATE`, `TL_SPENT_DURATION`,
    `TL_NEXT_SWITCH` (L13-14).
- Safety checks at start: `trafficlight.getIDList()` must equal J1-J4; `trafficlight.getControlledLanes(j)`
  must equal the mapped 4 lanes per junction (L51-58).
- Each step `TraciPerception.read` (L63-75): `simulation.getTime`, `lane.getAllSubscriptionResults`,
  `trafficlight.getAllSubscriptionResults`, `simulation.getCollisions`, `simulation.getStartingTeleportIDList`,
  `simulation.getEmergencyStoppingVehiclesIDList`.
- "Queue" = SUMO halting count (speed < 0.1 m/s) (`metrics.py` docstring L5-7; `config/intersection_lanes.json`).

**Internal state** (`agent.py:IntersectionAgent.__init__`, L39-49): 4 `LaneFeatureBuffer`s (one per
incoming lane, 13 samples × 10 s), `latest` = (queue, vehicles) per lane at the last epoch, the last
`ForecastResult`, the TLS state string, a diagnostics counter.

**Decision** (`agent.py:IntersectionAgent.decide`, L77-93): update forecast → find the green group of the
current phase (`None` during yellow/all-red) → call the policy → return an `AgentDecision` (requested
action + reason + scores + forecast status + fallback reason).

**Policy formulas** (`src/multi_agent/policies.py`, notation L4-13). Defaults from
`src/multi_agent/config.py:ControllerConfig` (L23-36).

Notation at epoch t, green group g, red group h: q_l = stopped vehicles on lane l, n_l = vehicles on lane l.

| Mode | Rule | Code |
|---|---|---|
| **fixed** | Always HOLD; the SUMO program runs NS 30 s → 3 s yellow → 2 s all-red → EW 30 s → 3 → 2 (70 s cycle). | `policies.py:FixedTimePolicy.decide` L73-74; `config/traffic_lights.add.xml` |
| **reactive** | S_g = Σ_{l∈g} n_l (served), W_h = Σ_{l∈h} q_l (waiting). SWITCH if *gap* (S_g = 0 and W_h > 0) or W_h − S_g ≥ θ. θ = `switch_threshold_veh` = **4.0**. HOLD during yellow/all-red. | `reactive_scores` L47-53, `observed_gap` L56-59, `switch_rule` L62-67, `ReactivePolicy.decide` L83-88 |
| **predictive** | P_l = max(q_l, q̂_l) (observed floor, `forecast_floor_observed=True`). S_g = Σ_g (1−λ)n_l + λP_l; W_h = Σ_h (1−λ)q_l + λP_l; same switch rule. λ = `forecast_weight` = **0.5**. If forecast not VALID → reactive. | `PredictivePolicy.anticipated` L107-112, `predictive_scores` L114-122, `decide` L124-131 |
| **predictive_raw** | Ablation: P_l = q̂_l (no floor) except saturated lanes (q_l ≥ 38) keep max(q_l, q̂_l). | `scripts/run_ut04_experiments.py` VARIANTS L40-42; `policies.py` L110-112 |
| **cooperative** | Predictive scores, then score_x ← score_x − β·B_x + γ·R_x. B_x = Σ over movements whose downstream neighbour reports spillback, 1/\|M(l)\| each; R_x = upstream outflow pressure sent to lane l. β = `coop_block_weight` = **6.0**, γ = `coop_release_weight` = **1.0**. No messages → exactly predictive. | `CooperativePolicy.adjustments` L144-155, `decide` L157-171 |

Other defaults: `min_green_s` = 10, `max_green_s` = 30, `decision_interval_s` = 10,
`saturation_queue_veh` = 38, `coop_spill_ratio` = 0.8, `incident_lock_s` = 140 (`config.py` L25-35).
`ControllerConfig.validate` (L38-58) refuses to run if max_green ≠ programmed green (30 s), if the
decision interval ≠ 10 s, or if yellow+all-red is not a multiple of 5 s.

Minimum green is **not** checked by the policy; the supervisor enforces it (`policies.py` docstring L13).

---

## 4. Prediction

- Adapter: `src/multi_agent/prediction.py:FrozenForecastAdapter` (L61-100). Loaded once from
  `results/ut03/package` by `from_package` (L66-68) → `src/queue_prediction/deployment.py:FrozenForecaster.from_package` (L52-59).
- **Hash checks**: model and feature manifest SHA-256 must match `metadata.json` (`deployment.py:FrozenForecaster.__init__` L33-36); feature names/order must equal the 42-feature schema (L37-45).
- **Input contract**: 4 lanes of one intersection (`deployment.py:predict_buffers` L72-81). Each lane
  provides 13 samples × 10 s (`queue_prediction/features.py` `N_LAGS=13`, `SAMPLING_S=10`, L23-24):
  13 queue lags + 13 vehicle-count lags + 13 mean-speed lags + arrivals in the last 10 s + lane signal
  green flag + lane signal elapsed seconds = **42 features** (`features.py:LaneFeatureBuffer.features` L152-169).
- **Signal support**: the (green flag, elapsed) pair must have been seen in training: red elapsed
  2, 7, …, 37 and green elapsed 5, 10, …, 30 (14 pairs, `results/ut03/package/feature_manifest.json`
  `observed_signal_states_train`; check in `deployment.py:predict_buffers` L88-89).
- **Output**: stopped vehicles per lane at **t + 30 s, assuming the fixed-time plan continues**
  (`prediction.py` docstring L10-12). It is not a prediction of HOLD vs SWITCH.
- Called once per agent per epoch from `agent.py:IntersectionAgent.update_forecast` (L65-71).

**Status codes** (`prediction.py` L24-35):

| Status | Meaning | Where set |
|---|---|---|
| VALID | forecast usable | `forecast` L100 |
| COLD_START | < 13 samples (first forecast at t = 130 s) | `precheck` L74-75, L95-96 |
| HISTORY_GAP | samples not 10 s apart | `precheck` L76-79 |
| SIGNAL_NOT_OBSERVED | no TLS state yet | `precheck` L81-82 |
| SIGNAL_CENSORED | start of current lane state not seen | `precheck` L83-84 |
| YELLOW_STATE | yellow lane at the anchor | `classify_error` L54-55 |
| UNSUPPORTED_SIGNAL_STATE | (state, elapsed) outside training support | `classify_error` L52-53 |
| INVALID_CONFIGURATION / INVALID_OUTPUT | wrong lanes / NaN or negative output | `classify_error` L56-58 |
| DISABLED | forecasting not run | `agent.py` L66-67 |

**Fallback path**: any non-VALID status → `PredictivePolicy.decide` calls `ReactivePolicy.decide` with
`fallback_reason="forecast_<STATUS>"` (`policies.py` L127-128). The fallback is logged per decision
(`metrics.py:MetricsCollector.decision` L74, L79) and summarised as `reactive_fallback_pct`
(L133-135). Feature values are never padded or invented (`prediction.py` docstring L6-8).

UT-04 fact: because SWITCH only truncates greens on the 10 s grid, forecasts stayed 100 % VALID after
warm-up in every scenario (`results/ut04/experiments/full/by_scenario_mode.csv`,
`forecast_valid_pct_after_warmup_mean`).

---

## 5. Communication

Schema `ut04.neighbor_message.v1` (`src/multi_agent/communication.py:NeighborMessage`, L15-35):

| Field | Meaning |
|---|---|
| `sender`, `receiver` | junction IDs (must be neighbours) |
| `sim_time_s` | epoch when the message was composed |
| `downstream_lane` | sender's incoming lane that the receiver feeds |
| `downstream_queue`, `downstream_vehicles` | stopped / total vehicles on that lane |
| `downstream_spillback` | `vehicles ≥ 0.8 × 38` (≈ 30.4) |
| `downstream_forecast` | forecast for that lane, or None |
| `upstream_lane` | receiver's incoming lane fed by the sender |
| `outflow_pressure` | queued vehicles at the sender whose *currently green* links feed that lane, each lane weighted 1/\|movements\| |
| `sender_green_group` | NS / EW / None |
| `forecast_valid` | whether the sender's forecast was VALID |
| `schema` | version tag |

- **Who sends what**: each agent sends one message to each neighbour (J1↔J2, J1↔J3, J2↔J4, J3↔J4),
  built only from its own lanes (`agent.py:IntersectionAgent.compose_messages`, L96-116).
- **Timing**: published at epoch t, delivered at t+10 (`communication.py:CommunicationBroker.deliver`,
  L53-59); older mail is dropped. Publish rejects wrong schema or non-neighbour receivers (L45-51).
  Only cooperative mode publishes/delivers (`coordinator.py:_epoch` L192-207).
- **Receiver use** (`policies.py:CooperativePolicy`, L144-171):
  - β-term (blocking): if the neighbour my movement feeds reports spillback on that lane, my group's
    score drops by β/|M(l)| per movement → don't push cars into a full street.
  - γ-term (release): if the upstream neighbour is releasing cars toward my lane, my group's score
    rises by γ × pressure → keep green for the platoon that is coming.
- **Advisory, never a command**: a message only changes two numbers inside the receiver's own score;
  the receiver still applies its own rule, and the supervisor still reviews the request
  (`communication.py` docstring L3-6). The one-epoch delay means no circular dependency at the same instant.

---

## 6. Safety layer

Lives in `src/multi_agent/safety.py:SignalSafetySupervisor` (L47-118). It imports no policy and no
forecaster and reads the signal state from the coordinator, not from the agent (docstring L1-8).

**Only possible action**: end the current green by entering *its own* yellow
(`topology.py:Intersection.yellow_after`, L73-78). SUMO then plays the programmed 3 s yellow, 2 s
all-red and full next green — clearance is never skipped, and a green is never extended beyond 30 s.

**Checks in evaluation order** (`safety.py:SignalSafetySupervisor._review`, L73-102); the first that fails
returns HOLD with the reason:

| # | Check | Veto reason | Line |
|---|---|---|---|
| 1 | action is HOLD or SWITCH | `invalid_action` | L74-75 |
| 2 | HOLD is always approved | — | L76-77 |
| 3 | mode is not fixed | `fixed_mode_never_commands` | L79-80 |
| 4 | junction not in fallback | `agent_in_fallback` | L81-82 |
| 5 | program is `baseline_fixed` | `unexpected_program` | L83-84 |
| 6 | current phase is a green | `not_in_green_phase` | L85-87 |
| 7 | TLS state string = programmed green | `state_mismatch` | L88-89 |
| 8 | SUMO spent duration = observed elapsed | `timing_inconsistent` | L90-91 |
| 9 | t on 10 s grid | `off_decision_grid` | L92-93 |
| 10 | no second command at same t | `duplicate_command` | L94-95 |
| 11 | no collision lock active (140 s) | `incident_lock` | L96-97 |
| 12 | green elapsed ≥ 10 s | `min_green` | L98-99 |
| 13 | green not ending this step anyway | `natural_end_of_green` | L100-101 |
| ✓ | approve: command = yellow of this green | — | L102 |

**Post-command verification** (`safety.py:SignalSafetySupervisor.verify`, L107-118; called every step
from `coordinator.py:run` L136): a command sent at T must show the expected yellow phase, state and
program at T+1. If not → the junction enters `FALLBACK_FIXED` for the rest of the run (check #4 then
vetoes every SWITCH, so the fixed program keeps running) and the failure is logged.

**Incident lock**: `report_collision` (L58-63) freezes adaptive switching at the collision junction
(all junctions if unknown) for 140 s.

**Requested ≠ approved ≠ applied**: the agent *requests* (`decisions.csv: requested`), the supervisor
*approves* or vetoes (`approved`, `veto`), and the coordinator *applies* only approved SWITCHes and then
verifies them in SUMO (`applied`, and `green_terminations` AGENT vs PROGRAM). Example
(`results/ut04/experiments/full/high/seed_50/cooperative/summary.json`): vetoes `min_green` 12,
`natural_end_of_green` 35; 173 greens ended by agents, 366 by the program.

---

## 7. Metrics and experiment protocol

**Measured** (`src/multi_agent/metrics.py:MetricsCollector.summary`, L93-150):
- Trips (completed only, SUMO tripinfo): mean waiting time, mean time loss, total time loss, mean travel time.
- Queues: halting count on 16 incoming lanes every 10 s → mean lane queue, max lane queue, network queue.
- Safety: teleports, collisions, emergency stops (statistics.xml, collisions.xml).
- Control: switch requests, switches applied, green terminations AGENT/PROGRAM, vetoes by reason, verification failures.
- Forecast: status counts, VALID % (overall and after 130 s warm-up), reactive fallback %, % epochs with messages.
- Per-run files: `decisions.csv`, `queue_samples.csv`, `phase_trace.csv`, `summary.json` + SUMO outputs.

**Protocol** (`scripts/run_ut04_experiments.py`, docstring L1-21, `run_one` L58-67, `main` L107-215):
- Seeds: 42-46 = UT-02 data (forecaster train/test, not used for control evaluation); 47 = development/smoke;
  **50-52 = evaluation** seeds, first run after the controller config was frozen.
- Routes: one route file per (scenario, seed), generated once by the UT-01 generator
  (`scripts/run_multi_agent.py:route_for`, L27-35 → `results/ut04/routes/`).
- **Pairing (common random numbers)**: every mode runs on the *same* route file and SUMO seed; the
  route SHA-256 is checked before each run (L61-62) and again when aggregating (L164-165).
- Outputs: `runs.csv`, `by_scenario_mode.csv` (mean/min/max over seeds), `paired_vs_fixed.csv`
  (per-seed difference vs fixed), `comparison.png`.
- Scenarios: low, medium, high, asymmetric (`demand/scenarios/*.json`; medium = 1200 veh/h Poisson over 3600 s; sim end 4200 s).

---

## 8. Extension points for UT-05

| What | Where it plugs in (without editing UT-04 files) |
|---|---|
| New policy | Subclass `CooperativePolicy` (`policies.py` L134). `make_policy` (L174-176) is a closed dict and `config.MODES` (`config.py` L12) is a closed tuple → provide a new config subclass with its own `validate` and a new factory in the new package. |
| New supervisor rule | Subclass `SignalSafetySupervisor` and override `_review` (`safety.py` L73): call `super()._review` and add vetoes before/after. New *actions* (e.g. EXTEND) need a new branch because check #1 only knows HOLD/SWITCH (L74-75). |
| New routes | Any SUMO route file passed as `route_file` to `SimulationCoordinator` (L55); hashing is per file (L175). Extra vTypes / vehicles are fine as long as edges exist. |
| New network | `load_topology(mapping_file, net_file, tls_file)` takes paths (`topology.py` L140), but `SimulationCoordinator.__init__` calls it with defaults (L57) and the SUMO command uses `config/simulation.sumocfg` (`run_simulation.py` L134) → subclass the coordinator and add `-n/-a` overrides. The forecaster's lane map is fixed to `config/intersection_lanes.json` (`queue_prediction/signal.py:load_lane_links` L64-69). |
| Per-step hooks | `coordinator.py:run` (L95-186) is one function: new per-step perception (ambulances, pedestrians) needs a coordinator subclass with its own loop. |

**(a) Emergency vehicles needing a green held beyond 30 s — what breaks:**
- `safety.py` docstring + `_review`: there is no action that extends a green; HOLD means "let the program end it at 30 s" (L5-8, L76-77, L100-101 `natural_end_of_green`).
- `config.py:validate` L44-48: `max_green_s` must equal the programmed 30 s, so the config cannot express a longer limit.
- `safety.py:_review` L90-91 `timing_inconsistent`: a hold done by re-calling `setPhase` on the same green would restart the phase in SUMO while the coordinator sees no phase change (`coordinator.py` L129-133), so spent ≠ elapsed and later SWITCHes are vetoed (not probed). `setPhaseDuration` was probed in UT-05 (SUMO 1.28): it moves the next switch and does **not** reset spent duration, so this check keeps working.
- Forecaster: green elapsed > 30 s and red elapsed > 37 s are outside training support → `UNSUPPORTED_SIGNAL_STATE` (`deployment.py` L88-89) at the held junction (and its red lanes) until the next normal cycle → reactive fallback.
- `safety.py:verify` L107-118 only checks SWITCH commands (yellow at T+1); an extension command is not verified unless a new check is added.

**(b) Pedestrian crossings changing the TLS state length and link indices — what breaks:**
- `topology.py:load_topology` L152-159: lane IDs change (sidewalk becomes lane `_0`, road lane `_1`) → mapping vs net mismatch; the json must be regenerated.
- `topology.py:load_phases` L111-119: crossings are green in the vehicle green but red in the vehicle yellow → `yellow_links != green_links` → "green phase is not followed by yellow + all-red". Crossing links must be excluded from this check.
- `topology.py` L171-172: state length must equal net link count — OK only if the TLS program is regenerated together with the net.
- `perception.py:verify_and_subscribe` L55-58: `getControlledLanes` also returns walking areas (`:J1_w0_0`) → "controlled lanes != mapping".
- `safety.py:_review` L88-89 `state_mismatch` compares full state strings — OK if the program is consistent, but the green state must include crossing characters.
- Forecaster: `signal.load_lane_links()` uses the old lane IDs (`signal.py` L64-69) → `unknown incoming lane` → `INVALID_CONFIGURATION`, unless buffers are given the old lane IDs as aliases.
- `coordinator.py:junction_of_lane` L45-51 parses edge names; walking-area/crossing IDs (`:J1_c0_0`) still map to J1 (OK).

---

## 9. Ten presentation one-liners

1. "Four agents, one per junction, each sees only its own four lanes and talks only to its neighbours."
2. "The agent never touches the simulator: it asks, the safety supervisor decides, the coordinator executes."
3. "Requested is not approved, and approved is not applied: we log all three for every decision."
4. "In UT-04 an agent can only end a green early; in UT-05 it may also hold a green for an ambulance, 10 s at a time and never beyond 60 s, and SUMO still plays the full yellow and all-red."
5. "The forecaster predicts the queue 30 seconds ahead, from 13 samples of 10 seconds per lane, 42 features."
6. "If the forecast is not trustworthy, it says so with a status code, and the agent falls back to observed queues."
7. "Neighbour messages are advice with a 10-second delay: they change a score, never a light."
8. "Every controller runs on the same route file and the same seed, so differences come from the controller, not the traffic."
9. "Under high demand, cooperative control cut mean waiting time from about 151 s to about 104 s versus fixed time (3 seeds, range 96–111 s)."
10. "At low and medium demand all adaptive modes are within a couple of seconds of each other: the forecaster helps only when queues build up."

---

## 10. UT-05 additions

All UT-05 code is new (`src/ut05/`). UT-04 classes are subclassed, never edited. Line numbers are
as of the UT-05 audit.

**EXTEND action (emergency hold).**
- Requested by `src/ut05/emergency.py:PriorityPolicy.decide` (L102-116) when an ambulance is on a
  green approach and the green would end before the next epoch. A red approach gets SWITCH instead.
  The target is chosen in `PriorityPolicy.target` (L89-100): local sightings first, then ETA messages
  with ETA ≤ 40 s.
- Reviewed by `src/ut05/emergency.py:EmergencySafetySupervisor._review` (L127-157). HOLD and SWITCH
  still go through the 13 UT-04 checks (`super()._review`). EXTEND has its own ordered checks:
  `extend_not_allowed_in_mode`, `agent_in_fallback`, `unexpected_program`, `not_in_green_phase`,
  `state_mismatch`, `timing_inconsistent`, `off_decision_grid`, `duplicate_command`, `incident_lock`,
  `no_confirmed_emergency` (the coordinator's ground truth from
  `src/ut05/coordinator.py:ExtendedCoordinator.emergency_truth`, L230-240), `max_emergency_green`
  (60 s cap, `src/ut05/config.py:UT05Config`, L22) and `extension_not_needed`.
- Applied as `trafficlight.setPhaseDuration(tls, 10)` in `src/ut05/coordinator.py:ExtendedCoordinator._epoch`
  (L390-394). It is verified at T+1 (next switch = T+10, otherwise FALLBACK_FIXED) in
  `EmergencySafetySupervisor.verify` (L163-).
- Known weakness (UT-05 audit): the 60 s cap applies per green, not per ambulance. An ambulance stuck
  in a long single-lane queue can make a junction alternate "hold to 60 s → min green for the cross
  street → pre-empt back". At high demand this starved the cross approach (seed 53, J4, ~2600–2790 s).

**ETA message.** Schema `ut05.emergency_eta.v1`, `src/ut05/emergency.py:EmergencyMessage` (L51-61):
`sender`, `receiver`, `sim_time_s`, `vehicle`, `arrival_lane` (the receiver's incoming lane),
`eta_s`, `schema`. It is composed by `compose_eta_messages` (L76-79) from the sender's own sightings
and carried by `EmergencyBroker` (L64-73), which uses the same one-epoch delay as UT-04. It is
advisory only: it changes the receiver's request, never the light directly.

**Pedestrian veto.**
- `src/ut05/pedestrians.py:PedestrianSafetySupervisor._review` (L255-269) runs after all UT-04 and
  EXTEND checks. It vetoes a SWITCH while a person is on a crossing that the current green serves
  (`ped_on_crossing`, L265), or before max(min green, crossing length / 1.2 m/s) when people wait
  (`ped_min_green`, L268; never binding here, since 5.3 s < 10 s).
- Perception: `PedestrianMonitor.epoch` (L155-196). Policy terms (w_p, forced switch at X s):
  `PedMixin.ped_adjust` (L204-218).
- The network is loaded through `load_peds_network` (L92-132) with logical lane aliases
  (`src/ut05/coordinator.py:AliasPerception`, L60-103).
- The veto only covers agent commands. The program's own 30 s timeout still ends greens with people
  on the crossing (measured in the audit: `program_green_ends_with_peds_on_crossing`).

**RL shield.**
- `src/ut05/rl.py:RLPolicy.decide` (L91-99) requests HOLD or SWITCH from a shared `QTable`
  (L26-56). The request goes through the same supervisor as every other mode.
- `ExtendedCoordinator.after_decision` (L429-432) calls `RLPolicy.commit(applied)` (L101-104), so
  Q-learning updates use the **executed** action: a vetoed SWITCH is learned as HOLD.
- `src/ut05/rl.py:AlwaysSwitchPolicy` (L115-) is the trivial baseline that the learned policy turned
  out to equal at medium demand.
