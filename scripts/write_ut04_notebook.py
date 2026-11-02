"""Write notebooks/UT04_Intelligent_Multi_Agent_System.ipynb (UT-04 academic notebook).

The notebook explains the complete multi-agent prototype. Operational code is
imported from src/multi_agent/; the notebook only inspects, demonstrates and
reports. Results cells read results/ut04/experiments/full/ and print PENDING
when an experiment has not been executed.

Usage:
    python scripts/write_ut04_notebook.py            # write only
    python scripts/write_ut04_notebook.py --execute  # write and execute in place
"""

import argparse
import sys
from pathlib import Path

import nbformat as nbf

PROJECT_ROOT = Path(__file__).resolve().parent.parent
NOTEBOOK = PROJECT_ROOT / "notebooks" / "UT04_Intelligent_Multi_Agent_System.ipynb"

cells = []


def md(text):
    cells.append(nbf.v4.new_markdown_cell(text.strip("\n")))


def code(text):
    cells.append(nbf.v4.new_code_cell(text.strip("\n")))


# =============================================================================== 0
md(r"""
# UT-04 — Intelligent Multi-Agent Traffic-Signal Control

**Project:** Intelligent Multi-Agent Traffic Management · **Work unit:** UT-04 (rapid MVP)

This notebook explains the whole prototype. That covers the road network, the agents, their perception,
the frozen UT-03 forecaster, the decision rules, communication, safety, the SUMO/TraCI integration, the
experiment and its measured results. All operational code lives in `src/multi_agent/`. The notebook
imports it and does not re-implement it.

| Component | Module |
|---|---|
| Verified network and signal facts | `multi_agent.topology` |
| Validated runtime configuration | `multi_agent.config` |
| Frozen-forecaster adapter | `multi_agent.prediction` |
| Decision policies | `multi_agent.policies` |
| Intersection agent | `multi_agent.agent` |
| Neighbour messages | `multi_agent.communication` |
| Safety supervisor | `multi_agent.safety` |
| TraCI perception | `multi_agent.perception` |
| Simulation coordinator | `multi_agent.coordinator` |
| Metrics | `multi_agent.metrics` |
| Command-line entry points | `scripts/run_multi_agent.py`, `scripts/run_ut04_experiments.py` |
""")
code(r"""
import sys, json
from pathlib import Path
ROOT = Path.cwd().resolve().parent if Path.cwd().name == "notebooks" else Path.cwd().resolve()
for p in (ROOT / "src", ROOT / "scripts"):
    sys.path.insert(0, str(p))
import pandas as pd
from IPython.display import Image, display, Markdown
from multi_agent.topology import load_topology
from multi_agent.config import ControllerConfig
pd.set_option("display.width", 160)
TOPO = load_topology()
print("project root:", ROOT)
""")

# =============================================================================== 1
md(r"""
## 1. Problem and objectives

Fixed-time signals give every approach the same green time in every cycle, whatever the demand. The
baseline program `baseline_fixed` uses a 70-s cycle with 30 s of green for each of the North–South (NS)
and East–West (EW) approaches.

The aim of UT-04 is to replace this single fixed plan with **four cooperating software agents**, one per
intersection. Each agent:

1. **perceives** its own four approaches through SUMO's TraCI interface;
2. **anticipates** queues 30 s ahead with the frozen UT-03 model, when that model's input contract is
   met;
3. **decides**, every 10 s, whether to keep (HOLD) or end (SWITCH) the current green;
4. **communicates** facts to its neighbouring agents;
5. is **checked by an independent safety supervisor**, which alone decides what reaches SUMO.

The objectives are:

- to build a working, testable prototype;
- to keep every accepted UT-01/02/03 artifact unchanged;
- never to let a failed prediction cause unsafe control;
- to compare the controllers on identical traffic, reporting only what was measured.
""")

