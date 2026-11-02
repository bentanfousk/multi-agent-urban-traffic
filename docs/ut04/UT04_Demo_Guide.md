# UT-04 Demo Guide — Intelligent Multi-Agent Traffic-Signal Prototype

## One command to launch the demo

Run this from the project root:

```bash
python scripts/run_multi_agent.py --mode cooperative --scenario asymmetric --seed 47 --gui --log-every 30 --verbose
```

This opens SUMO-GUI with the 2×2 grid. The four cooperative agents control J1–J4 live. The terminal
prints each agent's state every 30 simulated seconds and every switch it applies. The demand is 75 %
East–West, so the agents end lightly used North–South greens early.

---

## 1. Prerequisites

| Requirement | Verified version |
|---|---|
| Python | 3.12.12 (Anaconda) |
| Eclipse SUMO (`sumo`, `sumo-gui`) | 1.28.0, with `SUMO_HOME` set (e.g. `C:\Program Files (x86)\SUMO\`) |
| `traci`, `sumolib` | bundled with SUMO 1.28.0 (`SUMO_HOME/tools` on `PYTHONPATH`) |
| scikit-learn / NumPy / pandas / joblib | 1.4.2 / 1.26.4 / 2.2.2 / 1.4.2 (pinned by the frozen UT-03 package) |
| matplotlib, nbformat, nbconvert | for the comparison plot and the notebook |

There is no installable package. All scripts add `src/` to `sys.path` themselves. Check the setup with:

```bash
python -c "import traci, sumolib; print(traci.__file__)"
python -m pytest tests/test_ut04_multi_agent.py -q
```

## 2. Starting each controller

```bash
python scripts/run_multi_agent.py --mode fixed       --scenario medium --seed 47
python scripts/run_multi_agent.py --mode reactive    --scenario medium --seed 47
python scripts/run_multi_agent.py --mode predictive  --scenario medium --seed 47
python scripts/run_multi_agent.py --mode cooperative --scenario medium --seed 47
```

| Mode | What it does |
|---|---|
| `fixed` | baseline. The agents observe (and forecast in shadow) but never send a command, and SUMO runs `baseline_fixed` exactly as in UT-01 (byte-identical outputs, tested) |
| `reactive` | ends a green early when the waiting queue clearly exceeds the served demand, or when the green is empty |
| `predictive` | same rule, but the scores include the frozen UT-03 30-s queue forecast. Falls back to reactive whenever the forecast is not valid |
| `cooperative` | predictive scores adjusted by the previous epoch's neighbour messages (downstream spillback, upstream outflow) |

**Options:**

| Option | Meaning |
|---|---|
| `--scenario low\|medium\|high\|asymmetric` | demand scenario |
| `--seed N` | route seed |
| `--end S` | stop early at S seconds |
| `--output DIR` | run directory |
| `--log-every S` | status interval in simulated seconds (0 = silent) |
| `--verbose` | also print every applied switch |
| `--min-green`, `--threshold` | controller parameters |
| `--no-shadow-forecast` | skip the unused forecasts in fixed/reactive modes |

**Routes.** Seeds 42–46 reuse the accepted `data/routes/*.rou.xml`. Any other seed is generated once,
by the unchanged UT-01 generator, into `results/ut04/routes/`.

Outputs go to `results/ut04/runs/<scenario>_seed<seed>_<mode>/` unless `--output` is given.

## 3. Launching SUMO-GUI

Add `--gui`. Use `--gui-delay` (ms per step, default 100) to slow or speed up the animation. The
simulation starts automatically and the window closes at the end time.

**Tips for the GUI:**

- Right-click a junction and choose *Show phases* to see the signal program as it runs.
- *Edit → Visualisation → Vehicles → color by waiting time* makes queues visible.
- Use `--end 900` for a 15-minute demonstration instead of the full 70 minutes.

## 4. What to show the professor (≈10 minutes)

1. **Architecture.** Open `notebooks/UT04_Intelligent_Multi_Agent_System.ipynb`, sections 3–4 (diagrams).
2. **Live control.** Run the demo command above. These lines are copied from a real headless run of the
   same command (full log: `results/ut04/runs/asymmetric_seed47_cooperative/console.txt`):
   ```
   [t=  150s] J1 NS_green   green=10s | queue NS= 0 EW= 1 | pred NS=  0.1 EW=  0.5 | req=SWITCH applied=SWITCH (served_group_empty) | VALID
   ```
   Each line shows the phase, the observed green time, the observed and predicted queues per group, the
   agent's request, what the supervisor applied (and why), and the forecast status.
3. **Safety.** The supervisor overrules the agent:
   ```
   [t=  570s] J1 NS_green   green=30s | queue NS= 0 EW= 7 | pred NS=  2.2 EW=  1.5 | req=SWITCH applied=HOLD   (natural_end_of_green) | VALID
   ```
   In the notebook, §10 lists every veto rule (`min_green`, `not_in_green_phase`, …).
4. **Fallback.** Before 130 s there is no complete 120-s history:
   ```
   [t=   90s] J4 NS_green   green=20s | queue NS= 0 EW= 2 | pred     n/a           | req=SWITCH applied=SWITCH (served_group_empty) | COLD_START -> fallback(forecast_COLD_START)
   ```
5. **Results.** Open `results/ut04/experiments/full/comparison.png` and notebook §13.

## 5. Inspecting agent decisions

Each run directory contains:

| File | Content |
|---|---|
| `decisions.csv` | one row per agent per 10-s epoch: phase, green elapsed, queues, vehicles, predictions, forecast status, request, policy reason, scores, messages used, approved action, veto, applied action |
| `phase_trace.csv` | phase index of J1–J4 at every second (shows yellow = 3 s and all-red = 2 s after every switch) |
| `queue_samples.csv` | halting vehicles per incoming lane every 10 s |
| `summary.json` | all run metrics with their definitions, vetoes by reason, forecast status counts, message counts, SUMO command and route SHA-256 |
| `tripinfo.xml`, `statistics.xml`, `collisions.xml`, `summary.xml`, `sumo.log` | SUMO's own outputs |

Example:

```python
import pandas as pd
d = pd.read_csv("results/ut04/runs/asymmetric_seed47_cooperative/decisions.csv")
d[d.applied == "SWITCH"][["sim_time_s", "agent", "green_elapsed_s", "queue_NS", "queue_EW", "policy_reason"]]
d.veto.value_counts(); d.forecast_status.value_counts()
```

## 6. Comparing controller outputs

```bash
python scripts/run_ut04_experiments.py --smoke            # 2 scenarios, dev seed 47, 900 s (~1 min)
python scripts/run_ut04_experiments.py --jobs 5           # 4 scenarios x seeds 50-52 x 5 variants
```

Every variant uses the same route file per scenario and seed, checked by SHA-256. The results are
written to `results/ut04/experiments/<tag>/`:

| File | Content |
|---|---|
| `runs.csv` | one row per run |
| `by_scenario_mode.csv` | mean, min and max over seeds |
| `paired_vs_fixed.csv` | per-seed differences against fixed time |
| `comparison.png` | comparison plot |
| `experiment_manifest.json` | the experiment's settings and run record |

## 7. Measured results (evaluation seeds 50–52)

The setup: 60 runs (4 scenarios × 3 seeds × 5 controllers), each 4200 s, with matched routes. All 60
completed with no failures. Source: `results/ut04/experiments/full/runs.csv` and `paired_vs_fixed.csv`.

**Mean waiting time per completed trip (s), mean over seeds 50–52**

| Scenario | fixed | reactive | predictive | cooperative | predictive_raw |
|---|---|---|---|---|---|
| low | 16.67 | 14.57 | 14.57 | 14.57 | 14.57 |
| medium | 24.52 | 22.85 | 23.73 | 23.43 | 24.78 |
| high | 150.69 | 117.41 | 108.89 | 104.04 | 108.13 |
| asymmetric | 27.82 | 22.21 | 21.43 | 22.24 | 22.92 |

**Paired difference against fixed time on the same routes**

The values are mean waiting time in s, with the per-seed minimum and maximum in brackets, followed by
the number of seeds on which the controller was better.

| Scenario | reactive | predictive | cooperative |
|---|---|---|---|
| low | −2.10 [−3.23, −0.11], 3/3 | −2.10 [−3.23, −0.11], 3/3 | −2.10 [−3.23, −0.11], 3/3 |
| medium | −1.67 [−1.90, −1.43], 3/3 | −0.79 [−2.04, +0.69], 2/3 | −1.08 [−2.04, −0.19], 3/3 |
| high | −33.28 [−65.85, −2.13], 3/3 | −41.80 [−75.78, −22.53], 3/3 | −46.64 [−73.88, −29.21], 3/3 |
| asymmetric | −5.61 [−9.05, −3.60], 3/3 | −6.40 [−8.60, −4.46], 3/3 | −5.58 [−7.97, −4.25], 3/3 |

**Other measured facts**

- Forecast validity: **100 %** of agent-epochs after the 130-s warm-up were `VALID`, in every mode and
  run. The truncate-only design kept every signal state inside the forecaster's training support, and
  the reactive fallback after warm-up was 0 %.
- Every high-demand run with adaptive control completed with **0 vehicles left in the network**. Fixed
  time left a mean of 5.7 vehicles. The completed-trip metrics therefore slightly *favour* fixed time.
- Teleports in high demand: 2 in total under fixed time (seed 52), and 0 under every adaptive
  controller.
- Collisions in high demand, all on seed 52:
  - **fixed time: 2** (`:J2_13_0` at 2743 s; `:J3_2_0` at 3514 s);
  - **cooperative: 1** (`:J2_11_0` at 2812 s, a permissive left-turn internal lane);
  - all other runs: 0.
  - The cooperative collision happened 7 s into an EW green. That green followed a legal 3-s yellow and
    2-s all-red, which came after the agent ended a 20-s NS green at 2800 s. It is the same
    permissive-left-turn conflict type as the UT-01/UT-02 collisions. Causality is **not established**.

**Interpretation (limited to what was measured)**

- In all four scenarios, all three adaptive controllers had lower mean waiting time than fixed time on
  every seed. The single exception is predictive in medium on seed 51 (+0.69 s waiting, +0.58 s time
  loss).
- Mean time loss was also lower on every seed, with one more exception: reactive in high on seed 51
  (+1.62 s time loss, although waiting was −2.13 s).
- The `predictive_raw` ablation was worse than fixed time in medium on seeds 50 and 51.
- The size of the gain grows with demand. It was largest in `high`, about −22 % to −31 % mean waiting
  time.
- In the **low** scenario, all adaptive modes behaved identically. The forecasts and messages never
  changed a decision there, because the empty-green ("gap") rule dominates.
- The ranking **among** the adaptive controllers is **not consistent across seeds**. For example, in
  high, predictive beat reactive on seeds 51 and 52 but not on seed 50.
- With three seeds, no claim is made that prediction or cooperation outperforms the reactive agent.

## 8. Known limitations

- **Truncate-only control.** A green can be ended early but never extended past the programmed 30 s.
  Longer greens would create signal states the frozen forecaster never saw, and it would refuse to
  predict.
- **Forecast semantics.** The forecast means "queue in 30 s if the fixed plan continued". It does not
  predict the effect of HOLD or SWITCH, and its accuracy under adaptive control is not measured.
- **Untuned parameters.** The thresholds and weights are conservative defaults, not tuned optima.
- **Statistical evidence.** Three seeds per scenario give preliminary evidence only.
- **Safety timings.** The 3-s yellow and 2-s all-red are UT-01 values, not universally safety-validated.
  Permissive left-turners can remain inside the junction after their green. One such collision followed
  an agent-initiated switch (§7). The supervisor does not yet check the junction's internal waiting
  lanes before approving a SWITCH. That is the recommended next safety rule.
- **Incident log duplicates.** In `summary.json` of the 60 evaluation runs, the `incidents` list shows a
  collision twice when TraCI reports it on two consecutive steps. The `collisions` count is taken from
  SUMO's `collisions.xml` and is correct. This is fixed in the code for future runs.
- **Trip metrics.** Trip metrics cover completed trips. Unfinished vehicles are listed separately.

## 9. Troubleshooting

| Symptom | Fix |
|---|---|
| `ModuleNotFoundError: traci` | set `SUMO_HOME` and add `%SUMO_HOME%\tools` to `PYTHONPATH` |
| `sumo-gui` does not open | check `"%SUMO_HOME%\bin\sumo-gui.exe"` exists; run without `--gui` to test headless |
| `frozen model artifact hash mismatch` | `results/ut03/package/` was modified; restore the accepted files (do **not** retrain) |
| `ConfigError: max_green_s ... != programmed green` | the controller only supports the verified 30-s program greens |
| Port / `FatalTraCIError` at start | another SUMO still running: close it, or retry (a free port is chosen automatically) |
| Warning about physical cores (joblib/loky) | harmless; silenced by `multi_agent/__init__.py` |
| Run very slow in GUI | lower `--gui-delay` (e.g. 0) or use `--end 900` |
