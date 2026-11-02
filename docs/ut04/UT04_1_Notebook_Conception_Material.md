# UT-04 Notebook — Conception Material (markdown cells only)

**Source:** UT-04.1 audit (`docs/ut04/UT04_1_Agent_Architecture_Report.md`).
**Status:** text for future markdown cells of the UT-04 notebook. It contains no executable cells and
no controller code, and no existing notebook has been changed. Each `---` block below is meant to
become one markdown cell. Labels: VERIFIED, DERIVED, PROPOSED, UNRESOLVED.

---

## 1. From queue forecasting to intelligent intersection agents

UT-01 built a 2×2 signalised grid in SUMO (J1–J4). Every signal runs the same fixed-time program,
`baseline_fixed`, with a 70-s cycle. UT-02 recorded lane observations every 10 s through TraCI. UT-03
trained and froze a HistGradientBoostingRegressor that forecasts each incoming lane's stopped-vehicle
count 30 s ahead from 120 s of history (42 features, official test MAE 0.8902).

UT-04 turns these components into a **multi-agent control system**. Each intersection is controlled by
one agent. Each agent perceives its own approaches, consults the frozen forecaster, exchanges facts
with its neighbours and requests signal changes. A safety supervisor may veto any request. The
forecaster itself is not modified.

---

## 2. The environment the agents live in (VERIFIED)

| Element | Value |
|---|---|
| Intersections / traffic lights | J1 (NW), J2 (NE), J3 (SW), J4 (SE); junction ID = TLS ID |
| Approaches | 4 per intersection, 1 lane each, right/straight/left shared |
| Controlled links | 12 per TLS: N 0–2, E 3–5, S 6–8, W 9–11 (right, straight, left) |
| Neighbours | J1–J2, J1–J3, J2–J4, J3–J4 (285.6-m internal lanes) |
| Program | 0 NS green 30 s, 1 NS yellow 3 s, 2 all-red 2 s, 3 EW green 30 s, 4 EW yellow 3 s, 5 all-red 2 s |
| Left turns | permissive (`g`), with no protected phase |
| Observed maximum vehicles per lane | 38 (some internal lanes) / 39 |

There are only two green service phases. An agent's real choice is therefore **when** to end the current
green, not **which** green to show next.

---

## 3. Observation space

For agent *i* with incoming lanes Lᵢ (four lanes, two per group NS/EW), the observation at decision time
*t* is:

$$
o_i(t) = \big(\{q_l, n_l, v_l, a_l, \sigma_l, e_l\}_{l\in L_i},\ p_i,\ \hat q_i,\ s_i,\ \mathcal M_i\big)
$$

| Symbol | Meaning | TraCI source |
|---|---|---|
| q_l | stopped vehicles (speed < 0.1 m/s) | `lane.getLastStepHaltingNumber` |
| n_l | vehicles on lane | `lane.getLastStepVehicleNumber` |
| v_l | mean speed; 13.89 m/s when empty | `lane.getLastStepMeanSpeed` |
| a_l | lane entries in the last 10 s | vehicle-ID sets compared every 1 s |
| σ_l, e_l | lane signal state and time in that state | `trafficlight.getRedYellowGreenState` every 1 s |
| p_i | phase index 0–5 | `trafficlight.getPhase` |
| q̂_i | four 30-s forecasts or none | `FrozenForecaster.predict_buffers` |
| s_i | forecast status | PredictionAdapter (PROPOSED) |
| 𝓜_i | messages from neighbours | MessageBus (PROPOSED) |

---

## 4. Why the forecaster restricts the action space (the key UT-04 insight)

The frozen model has only seen signal states produced by the fixed 70-s cycle, sampled every 10 s.
Before predicting, it checks that every lane's (state, elapsed) pair belongs to this set:

$$
S = \{(\text{red}, 2), (\text{red}, 7), \dots, (\text{red}, 37)\} \cup \{(\text{green}, 5), (\text{green}, 10), \dots, (\text{green}, 30)\}
$$

If the check fails, the model refuses to predict.

**DERIVED result.** The check always passes if three conditions hold:

- agents only **end greens early**;
- they decide only at the 10-s sampling instants;
- the program always supplies the 3-s yellow, the 2-s all-red and the 30-s maximum green.