# =============================================================================== 2
md(r"""
## 2. The SUMO road network and its intersections

The network is a 2×2 grid with 300 m spacing and one lane per direction (UT-01). Each intersection has
four approaches. Left, straight and right turns share the single lane. Left turns are *permissive*: they
yield to oncoming traffic.

```mermaid
graph LR
  N1((N1)) --> J1; J1 --> N1
  N2((N2)) --> J2; J2 --> N2
  W1((W1)) --> J1; J1 --> W1
  E1((E1)) --> J2; J2 --> E1
  W2((W2)) --> J3; J3 --> W2
  E2((E2)) --> J4; J4 --> E2
  S1((S1)) --> J3; J3 --> S1
  S2((S2)) --> J4; J4 --> S2
  J1 <-->|285.6 m| J2
  J1 <-->|285.6 m| J3
  J2 <-->|285.6 m| J4
  J3 <-->|285.6 m| J4
```

The agents do not use hand-typed mappings. `load_topology()` reads `config/intersection_lanes.json`,
`network/urban.net.xml` and `config/traffic_lights.add.xml`, cross-checks them and refuses to run if they
disagree.
""")
code(r"""
rows = []
for j, inter in TOPO.items():
    for lane in inter.lanes:
        rows.append({"TLS": j, "incoming lane": lane.lane_id, "group": lane.group, "from": lane.approach,
                     "upstream agent": lane.upstream_tls or "boundary",
                     "movements (link: dir -> lane [neighbour])": "; ".join(
                         f"{m.link_index}:{m.direction}->{m.to_lane}" + (f" [{m.downstream_tls}]" if m.downstream_tls else "")
                         for m in lane.movements)})
display(pd.DataFrame(rows))
print({j: i.neighbors for j, i in TOPO.items()})
""")
md(r"""
### Signal program (verified)

All four junctions run the same static program. There are only **two green service phases**, so an
agent's real decision is *when* to end the current green, not *which* green to show next.
""")
code(r"""
display(pd.DataFrame([{"index": p.index, "name": p.name, "duration_s": p.duration_s, "state": p.state,
                       "kind": p.kind, "group": p.group} for p in TOPO["J1"].phases]))
print("yellow that legally ends NS green:", TOPO["J1"].yellow_after(0), "| EW green:", TOPO["J1"].yellow_after(3))
""")

# =============================================================================== 3
md(r"""
## 3. Multi-agent architecture

```mermaid
flowchart TB
  SUMO[(SUMO 1.28 · baseline_fixed program)]
  COORD[SimulationCoordinator<br/>only TraCI user · advances time]
  SUMO <-->|subscriptions / setPhase| COORD
  subgraph Agents
    A1[Agent J1]
    A2[Agent J2]
    A3[Agent J3]
    A4[Agent J4]
  end
  BUS[CommunicationBroker<br/>messages delivered next epoch]
  SAFE[SignalSafetySupervisor<br/>independent · final say]
  FF[FrozenForecaster UT-03<br/>unchanged]
  MET[MetricsCollector · CSV/JSON]
  COORD -->|local observations| Agents
  Agents -->|HOLD / SWITCH requests| SAFE
  SAFE -->|approved commands| COORD
  Agents <--> BUS
  Agents -.->|FrozenForecastAdapter| FF
  COORD --> MET
```

The architecture follows three design rules:

- **Decentralised decisions, centralised I/O.** Each agent sees only its own lanes and signal. A single
  coordinator owns the TraCI connection, which avoids competing connections and keeps execution
  deterministic.
- **Requested ≠ applied.** Agents only *request*. The supervisor *approves* or vetoes. The coordinator
  *applies* the approved command. SUMO's observed phase change is logged separately, with its cause
  (`AGENT` or `PROGRAM`).
- **Frozen model.** The UT-03 package is loaded through its hash-checked interface and wrapped, never
  modified.
""")

