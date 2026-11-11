# UT-05 RL v2 — Plan (Stage 1: probe and plan; nothing trained yet)

Goal: a learned signal controller trained on the **full UT-05 world** (pedestrian network, vehicles,
ambulances, pedestrians) and compared against the rule-based agents on the same world and files.

## 1. Probe results (2026-11-10, SUMO 1.28 over TraCI, 12-core CPU, PyTorch 2.9.1 CPU-only)

World used by the probe: `network/ut05_peds/` + an emergency route file (UT-01 vehicles + 8
ambulances, scenario-A vType and routes) + pedestrians at the high level (1200/h). Mode `priority`
with the full supervisor chain (`PedestrianSafetySupervisor`) and the pedestrian monitor. That is the
same per-step work an RL agent will need (forecasts, messages, ambulance and pedestrian perception).

| Probe | Wall time | Notes |
|---|---|---|
| 1 episode, 1200 s, high demand, seed 60 | **8.5 s** | 2/2 ambulances completed; 214 persons; forecast VALID 98.8 % after warm-up |
| 1 episode, 4200 s, high demand, seed 60 | **39.1 s** | 8/8 ambulances; 1180 persons; VALID 95.8 % (69 UNSUPPORTED epochs = emergency holds, as designed); 10 collisions |
| 6 parallel × 1200 s (low/medium/high/asymmetric mix) | 22.0 s per batch | **~980 episodes/h** |
| 10 parallel × 1200 s | 29.0 s per batch | **~1240 episodes/h**; every run completed, VALID 98.4–99.8 %, 2/2 ambulances, ~200–224 persons |

Checks:
- **Ambulance routes work on the pedestrian network.** Edge IDs are unchanged, and the road lane
  (`_1`) allows class `emergency`. 8/8 ambulances completed in 4200 s.
- **The forecaster stays VALID** through the logical-lane aliasing (95.8–99.8 % after warm-up).
  Non-VALID epochs are emergency holds only.
- **Pedestrians appear** (1180 completed in 4200 s), and `ped_on_crossing` vetoes fire (42 in 4200 s).
- The first 10-worker probe failed and a rerun with the same command succeeded. The error was not
  captured. That first attempt was generating new route and person files in parallel, and the most
  likely cause is `randomTrips.py` writing a shared `routes.rou.xml` side file into one folder.
  Mitigation: generate every route and person file once, serially, before any parallel work.
- The 4200 s high-demand probe had 10 collisions (permissive left turns, see §5 of the notebook).
  This is a property of the world, not of RL, so all modes are compared on the same files.

## 2. Final design

### World
- Network `network/ut05_peds/` (sidewalks, 4 crossings per junction, 30/3/2 s program).
- Vehicle demand: low / medium / high / asymmetric (UT-01 generator), **drawn uniformly per training
  episode**.
- Pedestrians: high level (1200/h, `randomTrips.py --pedestrians`).
- Ambulances: the scenario-A vType (`vClass="emergency"`) and the 4 two-junction routes.
  - **Change, with justification:** in *training* episodes the 3 ambulances depart at random times in
    [200, 1600] s, drawn from the episode seed. With the scenario-A schedule (600, 900, …), an 1800 s
    episode would only show 4 ambulances, always at the same moments, and the agent would learn the
    clock.
  - *Validation* and *evaluation* use the exact scenario-A schedule (8 ambulances, 600…2700 s).

### Agent
DQN with parameters shared by the 4 agents (PyTorch, CPU).
- **Network**: MLP 27 → 64 → 64 → 3, Double DQN, Huber loss, Adam (lr 1e-3).
- **Replay and training**: replay buffer 200k, batch 256, soft target update τ = 0.01, γ = 0.95 per
  10 s decision.
- **Exploration**: ε from 1.0 to 0.05 over the first 60 % of the episode budget.
- **Semi-MDP**: the agent decides only when its junction is in a green. Rewards from yellow and
  all-red epochs are summed into the previous transition, discounted by γ^k.

