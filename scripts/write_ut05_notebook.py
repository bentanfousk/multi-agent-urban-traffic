"""Write notebooks/UT05_Extended_Scenarios.ipynb (UT-05 notebook).

Same style as UT-04: all operational code lives in src/ut05/ (and the reused src/multi_agent/);
the notebook only inspects, reads saved results and plots. Any missing result prints PENDING.

Usage:
    python scripts/write_ut05_notebook.py            # write only
    python scripts/write_ut05_notebook.py --execute  # write and execute in place
"""

import argparse
import sys
from pathlib import Path

import nbformat as nbf

PROJECT_ROOT = Path(__file__).resolve().parent.parent
NOTEBOOK = PROJECT_ROOT / "notebooks" / "UT05_Extended_Scenarios.ipynb"
cells = []


def md(text):
    cells.append(nbf.v4.new_markdown_cell(text.strip("\n")))


def code(text):
    cells.append(nbf.v4.new_code_cell(text.strip("\n")))


# =============================================================================== 0
md(r"""
# UT-05 — Extended Scenarios: Emergency Vehicles, Pedestrians, and a Shielded RL Agent

**Project:** Intelligent Multi-Agent Traffic Management · **Work unit:** UT-05

UT-04 delivered four intersection agents (J1–J4), a frozen UT-03 queue forecaster, advisory
neighbour messages and an independent safety supervisor. UT-05 adds three scenarios on top of it.
UT-04 files are not modified: every extension is a subclass or a new file.

| Part | Scenario | New controller | Compared with | Network |
|---|---|---|---|---|
| A | Ambulances crossing 2 junctions, medium & high demand | `priority` (cooperative + emergency rule + EXTEND) | `cooperative` (+ fixed, reactive for context) | UT-01 grid |
| B | Pedestrians on guessed sidewalks and crossings, 2 demand levels | `ped_coop` (cooperative + pedestrian rules) | `cooperative` (ped-unaware), fixed | copy in `network/ut05_peds/` |
| C | Learning agent | Double DQN shared by 4 agents, full UT-05 world (vehicles, ambulances, pedestrians), shield = full supervisor chain; v1 tabular superseded | fixed, cooperative, full_rules, always_switch | ut05_peds |

**How to read the results.** Every comparison is **paired**: the same route/person file and the same
SUMO seed for every controller (SHA-256 checked). Evaluation seeds are 50–54 (A, B) and training
seeds are 60–69 (C only). Seed 47 is the development seed. Each table shows the mean and the
[min–max] range over seeds. An effect is called **CLEAR** only when every seed moves in the same
direction *and* the mean change is larger than the baseline's seed spread. It is called
**CONSISTENT** when every seed moves in the same direction but the change is smaller than that
spread. Anything else is **NO CLEAR DIFFERENCE**. Every verdict table also shows `seeds_improved` ("k/n": seeds where the mode beat the baseline; lower is better for every metric used) and `direction` (better/worse on average), because a CLEAR label alone does not say which way.
""")
code(r"""
import sys, json
sys.dont_write_bytecode = True
from pathlib import Path
ROOT = Path.cwd().resolve().parent if Path.cwd().name == "notebooks" else Path.cwd().resolve()
for p in (ROOT / "src", ROOT / "scripts"):
    sys.path.insert(0, str(p))
import pandas as pd
import matplotlib.pyplot as plt
from IPython.display import display
from ut05 import report
from ut05.report import load, mean_range_table, verdict, vetoes_table
pd.set_option("display.width", 200); pd.set_option("display.max_columns", 30)
R = ROOT / "results" / "ut05"
print("project root:", ROOT)
""")

# =============================================================================== 1
md(r"""
## 1. What is reused from UT-04

| UT-04 component (unchanged) | How UT-05 uses it |
|---|---|
| `multi_agent.agent.IntersectionAgent` | used as is for all UT-05 modes (the policy object is swapped) |
| `multi_agent.policies.CooperativePolicy` | parent of `PriorityPolicy` and `PedCooperativePolicy` |
| `multi_agent.safety.SignalSafetySupervisor` | parent of `EmergencySafetySupervisor` → `PedestrianSafetySupervisor`; all 13 UT-04 checks still run first |
| `multi_agent.prediction.FrozenForecastAdapter` + UT-03 package | unchanged; its statuses and the reactive fallback are logged |
| `multi_agent.communication.CommunicationBroker` | unchanged for neighbour messages; `EmergencyBroker` subclass carries ETA messages with the same 1-epoch delay |
| `multi_agent.perception.TraciPerception` | parent of `AliasPerception` (physical → logical lane IDs) |
| `multi_agent.coordinator.SimulationCoordinator` | parent of `ExtendedCoordinator` (same loop and same order, plus hooks) |
| `multi_agent.metrics.MetricsCollector` | unchanged: `decisions.csv`, `queue_samples.csv`, `summary.json` |
| UT-01 route generator and SUMO command | unchanged; UT-04 route files for seeds 50–52 are read, never rewritten |

New code is in `src/ut05/` (`config`, `routes`, `emergency`, `pedestrians`, `rl`, `coordinator`,
`analysis`, `report`) and `scripts/run_ut05_*.py`, `scripts/build_ut05_peds_network.py`.
""")
code(r"""
from ut05.config import UT05Config, MODES
cfg = UT05Config()
print("modes:", MODES)
print({k: v for k, v in cfg.as_dict().items() if k in ("min_green_s", "max_green_s", "decision_interval_s",
      "switch_threshold_veh", "coop_block_weight", "coop_release_weight", "max_emergency_green_s", "eta_horizon_s",
      "ped_weight", "ped_max_wait_s", "ped_speed_mps")})
""")