# =============================================================================== 4
md(r"""
## 4. Inside one intersection agent

```mermaid
flowchart LR
  OBS[1 s observations<br/>vehicle IDs, TLS state] --> BUF[4 x LaneFeatureBuffer<br/>UT-03 live path]
  SAMP[10 s samples<br/>halting, count, speed] --> BUF
  BUF --> AD[FrozenForecastAdapter<br/>status: VALID / COLD_START /<br/>UNSUPPORTED_SIGNAL_STATE / ...]
  SAMP --> BEL[Local state<br/>q, n per lane · phase · green elapsed]
  AD --> POL[Policy<br/>fixed / reactive / predictive / cooperative]
  BEL --> POL
  IN[Messages from previous epoch] --> POL
  POL --> REQ[Request HOLD / SWITCH]
  BEL --> OUT[Messages to neighbours]
```

An agent therefore holds:

1. its local intersection state;
2. four incoming-lane observations;
3. four historical feature buffers;
4. a forecasting adapter;
5. a decision policy;
6. its neighbour messages;
7. diagnostics counters.

Safety validation is deliberately **outside** the agent.
""")

# =============================================================================== 5
md(r"""
## 5. Observation and action spaces

At decision time $t$ (a multiple of 10 s), agent $i$ observes:

$$
o_i(t) = \Big(\{q_l(t),\, n_l(t)\}_{l \in L_i},\; p_i(t),\; e_i(t),\; \hat q_i(t),\; s_i(t),\; \mathcal M_i(t-10)\Big)
$$

| Symbol | Meaning | Source |
|---|---|---|
| $q_l$ | stopped vehicles on lane $l$ (speed < 0.1 m/s) | `lane.getLastStepHaltingNumber` |
| $n_l$ | vehicles on lane $l$ | `lane.getLastStepVehicleNumber` |
| $p_i$ | phase index 0–5 | `trafficlight` subscription |
| $e_i$ | elapsed time of the current green, from the **observed** phase start | coordinator, cross-checked with `getSpentDuration` |
| $\hat q_i$ | four 30-s queue forecasts, or none | frozen UT-03 model |
| $s_i$ | forecast status | adapter |
| $\mathcal M_i(t-10)$ | neighbour messages of the previous epoch | broker |

The **action space** is $\mathcal A = \{\text{HOLD}, \text{SWITCH}\}$:

- **HOLD** sends no command. The program continues and ends the green itself after 30 s.
- **SWITCH**, once approved, calls `setPhase(tls, yellow)` with the *verified* yellow of the current
  green (phase 1 after NS green, phase 4 after EW green). SUMO then runs 3 s of yellow, 2 s of all-red
  and the full opposite green.

A green can therefore be **shortened but never extended**, and the legal transition sequence is never
skipped.
""")
code(r"""
cfg = ControllerConfig("cooperative").validate(TOPO)
display(pd.Series(cfg.as_dict(), name="default configuration (identical for all scenarios and seeds)"))
""")