### Observation (27 values, normalised, built from existing components)
| Block | Features (g = current green group, h = red group) | Source |
|---|---|---|
| Vehicles (6) | n_g, q_g, n_h, q_h, P_g, P_h, each / 38 (lane capacity). P = max(q, q̂) if VALID, else observed q | `IntersectionAgent.latest`, `ForecastResult` |
| Forecast (1) | forecast_valid flag | `prediction.FrozenForecastAdapter` |
| Messages (5) | spillback blocking B_g, B_h; release R_g, R_h (/10); min ETA over ETA messages (/60, 1 if none) | `CooperativePolicy.adjustments`, `EmergencyBroker` |
| Signal (4) | green is NS (0/1), green elapsed / 60, remaining green / 30, max stopped on one lane / 38 | `SignalView` |
| Ambulance (5) | present, on g, on h, min distance / 300, min ETA / 60 | `ExtendedCoordinator.perceive_ambulances` |
| Pedestrians (5) | waiting at h crossings / 10, max wait at h / 60, persons on g crossings / 5, waiting at g / 10, max wait at g / 60 | `PedestrianMonitor.epoch` |
| Bias (1) | constant 1 | — |

Ablations zero one block at both training and evaluation time:
- `rl_no_forecast` zeroes P_g and P_h and forecast_valid.
- `rl_no_messages` zeroes the message block and the ETA input.

### Actions and shield
- Actions: HOLD, SWITCH, EXTEND.
- Every request goes through the existing supervisor chain: the UT-04 13 checks, the EXTEND checks
  (`no_confirmed_emergency`, the 60 s cap, …) and the pedestrian checks (`ped_on_crossing`,
  `ped_min_green`). A vetoed action is executed as HOLD, and the Q-update uses the executed action.
- Required change (UT-05 code only): `EmergencySafetySupervisor` currently allows EXTEND in mode
  `priority` only. It will also allow `rl*` and `full_rules`. RL still cannot hold a green unless the
  coordinator confirms an ambulance.

### Reward (fixed now, not tuned on evaluation or validation seeds)
`r = −(stopped vehicles on own 4 lanes + 1.0 × pedestrians waiting at own crossings
      + 10 × stopped ambulances on own lanes + 0.5 × max stopped on any single own lane) / 20`

### New rule mode for the comparison: `full_rules`
`priority` + `ped_coop` combined:
- **Policy**: cooperative scores + pedestrian terms (w_p = 1, X = 30 s), then the emergency rule on top.
- **Supervisor**: `PedestrianSafetySupervisor`. People on a crossing outrank an ambulance pre-emption.
- **Defaults**: all from the existing UT05Config; nothing tuned.

## 3. Training protocol
- **Seeds**: training 60–69, validation 70–74, evaluation 50–54 (never seen in training or
  validation). Seed 47 is used for smoke tests only.
- **Training episodes**: **1800 s** (compromise below), pedestrian level high, demand drawn per
  episode, 3 ambulances at random times.
- **Parallelism**: 10 worker processes, each running one episode with a frozen copy of the network
  (torch 1 thread per worker). After each round of 10 episodes the learner adds the transitions to
  the replay buffer, runs 500 gradient steps, and sends the new weights to the workers.
- **Validation**: every 8 rounds (80 episodes), a greedy policy (ε = 0) runs 8 fixed validation
  episodes, 1800 s each: seeds 70–73 × {medium, high}, scenario-A ambulance schedule. Score = mean
  reward per agent-decision.
- **Stopping rule**: stop when the validation score has not improved for **K = 4** checkpoints
  (after at least 3 checkpoints), or when the budget runs out. **Keep the best validation checkpoint.**
- **Budget**: main RL up to 640 episodes. Ablations up to 320 episodes each (**half budget**, as
  allowed, and stated in the notebook).
- **Why 1800 s and not 1200 s or 4200 s**: 1200 s episodes reach heavy queues only late at high
  demand and contain few ambulance events. 4200 s episodes would cut the episode count by 3.5×. The
  drain phase after 3600 s is never seen in training (see risks).

## 4. Evaluation protocol
- **Runs**: 4200 s; 4 vehicle demand levels × seeds 50–54; pedestrians high; scenario-A ambulances.
  The same files for every mode (SHA-256 checked).