# =============================================================================== 2
md(r"""
## 2. Scenario A — Emergency vehicles

### 2.1 Setup
Each UT-01 route file (medium = 1200 veh/h, high demand) gets 8 ambulances at fixed times
(600, 900, …, 2700 s). They use 4 routes that each cross **two** signalised junctions. The vType has
`vClass="emergency"` and is drawn red. There is no blue-light device, so ambulances obey the signals,
and with **one lane per direction they cannot overtake**. The signals help only by turning green in
time and by flushing the queue in front of the ambulance.
""")
code(r"""
from ut05.routes import ambulance_schedule, AMBULANCE_TYPE
print("vType:", AMBULANCE_TYPE)
display(pd.DataFrame(ambulance_schedule(), columns=["depart_s", "vehicle", "od", "edges"]))
""")
md(r"""
### 2.2 Rule added (`src/ut05/emergency.py`)

**Perception** (coordinator, every 10 s): ambulances on each junction's own incoming lanes
(`vehicle.getVehicleClass`, `getLanePosition`, `getSpeed`, `getRoute`, `getRouteIndex`).

**Policy `priority`** = cooperative, except when an ambulance is relevant:

| Situation at epoch t | Request |
|---|---|
| ambulance on own lane, its approach is **red** | SWITCH (`emergency_preempt_local`) |
| ambulance on own lane, approach **green**, green would end before t+10 | **EXTEND** (`emergency_extend_local`) |
| ambulance on own lane, approach green, green lasts past t+10 | HOLD |
| no local ambulance, but an upstream **ETA message** says it arrives within 40 s | same rule for the lane it will use (`..._eta`) |

**ETA message** `ut05.emergency_eta.v1` (sender, receiver, t, vehicle, arrival lane, ETA). The
upstream agent sends it, the `EmergencyBroker` delivers it one epoch later, and it is advisory only.

**Supervisor `EmergencySafetySupervisor`.** HOLD and SWITCH go through the 13 UT-04 checks
unchanged, so min green, own yellow and all-red still apply. EXTEND has its own ordered checks:
`extend_not_allowed_in_mode`, `agent_in_fallback`, `unexpected_program`, `not_in_green_phase`
(a yellow or all-red is never stretched), `state_mismatch`, `timing_inconsistent`,
`off_decision_grid`, `duplicate_command`, `incident_lock`, `no_confirmed_emergency` (the
**coordinator's** ground truth must confirm an ambulance for that green, not the agent's claim),
`max_emergency_green` (cap 60 s) and `extension_not_needed`. An approved EXTEND sends
`trafficlight.setPhaseDuration(tls, 10)`. A probe (SUMO 1.28) confirmed that this moves the next
switch, does not reset the spent duration, and lets the full yellow and all-red follow. At T+1 the
supervisor checks that the next switch is T+10, otherwise the junction drops to FALLBACK_FIXED.

**Expected forecaster behaviour.** A green held past 30 s, and the long red it causes on the other
approach, are outside the forecaster's training support. The status becomes
`UNSUPPORTED_SIGNAL_STATE`, the policy falls back to reactive scoring, and this is logged.
""")
md("### 2.3 Experiment and results\n`python scripts/run_ut05_emergency.py --jobs 6` → medium + high × seeds 50–54 × {fixed, reactive, cooperative, priority} = 40 runs of 4200 s.")
code(r"""
A = load(R / "emergency" / "full" / "runs.csv")
AMB = load(R / "emergency" / "full" / "ambulances.csv")
if A is not None and AMB is not None:
    # total_time_s = insertion delay + travel time (computed from the saved per-ambulance rows)
    AMB["total_time_s"] = AMB["depart_delay_s"] + AMB["travel_time_s"]
    tot = AMB.groupby(["scenario", "seed", "mode"])["total_time_s"].mean().rename("amb_total_time_s").reset_index()
    A = A.merge(tot, on=["scenario", "seed", "mode"], how="left")
if A is not None:
    print(f"{len(A)} completed runs; ambulances completed per run: {sorted(A['amb_completed'].unique())}; "
          f"verification failures: {int(A['verification_failures'].sum())}")
    cols = ["amb_travel_time_s", "amb_depart_delay_s", "amb_total_time_s", "amb_stops", "amb_time_stopped_s",
            "others_mean_time_loss_s", "others_mean_waiting_s", "emergency_holds", "event_forecast_fallback_pct",
            "event_unsupported_pct", "collisions"]
    display(mean_range_table(A, cols, ["scenario"], ["fixed", "reactive", "cooperative", "priority"]))
""")
code(r"""
if A is not None:
    V = pd.DataFrame([x for m in ["amb_travel_time_s", "amb_total_time_s", "amb_stops", "amb_time_stopped_s", "others_mean_time_loss_s",
                                  "others_mean_waiting_s", "event_forecast_fallback_pct"]
                      for x in verdict(A, m, "priority", "cooperative", ["scenario"])])
    display(V)
    fig = report.emergency_figure(A); plt.show()
""")
md("**Per-ambulance view** (all 8 ambulances × 5 seeds per cell):")
code(r"""
if AMB is not None:
    display(AMB.groupby(["scenario", "mode"])[["travel_time_s", "depart_delay_s", "total_time_s", "stops", "time_stopped_s"]]
            .describe(percentiles=[.5]).round(1).loc[:, (slice(None), ["mean", "50%", "max"])])
    print("largest insertion delays:")
    display(AMB.sort_values("depart_delay_s", ascending=False).head(3)[
        ["scenario", "seed", "mode", "vehicle", "depart", "depart_delay_s", "travel_time_s", "total_time_s", "stops"]])
""")
md(r"""
**Why did one ambulance wait 83 s to enter (priority, high demand, seed 53)?** `ambulance_07` is
scheduled at 2700 s on S2→J4→J2→N2, so it enters on S2_to_J4, the NS approach of J4. At that time J4
was serving `ambulance_06` (E2→J4→J3→W2, EW approach). `ambulance_06` was stuck in a 20–30 vehicle
single-lane queue on E2_to_J4 that it cannot overtake. J4 repeated the same pattern: hold EW up to
the 60 s cap (`max_emergency_green` veto), give NS its minimum green, then pre-empt back to EW. The
NS entry lane S2_to_J4 filled to 38 vehicles, which is a full 293 m lane, so SUMO could not insert
`ambulance_07` until a gap opened. Under cooperative control the same lane held 0–6 vehicles.

This is a real weakness of the priority rule. The 60 s cap applies **per green, not per ambulance
or per approach**, so one blocked ambulance can starve the cross street, including a second
ambulance. A fix such as a per-approach starvation budget or a "pre-emption budget" per ambulance
is not implemented.
""")
code(r"""
base = R / "emergency" / "full" / "high" / "seed_53"
if (base / "priority" / "decisions.csv").is_file():
    q = {m: pd.read_csv(base / m / "queue_samples.csv").set_index("sim_time_s") for m in ["cooperative", "priority"]}
    win = range(2600, 2801, 20)
    display(pd.DataFrame({f"S2_to_J4 queue ({m})": q[m].loc[list(win), "S2_to_J4_0"] for m in q} |
                         {f"E2_to_J4 queue ({m})": q[m].loc[list(win), "E2_to_J4_0"] for m in q}).T)
    D = pd.read_csv(base / "priority" / "decisions.csv")
    D = D[(D["agent"] == "J4") & D["sim_time_s"].between(2600, 2790)]
    display(D[["sim_time_s", "green_group", "green_elapsed_s", "requested", "policy_reason", "veto", "applied"]]
            .reset_index(drop=True))
else:
    report.pending(base / "priority" / "decisions.csv")
""")
md("**Supervisor vetoes** (mean per run) — `requested ≠ approved ≠ applied`:")
code(r"""
if A is not None:
    display(vetoes_table(A, ["scenario"]))
""")
md(r"""
**The fallback in action.** Below is the emergency log of one priority run (high demand, seed 50).
It shows ETA-based pre-emption at the downstream junction, EXTEND requests, and the forecast
status switching to `UNSUPPORTED_SIGNAL_STATE` while a green is held.
""")
code(r"""
f = R / "emergency" / "full" / "high" / "seed_50" / "priority" / "emergency_events.csv"
if f.is_file():
    E = pd.read_csv(f)
    show = ["sim_time_s", "agent", "vehicle", "source", "group", "dist_m", "eta_s", "green_group", "green_elapsed_s",
            "remaining_green_s", "requested", "policy_reason", "approved", "veto", "forecast_status", "fallback_reason"]
    print("requests by policy reason:", E["policy_reason"].value_counts().to_dict())
    print("forecast status while an ambulance was relevant:", E["forecast_status"].value_counts().to_dict())
    display(E[E["vehicle"] == E["vehicle"].iloc[0]][show].head(20))
    D = pd.read_csv(f.parent / "decisions.csv")
    print("whole run, forecast status counts:", D["forecast_status"].value_counts().to_dict())
else:
    report.pending(f)
""")
md("### 2.4 Honest reading")
code(r"""
if A is not None:
    for _, v in V.iterrows():
        print(f"- {v['scenario']:<6} {v['metric']:<28} priority - cooperative = {v['mean_delta']:+.1f} "
              f"(per-seed {v['delta_min']:+.1f} .. {v['delta_max']:+.1f}; cooperative seed spread {v['baseline_seed_spread']:.1f}) -> {v['verdict']}")
""")
md(r"""
- The ambulance gains come from two mechanisms that the log shows directly. A red approach is
  pre-empted (subject to min green and the full yellow/all-red), and the downstream junction is
  pre-cleared by the ETA message.
- Single-lane roads cap the benefit. When the queue in front of the ambulance is long (high demand),
  the ambulance still stops, because nothing can make the cars ahead disappear faster than they
  discharge.
- Other traffic: see the verdict rows for `others_*`. Where they say NO CLEAR DIFFERENCE, we do
  **not** claim a cost or a benefit for everyone else.
- The forecast fallback is a feature here. The forecaster is only valid for the signal timings it
  was trained on. Holds push it out of support, it says so, and the agent decides on observed
  queues for those epochs.
- Collisions also appear in fixed-time runs at high demand (SUMO `collision.action=warn` on
  permissive left turns, as in UT-02/UT-04). They are not caused by the emergency rule.
""")