# =============================================================================== 6
md(r"""
## 6. Integrating the frozen UT-03 forecaster

| Property | Value |
|---|---|
| Model | HistGradientBoostingRegressor, 42 features |
| Target | stopped vehicles per incoming lane, 30 s ahead |
| History | 13 samples, 10 s apart (120 s) |
| Official test MAE | 0.8902 |
| Training conditions | fixed-time signals only |

The forecaster needs **exactly four lane buffers from one intersection**. It also rejects any lane
signal state it never saw in training. Because the model only saw the 70-s fixed cycle sampled every
10 s, the accepted *(lane state, elapsed time)* pairs are:

$$
S=\{(\text{red},2),(\text{red},7),\dots,(\text{red},37)\}\cup\{(\text{green},5),(\text{green},10),\dots,(\text{green},30)\}
$$

**Key design consequence (verified in SUMO).**

- `setPhase` issued at time $T$ applies from $[T, T+1)$.
- Agents decide only at multiples of 10 s, and yellow plus all-red last 5 s.
- Therefore every phase change happens on a 5-s grid, and greens never exceed 30 s.
- Therefore every sampled lane state stays inside $S$.

The experiments confirm this: 100 % of the forecasts after the 130-s warm-up were valid in every mode
(Section 13).

The adapter turns every failure into a logged **status** and never fabricates or clamps inputs:
`COLD_START`, `HISTORY_GAP`, `SIGNAL_NOT_OBSERVED`, `SIGNAL_CENSORED`, `YELLOW_STATE`,
`UNSUPPORTED_SIGNAL_STATE`, `INVALID_CONFIGURATION` and `INVALID_OUTPUT`. Any status other than
`VALID` makes the policy fall back to reactive scoring.

> **Interpretation warning.** The model learned *"queue in 30 s if the fixed-time plan continues"*. It
> does **not** predict the consequences of HOLD or SWITCH.
""")
code(r"""
from multi_agent import prediction
from queue_prediction import data, latency
adapter = prediction.FrozenForecastAdapter.from_package(38)
print("supported (green, elapsed) pairs:", sorted(adapter.forecaster.supported_signal_pairs))

def replay(t=2000, junction="J1"):
    # live buffers replayed from an accepted UT-02 validation run
    bs = latency.filled_buffers(data.load_raw_run("medium_seed45"), junction, t, "primary")
    for b in bs:
        b.tracker.censored = False
    return bs

cases = []
r = adapter.forecast(2000, replay()); cases.append(("replayed history", r.status, r.values))
b = replay(); b[0].signal = ("green", 35); r = adapter.forecast(2000, b); cases.append(("green extended to 35 s", r.status, r.reason))
b = replay(); b[0].signal = ("yellow", 1); r = adapter.forecast(2000, b); cases.append(("yellow lane", r.status, r.reason))
b = replay(); b[0].samples.clear(); r = adapter.forecast(10, b); cases.append(("empty history", r.status, r.reason))
r = adapter.forecast(2000, replay()[:3]); cases.append(("only 3 lanes", r.status, r.reason))
display(pd.DataFrame(cases, columns=["case", "status", "values / reason"]))
""")

# =============================================================================== 7
md(r"""
## 7. Reactive decision algorithm (Mode B)

Let $g$ be the group currently green and $h$ the other group. The two demand terms are:

$$
S_g=\sum_{l\in g} n_l \quad\text{(every vehicle that can still use the green)}, \qquad
W_h=\sum_{l\in h} q_l \quad\text{(vehicles stopped at the red)}
$$

The rule is:

$$
\text{request SWITCH} \iff \underbrace{(S_g = 0 \wedge W_h > 0)}_{\text{gap: empty green}}\;\vee\; W_h - S_g \ge \theta
$$

with hysteresis $\theta = 4$ vehicles. Minimum green (10 s) and maximum green (30 s, enforced by the
program) are **not** checked by the policy; the supervisor enforces them independently.

```text
every 10 s:
    if signal not in a green phase: HOLD               # yellow / all-red running
    S = vehicles on green lanes ; W = stopped vehicles on red lanes
    if (S == 0 and W > 0) or W - S >= theta: request SWITCH else HOLD
```

Decisions are made on the global 10-s grid, which is also when fresh forecasts exist. Greens start at
times $\equiv 0$ or $\equiv 5 \pmod{10}$, so green elapsed at a decision is either {10, 20, 30} s or
{5, 15, 25} s. The effective minimum green is therefore 10 s or 15 s. The supervisor uses the
**observed** green start, not the global clock.
""")