- **Modes**: fixed, cooperative, full_rules, always_switch, rl, rl_no_forecast, rl_no_messages
  (7 × 20 = 140 runs).
- **Metrics**:
  - vehicles: mean waiting, mean time loss;
  - ambulances: total time (insertion delay + travel), stops;
  - pedestrians: mean and p95 wait;
  - fairness: p95 vehicle waiting and worst-lane mean queue (the most-starved approach);
  - collisions; shield vetoes by reason; % of executed SWITCH/EXTEND.
- **Labels**: CLEAR / CONSISTENT / NO CLEAR DIFFERENCE with `seeds_improved` and `direction`,
  per demand level. Main pair rl vs full_rules; also rl vs cooperative, rl vs always_switch, and each
  ablation vs rl.

## 5. Time estimate (compute only)

| Step | Basis | Estimate |
|---|---|---|
| Pre-generate route/person files (20 seeds × 4 demands, serial) | ~2 s per randomTrips call | 3 min |
| Smoke test (seed 47, 2 rounds, 1 validation) | — | 5 min |
| Main RL: ≤ 64 rounds × ~50 s (10 × 1800 s ≈ 44 s + learner ≈ 3 s + torch inference) + 8 validations × ~50 s | probe: 10 × 1200 s = 29 s | **≤ 60 min** |
| Ablations: 2 × (≤ 32 rounds + 4 validations) | same | **≤ 60 min** |
| Evaluation: 140 runs × 4200 s at 10 parallel (~110 s per batch, from the probed 2.8× parallel slowdown) | probe: 4200 s = 39 s single | **~26 min** |
| Notebook build and run | — | 3 min |
| **Total** | | **≈ 2 h 35 min (≤ 3 h)** |

## 6. Risks
1. **The policy may collapse to "always switch" again.** The max-lane and pedestrian terms push
   against it, but it can happen. Mitigation: always_switch is in the evaluation; if it happens, we
   say so.
2. **Horizon shift.** The drain phase (3600–4200 s) and long late-day queues at high demand are never
   in training. Mitigation: the per-demand evaluation labels show it; validation uses the
   scenario-A schedule.
3. **Shared parameters across very different demands** may underfit high demand. Mitigation:
   observations are normalised, and demand is drawn uniformly.
4. **DQN instability or slow learning in 640 episodes.** Mitigation: Double DQN, Huber loss, soft
   target, and the best-validation checkpoint (not the last one).
5. **Collisions** (permissive left turns, ~0–10 per 4200 s run at high demand) add noise to safety
   comparisons. Report them; don't rank modes on them.
6. **Infrastructure.** Parallel route-generation race (observed in the probe, mitigated by
   pre-generation). Free-port races between 10 TraCI workers. `getFreeSocketPort` has worked so far;
   a failed run is retried once and logged.
7. **The `full_rules` combination is new and untested.** Smoke-test it on seed 47 before evaluation.
8. **Seed hygiene.** Validation decides early stopping and the checkpoint. Evaluation seeds 50–54 are
   touched only once, in the final evaluation.

## 7. What to cut first if late
1. Ablations go down to a quarter budget, or `rl_no_messages` is dropped (`rl_no_forecast` is the
   more interesting question).
2. RL-ablation evaluation runs on seeds 50–52 only.
3. Asymmetric demand is dropped from the evaluation (3 levels × 5 seeds).
4. Training episodes go down to 1200 s (about 1.5× more episodes in the same time).

The main `rl` vs `full_rules` evaluation on 4 demands × 5 seeds is never cut.

## 8. Files (planned; none written yet)
- `src/ut05/rl_v2.py`: observation builder, DQN, replay, worker episode function.
- `src/ut05/full_rules.py`: FullRulesPolicy.
- Small edits in `src/ut05/`: EXTEND mode set; RL modes publish neighbour and ETA messages.
- `scripts/run_ut05_rl_v2.py` (`--pregen`, `--smoke`, `--train {rl, rl_no_forecast, rl_no_messages}`, `--eval`).
- `results/ut05/rl_v2/`: checkpoints, learning curves, validation log, evaluation runs.
- Notebook §4.3 "RL v2 on the full world".