md(r"""
### 2.5 Scenario 3 close-up: other traffic at high demand, and green holds per ambulance
Per-seed other-traffic delay (all non-ambulance completed trips) for priority vs cooperative at high
demand, then the number of ambulances per run next to the number of green holds (EXTEND commands
actually applied).
""")
code(r"""
if A is not None:
    H = A[(A["scenario"] == "high") & A["mode"].isin(["cooperative", "priority"])]
    display(H.pivot(index="seed", columns="mode", values=["others_mean_time_loss_s", "others_mean_waiting_s", "others_trips"]).round(1))
    display(pd.DataFrame([x for m in ["others_mean_time_loss_s", "others_mean_waiting_s"]
                          for x in verdict(A[A["scenario"] == "high"], m, "priority", "cooperative", ["scenario"])]))
HO = load(R / "emergency" / "full" / "holds_by_run.csv")
if HO is not None:
    P = HO[HO["mode"] == "priority"]
    display(P[["scenario", "seed", "ambulances_scheduled", "ambulances_completed", "ambulances_with_a_hold", "green_holds",
               "holds_per_ambulance", "max_emergency_green_vetoes"]].sort_values(["scenario", "seed"]).reset_index(drop=True))
    display(P.groupby("scenario")[["ambulances_completed", "ambulances_with_a_hold", "green_holds", "holds_per_ambulance"]]
            .agg(["mean", "min", "max"]).round(2))
""")
md(r"""
One green hold = one 10 s extension. A run with 8 ambulances at high demand needs several holds per
ambulance, because the queue ahead of an ambulance on a single lane takes more than one epoch to
clear. `max_emergency_green_vetoes` counts requests refused by the 60 s cap.
""")