# =============================================================================== 8
md(r"""
## 8. Prediction-aware decision algorithm (Mode C)

When the whole intersection forecast is `VALID`, the anticipated queue of each lane is

$$
P_l=\max\big(q_l,\ \hat q_l(t+30)\big)
$$

and the scores mix observation and anticipation with weight $\lambda=0.5$:

$$
S_g=\sum_{l\in g}(1-\lambda)\,n_l+\lambda P_l,\qquad W_h=\sum_{l\in h}(1-\lambda)\,q_l+\lambda P_l
$$

The same switching rule then applies. The gap test always uses **observed** vehicles, so a small
non-zero forecast cannot hide an empty green. If the forecast is not `VALID`, the agent uses the
reactive rule and logs the reason.

**Why $\max(q,\hat q)$ on every lane.**

- The prompt required $\max(q,\hat q)$ on saturated lanes, because the model underpredicts there: the
  UT-03 test bias at queues ≥ 38 vehicles is −4.96. This rule does that.
- During development (dev seed 47 only) a second effect was found. For a red lane whose *fixed-time*
  green is imminent, the model predicts a small queue, because the fixed plan would serve it. That
  prediction cancelled observed waiting vehicles.
- The forecast is therefore used only to anticipate **growth**.
- The raw-forecast variant is kept as the ablation `predictive_raw`, so its effect is measured, not
  hidden.
""")

# =============================================================================== 9
md(r"""
## 9. Cooperative communication (Mode D)

Every 10 s each agent sends each verified neighbour (J1–J2, J1–J3, J2–J4, J3–J4) one **advisory**
message. The message is built only from the sender's own lanes:

| Field | Meaning |
|---|---|
| `downstream_lane`, `downstream_queue`, `downstream_vehicles` | the sender's incoming lane that the receiver feeds |
| `downstream_spillback` | that lane holds ≥ 0.8 × 38 vehicles |
| `downstream_forecast`, `forecast_valid` | sender's forecast for that lane, if valid |
| `upstream_lane`, `outflow_pressure` | stopped vehicles at the sender whose **currently green** links feed the receiver's incoming lane, each lane weighted 1/3 (its three movements) |
| `sender_green_group`, `sim_time_s`, `schema` | context and validation |

A message published at $t$ is delivered at $t+10$. Using the previous epoch avoids circular dependencies
within one decision instant. The receiver adjusts its **own** scores:

$$
S_g \leftarrow S_g-\beta B_g+\gamma R_g,\qquad W_h \leftarrow W_h-\beta B_h+\gamma R_h
$$

- $B_x$ is the share of group $x$'s movements that feed a spilled-back neighbour lane (weight
  $\beta = 6$).
- $R_x$ is the upstream outflow pressure arriving on group $x$'s lanes (weight $\gamma = 1$).

No message can command another agent. Without messages, for example at the first epoch, the agent
behaves exactly like the predictive agent.
""")
code(r"""
from multi_agent.agent import IntersectionAgent
from multi_agent.policies import make_policy
ccfg = ControllerConfig("cooperative").validate(TOPO)
j1 = IntersectionAgent(TOPO["J1"], make_policy(ccfg), None, ccfg)
j1.latest = {l.lane_id: (3, 6) for l in TOPO["J1"].lanes}   # illustrative values
j1.state = "GGgrrrGGgrrr"                                      # NS green
display(pd.DataFrame([m.as_dict() for m in j1.compose_messages(1000, 0)]))
""")