The reason is that every phase change then happens on a 5-s grid. Greens and reds then have elapsed
times ≡ 0 and ≡ 2 (mod 5), bounded by 30 s and 37 s. No lane is ever yellow at a sample instant.
Extending a green beyond 30 s would push the opposing red past 37 s, outside S.

This result must still be confirmed in SUMO (UNRESOLVED: exact timing of `setPhase`).

---

## 5. Action space (PROPOSED)

$$
\mathcal A = \{\text{HOLD}, \text{SWITCH}\}
$$

- **HOLD:** no command. The fixed program continues and ends the green after 30 s.
- **SWITCH:** a *request* to end the current green now. If the safety supervisor approves it, the
  coordinator calls `setPhase(tls, 1)` during NS green or `setPhase(tls, 4)` during EW green, entering
  the verified yellow. SUMO then runs yellow, all-red and the opposite green.

**Requested** actions (agent output), **approved** actions (supervisor output) and **applied**
transitions (phase changes observed in SUMO, caused either by an agent or by the program timer) are
logged separately.

---

## 6. Decision rules (PROPOSED, deterministic)

Write g for the green group, h for the red group and D_x for the sum of stopped vehicles in group x.

**Reactive:** switch when the green has run at least g_min and the waiting group clearly dominates:

$$
e_g \ge g_{\min} \wedge \big[(D_g = 0 \wedge D_h > 0) \vee D_h - D_g \ge \theta_R\big]
$$

**Forecast-informed:** replace each lane's queue with a mix of the current and the forecast queue,
P_l = q̂_l. At saturated lanes use max(q_l, q̂_l), because the model underpredicts long queues. Then
compare group scores:

$$
C_x = \sum_{l\in L^x} (1-\lambda) q_l + \lambda P_l
$$

**Cooperative:** penalise serving movements whose downstream neighbour lane is spilling back (B_x), and
favour a group about to receive a platoon released by the upstream neighbour (R_x):

$$
K_x = C_x - \beta B_x + \gamma R_x
$$

The forecast means "queue in 30 s if the fixed-time plan continued". It shows where pressure is
building. It cannot say what would happen after a particular switch.

---

## 7. Safety constraints (PROPOSED supervisor)

The supervisor is independent of every policy. It approves a SWITCH only if all of these hold:

1. the TLS is in a green service phase (0 or 3) whose state string matches the verified program;
2. the active program is `baseline_fixed`;
3. the green has lasted at least g_min;
4. the request is made at a 10-s decision instant;
5. no other command was issued to that TLS this step;
6. no recent collision at the junction or teleport in the network;
7. the agent is not in fallback mode.

After every command it checks that SUMO entered the expected yellow. If not, the agent falls back to
the fixed-time program. Yellow and all-red are never shortened or skipped.

---

## 8. Agent communication (PROPOSED)

Every 10 s each agent sends each neighbour one structured, advisory message with two parts:

- **downstream lane status:** the lane the receiver feeds, with its queue, vehicle count, forecast,
  signal state and spillback flag;
- **upstream release:** the sender's green group, which of its links feed the receiver, the queued
  vehicles on those lanes, and an upper bound on the remaining green.

All messages are published before any agent decides, which makes the outcome independent of processing
order. Stale or invalid messages are ignored.

---

## 9. SUMO/TraCI integration (PROPOSED)

A single **SimulationCoordinator** owns the only TraCI connection. Every 1 s it:

1. steps SUMO;
2. reads the subscriptions;
3. feeds each lane buffer with `on_step`, and with `on_sample` every 10 s;
4. at decision instants, collects messages and requests;
5. passes the requests through the supervisor;
6. sends the approved `setPhase` commands;
7. logs everything.

Agents never call TraCI directly.

---

## 10. How controllers will be compared (PROPOSED)

The comparison is a 2×2 design, forecast {no, yes} × communication {no, yes}, plus the fixed-time
baseline. It runs on fresh, pre-registered seeds. All controllers use the same route files, so results
can be compared seed by seed. Paired bootstrap confidence intervals are computed per scenario.

| Category | Metrics |
|---|---|
| Efficiency | travel time, time loss, throughput, queues |
| Safety | collisions, teleports, emergency stops, yellow onsets |
| Control | requests, vetoes, applied transitions |
| Prediction health | forecast availability, out-of-support count, online MAE vs persistence |