# =============================================================================== 3
md(r"""
## 3. Scenario B — Pedestrians

### 3.1 Setup
`python scripts/build_ut05_peds_network.py` runs netconvert on the **unchanged** UT-01 plain files
with `--sidewalks.guess --crossings.guess` and writes a separate copy in `network/ut05_peds/`. The
script checks that the 48 vehicle connections and link indices are identical to UT-01. The only
change is that the road lane is now `_1`, because the sidewalk is `_0`. It then writes a 2-group,
6-phase program with the UT-04 timing (30/3/2 s). Each crossing is green together with the parallel
vehicle green and red in every yellow and all-red phase. Turning vehicles that cross a green
crossing get `g` (they must yield).

**Making UT-04 code accept it without editing it.**
- `load_peds_network()` runs the same cross-checks as `load_topology()`. It classifies phases on the
  vehicle links only (crossing links are checked separately) and accepts 16-character state strings.
- Agents, policies, messages and the frozen forecaster keep the **logical** UT-04 lane IDs
  (`N1_to_J1_0`). `AliasPerception` reads SUMO's physical lane `N1_to_J1_1` and returns it under the
  logical ID. Because the vehicle link indices did not change, the forecaster's lane–signal
  reconstruction stays correct, so the forecaster is **not** UNSUPPORTED here (see the
  `forecast_valid_pct_after_warmup` column below).
- `getControlledLanes` also returns walking areas. These are ignored when checking the vehicle mapping.
""")
code(r"""
try:
    from ut05.pedestrians import load_peds_network
    NET = load_peds_network()
    j1 = NET.topology["J1"]
    print("J1 phases:"); [print(f"  {p.index} {p.name:<10} {p.duration_s:>2}s {p.state} ({p.kind}, {p.group})") for p in j1.phases]
    print("J1 crossings:"); [print(f"  {c.edge} link {c.link_index} {c.length_m} m, crosses {c.crossed_arm} arm, green with {c.served_group}") for c in NET.crossings["J1"]]
    print("alias examples:", dict(list(NET.alias.items())[:4]))
except Exception as exc:
    print("PENDING: pedestrian network not built:", exc)
""")
md(r"""
### 3.2 Rules added (`src/ut05/pedestrians.py`)

Perception every 10 s (`PedestrianMonitor`): persons **on** each crossing
(`edge.getLastStepPersonIDs(':J1_c0')`) and persons **waiting** for it on either walking area
(`person.getNextEdge == crossing` and speed < 0.1). The maximum waiting time comes from
`person.getWaitingTime`.

| Rule | Where | Effect |
|---|---|---|
| never cut a green while a pedestrian is on a crossing that this green serves | supervisor, after all UT-04 checks | veto `ped_on_crossing` |
| minimum green ≥ max(min_green, crossing length / 1.2 m/s) when pedestrians wait for it | supervisor | veto `ped_min_green`; **non-binding here**: 6.4 m / 1.2 = 5.3 s < 10 s min green |
| waiting score of the red group += w_p × waiting pedestrians | policy `ped_coop` | pedestrians count as demand |
| force SWITCH if a pedestrian waited ≥ X s | policy `ped_coop` | reason `ped_max_wait`, still reviewed by the supervisor |

X = 30 s was chosen on development seed 47. The longest pedestrian wait seen there was 40 s (the red
can never exceed 37 s plus the decision delay, because agents only shorten greens), so X = 60 s
could never fire. Defaults are w_p = 1 and X = 30 s.
""")
md("### 3.3 Experiment and results\n`python scripts/run_ut05_peds.py --jobs 5` → 2 pedestrian levels (≈400 and 1200 persons/h) × seeds 50–54 × {fixed, cooperative, ped_coop}, medium vehicle demand, 4200 s.")
code(r"""
B = load(R / "peds" / "full" / "runs.csv")
if B is not None:
    cols = ["ped_wait_mean_s", "ped_wait_p95_s", "ped_time_loss_mean_s", "veh_wait_mean_s", "veh_time_loss_mean_s",
            "cuts_with_peds_on_crossing", "ped_on_crossing_vetoes", "ped_min_green_vetoes", "emergency_braking",
            "collisions", "forecast_valid_pct_after_warmup"]
    display(mean_range_table(B, cols, ["ped_level"], ["fixed", "cooperative", "ped_coop"]))
    VB = pd.DataFrame([x for m in ["ped_wait_mean_s", "ped_wait_p95_s", "veh_wait_mean_s", "cuts_with_peds_on_crossing"]
                       for x in verdict(B, m, "ped_coop", "cooperative", ["ped_level"])])
    display(VB)
    fig = report.peds_figure(B); plt.show()
""")
md("### 3.4 Weight sweep: the pedestrian–vehicle trade-off\n`python scripts/run_ut05_peds.py --sweep --jobs 5` → high pedestrian level, seeds 50–52, w_p ∈ {0, 1, 3, 6} with X = 30 s, plus X ∈ {20, 60} with w_p = 1, plus the ped-unaware cooperative baseline.")
code(r"""
S = load(R / "peds" / "sweep" / "runs.csv")
if S is not None:
    fig, g = report.tradeoff_figure(S); plt.show()
    display(g.round(2))
    rows = []
    for d in sorted((R / "peds" / "sweep" / "high").glob("seed_*/*/decisions.csv")):
        D = pd.read_csv(d); m = D[D["policy_reason"] == "ped_max_wait"]
        rows.append({"variant": d.parent.name, "seed": d.parent.parent.name, "ped_max_wait_requests": len(m),
                     "applied_SWITCH": int((m["applied"] == "SWITCH").sum()),
                     "vetoed_natural_end": int((m["veto"] == "natural_end_of_green").sum()),
                     "vetoed_ped_on_crossing": int((m["veto"] == "ped_on_crossing").sum())})
    print("Did the forced switch (X) ever change anything?")
    display(pd.DataFrame(rows).groupby("variant").mean(numeric_only=True).round(1))
""")
md(r"""
### 3.5 Who ends a green while people are on the crossing: agents or the program?
`python scripts/run_ut05_peds.py --recheck --jobs 5` re-runs the main comparison deterministically
into `results/ut05/peds/recheck/`, with one addition. At **every** green termination (1 s
resolution) it records whether an agent command or the program's 30 s timeout ended the green, and
how many people were on the crossings that this green serves. Control is unchanged, and the first
table checks that the recheck reproduces the original runs.
""")
code(r"""
RC = load(R / "peds" / "recheck" / "runs.csv")
if RC is not None and B is not None:
    chk = B.merge(RC, on=["ped_level", "seed", "mode"], suffixes=("", "_recheck"))
    same = all((chk[m] == chk[m + "_recheck"]).all() for m in ["ped_wait_mean_s", "veh_wait_mean_s", "switches_applied",
                                                                 "cuts_with_peds_on_crossing"])
    print(f"recheck reproduces the original {len(chk)} runs exactly: {same}")
    rows = []
    for _, r in RC.iterrows():
        sm = json.loads((R / "peds" / "recheck" / r["ped_level"] / f"seed_{r['seed']}" / r["mode"] / "summary.json")
                        .read_text(encoding="utf-8"))["pedestrian_monitor"]
        rows.append({"ped_level": r["ped_level"], "seed": r["seed"], "mode": r["mode"], **sm})
    GE = pd.DataFrame(rows)
    GE.to_csv(R / "peds" / "recheck" / "green_ends_by_run.csv", index=False)
    show = ["agent_green_ends", "agent_green_ends_with_peds_on_crossing", "program_green_ends",
            "program_green_ends_with_peds_on_crossing"]
    display(mean_range_table(GE, show, ["ped_level"], ["fixed", "cooperative", "ped_coop"]))
    display(B.groupby(["ped_level", "mode"])["cuts_with_peds_on_crossing"].agg(["mean", "min", "max"]).rename(
        columns=lambda c: f"agent cuts, person on crossing at decision time: {c}"))
""")
md("### 3.6 Honest reading")
code(r"""
if B is not None:
    for _, v in VB.iterrows():
        print(f"- ped level {v['ped_level']:<4} {v['metric']:<28} ped_coop - cooperative = {v['mean_delta']:+.2f} "
              f"(per-seed {v['delta_min']:+.2f} .. {v['delta_max']:+.2f}; spread {v['baseline_seed_spread']:.2f}; "
              f"improved {v['seeds_improved']}) -> {v['verdict']}")
""")
md(r"""
- **Safety claim, stated precisely: under `ped_coop`, agents never cut a crossing that is in use.**
  Agent cuts with a person on the served crossing at decision time drop from about 20 (high) and
  7 (low) per run under cooperative to **0 on every seed**. The supervisor's `ped_on_crossing` veto
  does this. The program endings are shown next to it in §3.5: the fixed 30 s timeout still ends
  greens while people are on the crossing in **every** mode, fixed time included, because the
  veto only applies to agent commands. People already on a 6.4 m crossing get 3 s yellow + 2 s
  all-red to finish, and SUMO vehicles yield to them. So the claim is "agents do not make it
  worse", not "no green ever ends with a person on the crossing".
- The 1 s-resolution check agrees. `agent_green_ends_with_peds_on_crossing` (people on the crossing
  at the first yellow step) is 0 on every seed under `ped_coop`, against about 16 (high) and 4 (low)
  per run under cooperative. These cooperative counts differ from the decision-time counts above
  because they are measured one second later. Program timeouts end about 76–94 greens per run with
  people on the crossing at high pedestrian demand, in all three modes.
- Pedestrian *waiting* in the main comparison (w_p = 1, X = 30 s): see the verdict rows. Where they
  say NO CLEAR DIFFERENCE, nothing is claimed. Agents only shorten greens, so pedestrian waits are
  already bounded by the 70 s cycle.
- **The sweep shows no trade-off curve.** On these three seeds, raising w_p lowers pedestrian **and**
  vehicle waiting together. More pedestrian weight means more switching and shorter greens, and at
  medium vehicle demand short greens also help cars (the same effect as §4 and §4.2). A real
  trade-off is expected only at high vehicle demand, which was not run.
- **X = 30 s never changes an action.** A pedestrian waits 30 s only when the opposite green is
  already at 30 s, and the program ends it anyway: every request is vetoed `natural_end_of_green`.
  X = 20 does bind.
""")