# =============================================================================== 10
md(r"""
## 10. Safety constraints and fallback

`SignalSafetySupervisor` imports no policy and no model. It approves a SWITCH only if **all** of the
following hold:

| Check | Veto reason |
|---|---|
| action ∈ {HOLD, SWITCH} | `invalid_action` |
| mode is not `fixed` | `fixed_mode_never_commands` |
| agent not in fallback | `agent_in_fallback` |
| active program is `baseline_fixed` | `unexpected_program` |
| current phase is a green service phase, so a yellow or all-red is never cut or restarted | `not_in_green_phase` |
| state string equals the program's green state | `state_mismatch` |
| observed green start agrees with `getSpentDuration` | `timing_inconsistent` |
| time is on the 10-s decision grid | `off_decision_grid` |
| at most one command per TLS per step | `duplicate_command` |
| no collision at this junction in the last 140 s | `incident_lock` |
| green has lasted ≥ 10 s | `min_green` |
| the program is not already ending the green this step | `natural_end_of_green` |

**Post-command verification.** One step after a command, SUMO must show exactly the expected yellow. If
it does not, the agent is locked into `FALLBACK_FIXED` (always HOLD) for the rest of the run.

**Independence from prediction.** These checks use only signal observations. A missing or invalid
forecast changes *what is requested*, never *what is allowed*.
""")
code(r"""
from multi_agent.safety import SignalSafetySupervisor, SignalView
sup = SignalSafetySupervisor(TOPO, ControllerConfig("reactive").validate(TOPO))
def v(t, phase, start, state="GGgrrrGGgrrr", nxt=None):
    return SignalView(t, phase, state, "baseline_fixed", float(t - start), float(nxt if nxt else start + 30), start)
tests = [("SWITCH at 20 s of NS green", "SWITCH", v(100, 0, 80)),
         ("SWITCH at 5 s of NS green", "SWITCH", v(100, 0, 95)),
         ("SWITCH during NS yellow", "SWITCH", v(100, 1, 99, "yyyrrryyyrrr")),
         ("SWITCH during all-red", "SWITCH", v(100, 2, 99, "rrrrrrrrrrrr")),
         ("SWITCH when program ends green now", "SWITCH", v(100, 0, 70, nxt=100)),
         ("SWITCH off the 10 s grid", "SWITCH", v(105, 0, 80))]
display(pd.DataFrame([(name, req, (vd := sup.review("J1", req, view)).approved, vd.veto or "-", vd.command_phase)
                      for name, req, view in tests],
                     columns=["situation", "requested", "approved", "veto", "setPhase target"]))
""")

# =============================================================================== 11
md(r"""
## 11. SUMO/TraCI integration

```mermaid
sequenceDiagram
  participant S as SUMO
  participant C as Coordinator
  participant A as Agents J1..J4
  participant B as Broker
  participant V as Supervisor
  loop every 1 s
    C->>S: simulationStep()
    S-->>C: lane + TLS subscriptions, collisions, teleports
    C->>V: verify last command (expected yellow?)
    C->>A: observe_step (vehicle IDs, TLS state)
    opt t % 10 == 0
      C->>A: observe_sample (halting, count, speed)
      B-->>A: messages from t-10
      A->>A: forecast (adapter) + policy
      A->>V: HOLD / SWITCH request
      V-->>C: approved command
      C->>S: setPhase(tls, yellow)
      A->>B: messages for t+10
    end
  end
```

The SUMO command line is built by the accepted UT-01 runner (`run_simulation.sumo_command`). An
automated test checks that **fixed mode is byte-identical to SUMO without any controller**: the
normalised `tripinfo.xml` and `summary.xml` hashes are equal.

The next cell runs a short live demonstration, headless, 600 s, cooperative mode. Each printed line shows
one agent's state, its request, what was applied, and its forecast or fallback status.
""")
code(r"""
from multi_agent.coordinator import SimulationCoordinator
import tempfile
demo_dir = Path(tempfile.mkdtemp(prefix="ut04_demo_"))
lines = []
summary = SimulationCoordinator(ControllerConfig("cooperative"), "medium", 47,
                                ROOT / "results/ut04/routes/medium_seed47.rou.xml", demo_dir, end_s=600,
                                log_every_s=200, echo=lines.append).run()
print("\n".join(lines))
print({k: summary[k] for k in ["completed", "switches_applied", "forecast_valid_pct_after_warmup",
                               "supervisor_vetoes", "green_terminations", "messages"]})
dec = pd.read_csv(demo_dir / "decisions.csv")
display(dec[dec.applied == "SWITCH"].head(8))
""")

# =============================================================================== 12
md(r"""
## 12. Experimental methodology

| Item | Choice |
|---|---|
| Controllers | `fixed`, `reactive`, `predictive`, `cooperative`, plus the ablation `predictive_raw` (forecast without observed floor) |
| Scenarios | low, medium, high, asymmetric (unchanged UT-01 definitions; 4200 s, demand 0–3600 s) |
| Evaluation seeds | 50, 51, 52, fresh. Seeds 42–46 built the forecaster's data; 47 was the development seed. The evaluation seeds were run only after the configuration was frozen |
| Fairness | one route file per scenario and seed, generated once by the unchanged UT-01 generator; its SHA-256 is checked before every run (common random numbers) |
| Parameters | identical defaults for every scenario and seed, never tuned on evaluation seeds |
| Command | `python scripts/run_ut04_experiments.py --jobs 5` |

**Metric definitions** (denominators in each run's `summary.json`):

- *mean waiting / time loss*: per **completed** trip (SUMO `tripinfo`). Vehicles still in the network at
  4200 s are reported separately.
- *mean lane queue*: halting vehicles averaged over the 16 incoming lanes × all 10-s samples. *Max lane
  queue* is the largest value of any lane at any sample.
- *switches applied*: approved SWITCH commands sent to SUMO.
- *forecast valid %*: agent-epochs with a `VALID` forecast ÷ all agent-epochs (also reported after the
  130-s warm-up).
- *reactive fallback %*: agent-epochs decided without a usable forecast (cooperative: or without
  messages) ÷ all agent-epochs.

With 3 seeds per scenario, the results are **preliminary**: differences smaller than the spread between
seeds should not be read as effects.
""")

# =============================================================================== 13
md(r"""
## 13. Controller comparison results

The cells below read the saved experiment outputs. If the experiment has not been run, they print
**PENDING** instead of inventing numbers.
""")
code(r"""
EXP = ROOT / "results/ut04/experiments/full"
if not (EXP / "runs.csv").is_file():
    print("PENDING: run `python scripts/run_ut04_experiments.py --jobs 5` first.")
else:
    runs = pd.read_csv(EXP / "runs.csv")
    manifest = json.loads((EXP / "experiment_manifest.json").read_text())
    print(f"{len(runs)} completed runs; failures: {manifest['failures']}")
    cols = ["mean_waiting_time_s", "mean_time_loss_s", "mean_lane_queue_veh", "max_lane_queue_veh",
            "trips_completed", "vehicles_running_at_end", "teleports", "collisions", "switches_applied",
            "forecast_valid_pct_after_warmup", "reactive_fallback_pct"]
    order = ["fixed", "reactive", "predictive", "cooperative", "predictive_raw"]
    table = runs.groupby(["scenario", "mode"])[cols].mean().round(2)
    table = table.reindex([(s, m) for s in ["low", "medium", "high", "asymmetric"] for m in order
                           if (s, m) in table.index])
    display(Markdown("**Mean over evaluation seeds** (per-seed values in `runs.csv`)"))
    display(table)
""")
code(r"""
if (EXP / "comparison.png").is_file():
    display(Image(filename=str(EXP / "comparison.png")))
else:
    print("PENDING: comparison plot not generated yet.")
""")
code(r"""
if (EXP / "paired_vs_fixed.csv").is_file():
    paired = pd.read_csv(EXP / "paired_vs_fixed.csv")
    agg = paired.groupby(["scenario", "mode"]).agg(
        delta_wait_mean=("delta_mean_waiting_time_s", "mean"),
        delta_wait_min=("delta_mean_waiting_time_s", "min"),
        delta_wait_max=("delta_mean_waiting_time_s", "max"),
        delta_loss_mean=("delta_mean_time_loss_s", "mean"),
        seeds_wait_better=("delta_mean_waiting_time_s", lambda x: int((x < 0).sum())),
        n=("seed", "count")).round(2)
    display(Markdown("**Paired differences against fixed time** (negative = lower waiting / loss than fixed time "
                     "on the same routes; `seeds_wait_better` counts seeds out of `n`)"))
    display(agg)
else:
    print("PENDING")
""")
md(r"""
**How to read these results.** A controller "improves" traffic only where the paired difference is
negative for every seed in a scenario.

**Measured findings (evaluation seeds 50–52, 60 runs, 0 failures).**

- All three adaptive agents had lower mean waiting time than fixed time on every seed in low, high and
  asymmetric demand. The gain grows with congestion: about −22 % to −31 % in `high`.
- In medium demand the gain is small (−3 % to −7 %), and predictive was worse on one seed.
- In `low` demand all adaptive modes behaved identically. Forecasts and messages never changed a
  decision there.
- The ranking *between* reactive, predictive and cooperative changes from seed to seed. Three seeds
  cannot show that prediction or cooperation beats the reactive agent.
- Forecasts were `VALID` in 100 % of agent-epochs after warm-up in every run.
- Safety, high demand:
  - fixed time had 2 teleports and 2 collisions;
  - cooperative had 1 collision (permissive left turn at J2, after a legal yellow and all-red);
  - the other adaptive runs had none.
  - The causes are not established.

Full tables: `docs/ut04/UT04_Demo_Guide.md` §7.
""")