# =============================================================================== 4
md(r"""
## 4. Scenario C — Reinforcement learning (v1 history, then v2 in §4.3)

**Design** (`src/ut05/rl.py`). One tabular Q-table is shared by the 4 agents.
- **State**: (bucket of vehicles on green lanes, bucket of stopped vehicles on red lanes,
  green-elapsed bucket, ambulance flag ∈ {none, on green, on red}), with buckets 0/1–2/3–5/6–10/11–20/21+.
- **Actions**: HOLD or SWITCH.
- **Shield**: the UT-04 supervisor (+ EXTEND rules) reviews every request. A vetoed SWITCH is not
  executed, and Q is updated with the **executed** action.
- **Reward**: −(stopped vehicles on own lanes + 5 × stopped ambulances) / 10 per epoch.
  There are no pedestrians on this network, so the w_p term is inactive.
- **Training**: 80 episodes of 1200 s (medium + ambulances), seeds 60–69 only, ε from 0.3 to 0.02,
  α = 0.1, γ = 0.9. libsumo could not be used (its DLL does not load here), so training runs over TraCI.
- **Evaluation**: held-out seeds 50–54 with the **same 1200 s horizon and route files** for RL
  (greedy), reactive, cooperative and priority.
""")
code(r"""
C = load(R / "rl" / "learning_curve.csv")
if C is not None:
    print(f"{len(C)} training episodes, Q states visited: {int(C['states_seen'].iloc[-1])}")
    fig = report.rl_figure(C); plt.show()
""")
code(r"""
EV = load(R / "rl" / "eval_runs.csv")
ORDER = ["reactive", "cooperative", "priority", "always_switch", "rl"]
if EV is not None:
    cols = ["mean_network_queue_veh", "mean_waiting_time_s", "mean_time_loss_s", "switches_applied", "switch_requests",
            "amb_travel_time_s", "amb_stops"]
    EV["horizon"] = "1200 s"
    display(mean_range_table(EV, cols, ["horizon"], ORDER))
    VC = pd.DataFrame([x for base in ["reactive", "cooperative", "always_switch"]
                       for m in ["mean_network_queue_veh", "mean_waiting_time_s"]
                       for x in verdict(EV, m, "rl", base, ["horizon"])])
    display(VC)
    print("shield vetoes (rl, per seed):", EV[EV["mode"] == "rl"][["seed", "shield_vetoes"]].to_dict("records"))
""")
md("**What did it learn?** Requests and executed actions of the greedy policy by green-elapsed time (held-out seed 50):")
code(r"""
f = R / "rl" / "eval" / "seed_50" / "rl" / "decisions.csv"
if f.is_file():
    D = pd.read_csv(f); G = D[D["green_group"].notna()]
    display(pd.crosstab(G["green_elapsed_s"], [G["requested"], G["applied"]], rownames=["green elapsed (s)"],
                        colnames=["requested", "applied"]))
    from ut05.rl import load_table
    T = load_table(R / "rl" / "q_table.json")
    pref = pd.Series({k: ("SWITCH" if v[1] > v[0] else "HOLD") for k, v in T.q.items() if k != ("transition",)})
    print("greedy action over visited states:", pref.value_counts().to_dict())
else:
    report.pending(f)
""")
md(r"""
**Honest reading.** This is a proof-of-concept. The verdict table above says whether the learned
policy is better than, worse than or indistinguishable from the hand-written rules on held-out
seeds. The crosstab shows what it actually learned. It requests SWITCH at almost every epoch and the
shield vetoes it until min green (`min_green` vetoes), so greens last about 15 s. That is the trivial
rule `always_switch`, which we added as a baseline **after** inspecting the policy, and the two are
indistinguishable on every metric. The fair conclusion is therefore: on medium demand and a
1200 s horizon, the shortest legal green beats the UT-04 hysteresis rule (θ = 4) on queues and
waiting. The learner found a weakness in our rule rather than a clever policy. This was **not**
tested at high demand, where a 5 s clearance every ~20 s wastes capacity, so it must not be
generalised. The point that carries over is architectural:
an untrusted learner plugged into the same agent slot cannot bypass min green, yellow, all-red or
the incident lock, and the shield vetoes show how often it tried.
""")

md(r"""
### 4.1 The same evaluation at HIGH demand
`python scripts/run_ut05_rl.py --eval --scenario high --jobs 5` uses the same protocol (held-out seeds
50–54, 1200 s, the same route files for every mode). The Q-table is the one trained on **medium**
demand and was not retrained. Note that over 1200 s at high demand many trips are not finished, so
`mean_network_queue_veh` (which covers every vehicle in the network) is the main metric and waiting
time is over completed trips only.
""")
code(r"""
EH = load(R / "rl" / "eval_runs_high.csv")
if EH is not None:
    EH["horizon"] = "1200 s, high"
    cols = ["mean_network_queue_veh", "mean_waiting_time_s", "trips_completed", "switches_applied", "switch_requests",
            "amb_travel_time_s", "amb_stops"]
    display(mean_range_table(EH, cols, ["horizon"], ORDER))
    VH = pd.DataFrame([x for mode in ["rl", "always_switch"] for base in ["reactive", "cooperative"]
                       for m in ["mean_network_queue_veh", "mean_waiting_time_s"]
                       for x in verdict(EH, m, mode, base, ["horizon"])])
    display(VH)
    for _, v in VH.iterrows():
        print(f"- {v['mode']:<13} vs {v['vs']:<11} {v['metric']:<24} {v['mean_delta']:+.2f} "
              f"(per-seed {v['delta_min']:+.2f} .. {v['delta_max']:+.2f}; spread {v['baseline_seed_spread']:.2f}) -> {v['verdict']}")
""")
md(r"""
**Reading.** At high demand the learned policy no longer equals `always_switch`. It applies about
half as many switches, because the high-queue states were rare in medium-demand training and their
Q-values are barely trained. Check the verdict rows before saying anything. With 5 seeds and the
large spread of high-demand queues, a difference only counts if the label says CLEAR or CONSISTENT.
""")

md(r"""
### 4.2 Does the trivial rule survive the full protocol?
`python scripts/run_ut05_always_switch.py --jobs 6` runs `always_switch` with the **exact UT-04
protocol**: 4200 s, low/medium/high/asymmetric, seeds 50–52, the UT-04 route files (no ambulances,
SHA-256 checked against `results/ut04/experiments/full/runs.csv`), and the same SUMO command and
config. Fixed, reactive and cooperative are the **existing UT-04 runs**, read and not re-run.
`always_switch` requests SWITCH at every epoch, so the unchanged UT-04 supervisor ends every green at
min green: 15 s greens and a 40 s cycle.
""")
code(r"""
AF = load(R / "always_switch_full" / "comparison_runs.csv")
if AF is not None:
    M = ["mean_waiting_time_s", "mean_time_loss_s", "mean_lane_queue_veh", "max_lane_queue_veh", "switches_applied",
         "collisions"]
    display(mean_range_table(AF, M, ["scenario"], ["fixed", "reactive", "cooperative", "always_switch"]))
    VA = pd.DataFrame([x for m in M if m != "switches_applied"
                       for x in verdict(AF, m, "always_switch", "cooperative", ["scenario"])])
    VA["_o"] = VA["scenario"].map({"low": 0, "medium": 1, "asymmetric": 2, "high": 3})
    VA = VA.sort_values(["_o", "metric"]).drop(columns="_o").reset_index(drop=True)
    display(VA)
    P = AF[AF["mode"].isin(["cooperative", "always_switch"])].pivot_table(
        index=["scenario", "seed"], columns="mode", values=["mean_waiting_time_s", "mean_time_loss_s", "max_lane_queue_veh"])
    for m in ["mean_waiting_time_s", "mean_time_loss_s", "max_lane_queue_veh"]:
        P[(m, "delta")] = P[(m, "always_switch")] - P[(m, "cooperative")]
    print("per-seed paired deltas (always_switch - cooperative):")
    display(P.round(2).sort_index(axis=1))
""")
md(r"""
**Reading.** Partly: the trivial rule wins below saturation and loses at saturation. At low, medium
and asymmetric demand, 15 s greens beat the UT-04 cooperative controller on every seed. Medium and
asymmetric are CLEAR (medium waiting ≈ 17.9 s vs 23.4 s); low is CONSISTENT on waiting. So the
learned policy in §4 is not an artefact of the 1200 s horizon: below saturation the θ = 4 hysteresis
keeps greens too long. At **high** demand the picture reverses. Time loss is CLEARLY worse on all 3
seeds, and the maximum lane queue reaches 38 vehicles (a full lane, against 27 for cooperative),
because a 5 s yellow + all-red every 20 s throws away a quarter of the cycle when queues never
empty. Mean waiting there shows no clear difference, and the collision counts (2.0 vs 0.3 per run)
are too few to rank. The honest message: our hand-written rule is mis-tuned for unsaturated
traffic, and the trivial rule is not a safe replacement under saturation. The forecaster- and
message-based cooperative controller keeps its value where it was designed to (high demand). With 3
seeds, these are indications, not proofs.
""")

md(r"""
### 4.3 RL v2: a DQN trained on the full UT-05 world

*RL v1 (§4–4.2: tabular, medium demand, base network) is superseded by v2. It stays above only as the
history of the "always switch" finding.*

**What is different.**
- **World**: the pedestrian network with vehicles (low/medium/high/asymmetric, drawn per episode),
  ambulances and pedestrians at the high level. **These numbers are not comparable to UT-04 or to
  §2–§4.2**, because the network and demand differ.
- **Agent**: Double DQN (27 → 64 → 64 → 3), parameters shared by the 4 agents. Actions are HOLD,
  SWITCH and EXTEND.
- **Shield**: the full supervisor chain (UT-04 + EXTEND + pedestrian checks). A vetoed request is
  executed as HOLD, and the update uses the executed action.
- **Observation**: per group, vehicles, stopped vehicles and forecast P = max(q, q̂) with a validity
  flag; neighbour spillback, release and ambulance ETA; signal state; ambulance and pedestrian features.
- **Reward**, fixed before training:
  `own = stopped + 1·waiting pedestrians + 10·stopped ambulances + 0.5·max stopped on one lane +
  insertion backlog on own entry edges`, and `r_i = −(own_i + 0.5·mean own_neighbours) / 20`.
- **Seeds**: training 60–69 (5 ambulances at random times in each episode), validation 70–73 ×
  medium/high, evaluation 50–54 (scenario-A ambulance schedule, never seen in training or validation).
- **Training never sees the late-demand period or the drain phase**: episodes end at 1800 s, so
  1800–3600 s and the drain after 3600 s appear only in evaluation.
- **Stopping rule**: validation every 80 episodes; stop after 4 checkpoints without improvement; keep
  the best checkpoint.
- **Ablations `rl_no_forecast` and `rl_no_messages`: future work.** They were not part of the final
  plan because of time. One ablation run was started by the original chain and aborted on a TraCI
  error, and its partial output is unused.
""")
code(r"""
RV = R / "rl_v2"
meta_f = RV / "rl" / "training_meta.json"
if meta_f.is_file():
    meta = json.loads(meta_f.read_text(encoding="utf-8"))
    print({k: meta[k] for k in ("episodes_trained", "stop_reason", "best_episode", "best_val_reward", "train_minutes",
                                "workers", "episode_s")})
    display(pd.read_csv(RV / "rl" / "validation.csv"))
    fig = report.rl_v2_figure(RV, variants=("rl",)); plt.show()
else:
    report.pending(meta_f)
""")
code(r"""
EVR = load(RV / "eval_runs.csv")
MODES5 = ["fixed", "cooperative", "full_rules", "always_switch", "rl"]
if EVR is not None:
    EVR = EVR[EVR["mode"].isin(MODES5)]
    print(f"{len(EVR)} evaluation runs (4200 s); routes identical across modes per (demand, seed): checked in analysis")
    cols = ["veh_wait_mean_s", "veh_time_loss_mean_s", "veh_wait_p95_s", "insertion_delay_mean_s", "amb_total_time_s",
            "amb_stops", "ped_wait_mean_s", "ped_wait_p95_s", "worst_lane_mean_queue_veh", "collisions"]
    for dem in ["low", "medium", "high", "asymmetric"]:
        print(f"--- demand {dem}")
        display(mean_range_table(EVR[EVR["demand"] == dem], cols, ["demand"], MODES5))
""")
code(r"""
VV = load(RV / "verdicts.csv")
if VV is not None:
    VM = VV[VV["comparison"] == "main"]
    key = ["veh_wait_mean_s", "veh_time_loss_mean_s", "amb_total_time_s", "ped_wait_mean_s", "worst_lane_mean_queue_veh",
           "insertion_delay_mean_s"]
    show = ["demand", "metric", "vs", "mean_delta", "delta_min", "delta_max", "baseline_seed_spread", "seeds_improved",
            "direction", "verdict"]
    for base in ["full_rules", "cooperative", "always_switch", "fixed"]:
        print(f"--- rl vs {base}")
        display(VM[(VM["vs"] == base) & VM["metric"].isin(key)][show].reset_index(drop=True))
""")
code(r"""
if EVR is not None:
    print("What the policy learned: applied SWITCH share of green decision epochs, and EXTEND use (mean per run)")
    display(EVR.groupby(["mode", "demand"])[["switch_rate", "switch_requested", "extend_requested", "extend_applied"]]
            .mean().round(3).unstack("demand"))
    print("Collisions, insertion delay and shield vetoes per mode (mean [min-max] over 4 demands x 5 seeds)")
    EVR["all"] = "all demands"
    display(mean_range_table(EVR, ["collisions", "insertion_delay_mean_s", "vehicles_waiting_insertion_at_end",
                                   "vetoes_total"], ["all"], MODES5))
    vt = vetoes_table(EVR.assign(scenario=EVR["demand"]), ["scenario"])
    display(vt[vt["mode"] == "rl"])
""")
md(r"""
#### Reading (RL v2)
All statements below are taken from the tables above, which use 5 evaluation seeds per demand and the same files for every mode.

- **Stopping point.** Validation peaked at episode **160** (reward −0.8165). The rule fired at 480
  episodes (4 checkpoints without improvement), and the episode-160 checkpoint is the one evaluated.
  Training reward kept rising after 160 (−0.89 → −0.65) while validation fell, which means
  over-fitting to the training seeds or plain DQN instability. A 320-episode cap would have kept
  the same checkpoint.
- **Vehicles.** RL had lower mean vehicle waiting and time loss than `full_rules` on **every seed at
  every demand level**. The gain is CLEAR at medium and asymmetric, and CONSISTENT at low and high
  (high has a huge seed spread). Against cooperative and fixed the picture is similar, with CLEAR or
  CONSISTENT labels except at high demand. Against `always_switch`, RL is better on all seeds at
  low, medium and asymmetric (CONSISTENT), with no clear difference at high.
- **Pedestrians.** RL waits are lower than `full_rules`, cooperative and fixed (mostly CLEAR), but
  higher than `always_switch`, which switches the most and therefore serves crossings most often
  (CLEAR or CONSISTENT, 0/5 seeds improved).
- **Ambulances are the price.** RL's ambulance total time is **worse than `full_rules`** at low,
  medium and asymmetric demand (0/5 seeds improved; CLEAR at low and asymmetric). RL requests EXTEND
  often (120–433 requests per run), but the shield refuses most of them (`no_confirmed_emergency`,
  266 per run). Only 3–7 holds are applied per run, against 10–124 for `full_rules`, so the learned
  policy does not do targeted emergency holds. At high demand there is no clear difference.
- **What it learned.** RL did **not** collapse to "always switch". Its applied-switch rate rises with
  demand: 0.20 (low), 0.30 (medium and asymmetric), 0.38 (high). The rule controllers sit at
  0.06–0.12, and `always_switch` at 0.41–0.44.
- **Shield.** About 760 vetoes per RL run. The main reasons are `min_green` (277),
  `no_confirmed_emergency` (266), `ped_on_crossing` (155) and `incident_lock` (32). The learner keeps
  asking for unsafe or unjustified actions, and the shield turns them into HOLD.
- **`full_rules` at high demand** is the worst mode on vehicle waiting (397 s, against 334 s for
  cooperative and 314 s for fixed). This matches the priority starvation weakness found in the audit
  (§2), now combined with the pedestrian vetoes.
- **Collisions and insertion delay.** Mean collisions per run are 2.6–3.3 for every mode, and
  insertion delay shows NO CLEAR DIFFERENCE anywhere. At high demand the mean insertion delay is
  14.7 s for RL against 22.1 s for `full_rules`, but within the seed spread.
- **High demand is gridlock for everyone.** On the pedestrian network every mode, fixed included, has 10–12 collisions per run and vehicle waits of 250–400 s. Of the 283 collisions in those 25 runs, 185 (65 %) involve a permissive left turn, 88 (31 %) are vehicle–pedestrian contacts on crossings, and 10 are other movements. Fixed time (no commands) has as many as RL (51 vs 58), so the collisions come from the SUMO network model, not from the controllers.
- **Bottom line.** On this world and these seeds, the learned controller beats every rule-based
  controller on vehicle and pedestrian delay, but it serves ambulances worse than the explicit
  emergency rule. A hybrid (RL for normal traffic, the rule-based emergency override on top) is the
  obvious next step. It was not tested.
""")