# =============================================================================== 14
md(r"""
## 14. Limitations and future reinforcement learning

**Limitations (measured or by design).**

- **Truncate-only control.** Extending a green beyond 30 s would push the lane signal states outside
  the forecaster's training support, so the program's 30 s remains the maximum. A heavily loaded
  direction can gain *more frequent* greens, but never *longer* ones.
- **Forecast semantics.** The model assumes the fixed plan continues and cannot evaluate the effect of
  an action. Adaptive control also creates truncated greens, which were never seen in training.
  Forecast *validity* (the input contract) is monitored. Forecast *accuracy* under adaptive control is
  **not** yet measured.
- **Untuned heuristics.** $\theta$, $\lambda$, $\beta$, $\gamma$ and the spill ratio are conservative
  defaults, not optimised values.
- **Few seeds.** Three evaluation seeds per scenario; effects smaller than the seed spread are
  inconclusive.
- **Safety.** The 3-s yellow and 2-s all-red come from UT-01 and are not universally validated. More
  frequent transitions mean more exposure of permissive left-turners, which were involved in both
  earlier high-demand collisions.
- **Completed-trip metrics** ignore vehicles still in the network at the end. Their count is reported
  next to the metrics.

**Towards reinforcement learning.** The prototype already provides what an RL agent needs:

- a verified observation vector $o_i(t)$;
- a safe discrete action space {HOLD, SWITCH};
- an independent safety shield (the supervisor), which would keep an RL agent's exploration legal;
- per-epoch logging;
- a deterministic simulator loop with matched seeds.

A future agent could learn $\pi(a \mid o_i)$, for example DQN or a multi-agent actor-critic, with reward
equal to the negative stopped vehicles or the time loss. It would replace only the `Policy` class. The
forecaster could be retrained on adaptive-control data so that its forecasts become action-aware.
""")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", action="store_true")
    a = ap.parse_args()
    nb = nbf.v4.new_notebook()
    nb["cells"] = cells
    nb["metadata"]["kernelspec"] = {"name": "python3", "display_name": "Python 3", "language": "python"}
    NOTEBOOK.parent.mkdir(parents=True, exist_ok=True)
    if a.execute:
        from nbconvert.preprocessors import ExecutePreprocessor
        ExecutePreprocessor(timeout=900, kernel_name="python3").preprocess(nb, {"metadata": {"path": str(NOTEBOOK.parent)}})
    nbf.write(nb, NOTEBOOK)
    print(f"wrote {NOTEBOOK} ({len(cells)} cells, executed={a.execute})")


if __name__ == "__main__":
    sys.exit(main())