# =============================================================================== 5
md(r"""
## 5. Safety counters for scenarios 2–4

SUMO's own counters per run (`statistics.xml`), extracted to `results/ut05/safety_by_run.csv` by
`python scripts/ut05_followup_tables.py`. The values are mean [min–max] over seeds 50–54.
`emergency_braking` counts vehicles braking harder than their comfortable deceleration.
`collisions` are SUMO junction collisions with `collision.action=warn`.
""")
code(r"""
SF = load(R / "safety_by_run.csv")
if SF is not None:
    display(mean_range_table(SF, ["collisions", "emergency_braking", "emergency_stops", "teleports"], ["scenario"],
                             ["fixed", "reactive", "cooperative", "priority", "ped_coop"]))
    print("runs with >= 1 collision:", SF[SF["collisions"] > 0].groupby(["scenario", "mode"]).size().to_dict())
""")
md(r"""
No run had emergency braking, emergency stops or teleports. Collisions are rare (0–6 per 4200 s run).
They occur in every mode, fixed time included, at high vehicle demand and in the pedestrian
network, so they are not introduced by the priority or pedestrian rules. With 5 seeds and counts
this small, no mode can be ranked on collisions.
""")

md(r"""
**Collision breakdown.** `python scripts/ut05_collision_detail.py` writes
`results/ut05/collisions_detail.csv`, one row per SUMO collision in scenario 3 (high demand, all
modes) and in all pedestrian runs. Each movement is taken from the vehicle's route and the net's
connection table, and agent commands are taken from `decisions.csv` at that junction in the 15 s
before the collision.
""")
code(r"""
CD = load(R / "collisions_detail.csv")
if CD is not None:
    display(CD[["scenario", "seed", "mode", "time_s", "junction", "collider_type", "collider_movement", "victim_type",
                "victim_movement", "permissive_left_involved", "phase_at_collision", "s_into_phase",
                "agent_actions_prev_15s"]].fillna(""))
    print(f"{len(CD)} collisions; permissive left turn involved: {int(CD['permissive_left_involved'].sum())}; "
          f"agent SWITCH in previous 15 s: {int(CD['switch_prev_15s'].sum())}; EXTEND: {int(CD['extend_prev_15s'].sum())}; "
          f"emergency pre-emption: {int(CD['emergency_preempt_prev_15s'].sum())}; "
          f"vehicle-pedestrian: {int((CD['victim_type'] == 'DEFAULT_PEDTYPE').sum())}")
    display(CD.groupby(["scenario", "mode"]).size().rename("collisions").reset_index())
""")
md(r"""
Reading: the collisions are SUMO artefacts of **permissive left turns** on single-lane approaches.
Most are two left-turners from different approaches, often in the first seconds of a new phase,
when a left-turner from the previous phase is still inside the junction. They happen in fixed time
too. None follows an EXTEND or an emergency pre-emption. Two follow an ordinary agent SWITCH within
15 s, which is too few to separate from chance. The two vehicle–pedestrian collisions (one under
fixed, one under `ped_coop`) involve a vehicle going straight during all-red and a right-turner
during the vehicle's green. Neither involves an agent command in the previous 15 s.
""")

md(r"""
## 6. Six presentable test scenarios (one per team member)

| # | Name | One-line story | Command | Key metric | What you see |
|---|---|---|---|---|---|
| 1 | Rush hour baseline (UT-04) | Fixed time collapses at high demand; cooperative agents cope | `python scripts/run_multi_agent.py --mode cooperative --scenario high --seed 50 --gui --output results/ut05/demo_check/s1` (compare `--mode fixed`; `--output` keeps results/ut04 untouched) | mean waiting, UT-04 table | queues on fixed vs shorter with agents |
| 2 | Ambulance, normal traffic | The ambulance crosses 2 junctions; lights turn green ahead of it | `python scripts/run_ut05_emergency.py --demo --mode priority --scenario medium --seed 50` | ambulance travel time & stops (§2.3) | red vehicle; downstream light switches before it arrives |
| 3 | Ambulance, rush hour | Same at high demand: greens held past 30 s, forecast falls back and says so | `python scripts/run_ut05_emergency.py --demo --mode priority --scenario high --seed 50` | EXTEND count, fallback % during events | green held while the ambulance passes; log shows `UNSUPPORTED_SIGNAL_STATE` |
| 4 | Safe crossing | The supervisor refuses to cut a green while people are on the crossing | `python scripts/run_ut05_peds.py --demo --mode ped_coop --ped-level high --seed 50` (compare `--mode cooperative`) | `cuts_with_peds_on_crossing`, `ped_on_crossing` vetoes | pedestrians on the zebra; the green is not cut |
| 5 | Pedestrian weight sweep | Raising w_p was expected to trade car delay for pedestrian delay; measured: both went down (no trade-off at medium demand) | `python scripts/run_ut05_peds.py --sweep --jobs 5` | ped vs vehicle waiting per w_p (§3.4) | the plot |
| 6 | Learning agent with a shield | A DQN trained on all demand levels adapts its switching to demand, beats the rules on everyday traffic and pedestrians, the shield blocks ~760 unsafe requests per run, and the ambulance rule still wins → hybrid next | `python scripts/run_ut05_rl_v2.py --demo` (medium, seed 50, best checkpoint) | vehicle wait vs full_rules (medium 21.2 vs 26.5 s, CLEAR 5/5), switch rate 0.20→0.38 low→high, ambulance total time worse than full_rules (§4.3) | red ambulance with ring; live log of `rl_greedy` requests and vetoes |

## 7. Demo commands (sumo-gui)

Run from the project root. All six commands were launched in sumo-gui on 2026-11-10 with a short
`--end` and finished cleanly. The screenshots are under `results/ut05/*/demo/*/screenshots/`.

- **Fast-forward**: sumo-gui runs at full speed until `--begin`, then at `--gui-delay` ms per
  simulated second. The traffic before `--begin` is still simulated, so the scene is realistic.
  Ambulance demos default to `--begin 580`, 20 s before the first ambulance departs (600 s).
- **Ambulances**: bright red with a 30 m red ring (`vehicle.highlight`), and the camera follows each
  one. These are drawing-only changes (`setColor`, `setShapeClass`, `highlight`); vehicle size and
  physics are unchanged, so demo behaviour equals the experiment.
- **Pedestrian demo**: zoomed on J1 (`--focus`), fast-forwarded to 300 s.

```
python scripts/run_ut05_emergency.py --demo --mode priority    --scenario medium --seed 50 --end 1000          # scenario 2
python scripts/run_ut05_emergency.py --demo --mode priority    --scenario high   --seed 50 --end 1000          # scenario 3
python scripts/run_ut05_emergency.py --demo --mode cooperative --scenario high   --seed 50 --end 1000          # same traffic, no priority
python scripts/run_ut05_peds.py      --demo --mode ped_coop    --ped-level high  --seed 50 --end 900           # scenario 4
python scripts/run_ut05_peds.py      --demo --mode cooperative --ped-level high  --seed 50 --end 900           # ped-unaware
python scripts/run_ut05_rl_v2.py     --demo --demand medium --seed 50 --end 1000                               # scenario 6 (RL v2)
python scripts/run_ut05_rl.py        --demo --seed 50 --end 1200                                               # RL v1 (history)
python scripts/run_multi_agent.py --mode cooperative --scenario high --seed 50 --gui --output results/ut05/demo_check/s1   # scenario 1
```
Options: `--begin <s>`, `--gui-delay <ms>`, `--no-track` (emergency), `--focus J2` (pedestrians),
`--screenshot-at 620 640`. In sumo-gui, *View → Persons → exaggerate size* makes pedestrians
easier to see. Scenario 5 is a batch command (no GUI); its output is the plot in §3.4.

## 8. Limitations

- **Single-lane roads.** Ambulances cannot overtake, and SUMO has no blue-light behaviour here
  (by design). Pre-emption can only flush the queue ahead, which limits gains at high demand.
- **Decisions every 10 s** (UT-04 grid, enforced by `off_decision_grid`). An ambulance can wait up
  to ~10 s at a red before the next epoch, plus min green and the 5 s clearance.
- **Forecaster.** It is trained on fixed-time data only, so emergency holds make it UNSUPPORTED (as
  designed, logged). In the pedestrian network it is used through lane aliasing on a network it was
  never trained on (same geometry and links, but pedestrians present), so its accuracy there was not
  re-validated.
- **Pedestrian minimum-green rule is non-binding** (5.3 s < 10 s). The pedestrian network is
  netconvert-guessed (6.4 m crossings, no pedestrian-only phase, no countdown).
- **Pedestrian conflict metric.** SUMO reports emergency braking and collisions, not near-misses.
  `cuts_with_peds_on_crossing` is our own proxy.
- **RL.** Tabular, tiny state, 80 short episodes, one demand level. It is a proof that the shield
  architecture works, not a tuned controller.
- **RL v1** (§4–4.2) is superseded by RL v2 (§4.3). RL v2 ablations (no forecast / no messages) are future work.
- **RL at high demand** (§4.1) uses the v1 policy trained on medium demand only.
- **Demo visuals** were checked by screenshot, not by a person watching the full run.
- **Raw SUMO XML** under `results/ut05/` is git-ignored (route files are kept). The notebook reads
  only CSV/JSON, so it runs from a fresh clone, but per-trip re-analysis needs the runs re-executed.
- **Priority starvation:** the 60 s hold cap is per green, not per ambulance or per approach; a blocked ambulance can starve the cross street (§2, 83 s insertion delay).
- **Seeds.** 5 evaluation seeds (3 for the sweep and §4.2). Effects smaller than the seed spread are not claimed.
""")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", action="store_true")
    a = ap.parse_args()
    nb = nbf.v4.new_notebook()
    nb["cells"] = cells
    nb["metadata"]["kernelspec"] = {"name": "python3", "display_name": "Python 3", "language": "python"}
    if a.execute:
        from nbconvert.preprocessors import ExecutePreprocessor
        ExecutePreprocessor(timeout=900, kernel_name="python3").preprocess(nb, {"metadata": {"path": str(NOTEBOOK.parent)}})
    NOTEBOOK.write_text(nbf.writes(nb), encoding="utf-8")
    print(f"wrote {NOTEBOOK} ({len(cells)} cells, executed={a.execute})")


if __name__ == "__main__":
    main()
