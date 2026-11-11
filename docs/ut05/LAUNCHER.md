# Urban Traffic Supervisor — demo launcher (UT-05)

A local web page with one card per UT-05 scenario. **Launch** opens sumo-gui with the existing demo script
of that scenario, in the "real world" view, fast-forwarded to just before the interesting moment.

## Start

```
python scripts/ut05_launcher.py
```
- This opens <http://127.0.0.1:8050> in the browser. Options: `--port 8060`, `--no-browser`, and
  `--stdlib` (forces the built-in `http.server` fallback instead of Flask).
- It works offline: one HTML page with plain CSS and JS, no CDN.
- Stop the server with Ctrl+C. Any running SUMO windows are stopped too.

## The page
- **Speed** (top right): Real time / 2× / 5×. Real time = step length × 1000 ms per simulated second.
  The step length is read from `config/simulation.sumocfg`, where it is 1 s. The speed applies from the
  next launch.
- **Status bar**: shows "Running: …" with a **Stop** button, which kills the demo script and its sumo-gui
  window or windows. Only one launch at a time: the Launch buttons are disabled while something runs,
  and the page polls every 2 s.
- **Errors**: if a demo fails, a red box shows the last lines of its output (not a stack trace). The
  full output is in `results/ut05/launcher/logs/`.
- **Every launch command** is appended to `results/ut05/launcher/launch_log.txt`.
- **Agent only / Side by side** toggle on each card. Side by side opens two windows on the same routes
  and seed: the baseline on the left half of the screen, the agent on the right half. sumo-gui has no
  window-title option, so the mode is written **on the map** ("BASELINE: fixed", "AGENT: priority",
  repeated next to each junction).
- The window **plays automatically** (`--start`) and **stays open at the end** (no `--quit-on-end`) so you
  can look around. Close it or press Stop.

## Cards

| # | Card | Agent only runs | Side by side (left vs right) | Starts at |
|---|---|---|---|---|
| 1 | Rush hour (UT-04 network, high demand) | `scripts/run_ut05_rush_hour_demo.py --seed 50 --mode cooperative` | fixed vs cooperative | 1200 s (queues built up) |
| 2 | Ambulance, normal traffic | `scripts/run_ut05_emergency.py --demo --scenario medium --seed 50 --mode priority` | cooperative vs priority | 580 s |
| 3 | Ambulance, rush hour | `scripts/run_ut05_emergency.py --demo --scenario high --seed 50 --mode priority` | cooperative vs priority | 580 s |
| 4 | Safe crossing (pedestrian network, zoom on J1) | `scripts/run_ut05_peds.py --demo --ped-level high --seed 50 --mode ped_coop` | cooperative vs ped_coop | 300 s |
| 5 | Pedestrian weight sweep | no simulation: shows `results/ut05/peds/sweep/tradeoff.png` and a 3-line reading | — | — |
| 6 | Learning agent (RL v2, best checkpoint) | `scripts/run_ut05_rl_v2.py --demo --demand medium --seed 50 --mode rl` | full_rules vs rl | 580 s |

Every launch adds: `--real-world --gui-delay <speed> --begin <start> --label "<ROLE>: <mode>"`, and for
side by side `--window-pos x,0 --window-size <half screen>,<height>`. These options can also be used
from the command line, for example:
```
python scripts/run_ut05_emergency.py --demo --mode priority --scenario high --seed 50 --real-world
```

## Real-world view (drawing only)
- `--real-world` loads `src/ut05/launcher/ut05_real_world.settings.xml` and selects it with
  `traci.gui.setSchema`. The file is SUMO's own "real world" scheme with three changes: vehicles in
  their given colours, so the ambulance is the red one; pedestrians drawn 4× larger; POI names shown,
  for the mode label.
- The ambulance is shown bright red with a 30 m red ring, and the camera follows it. The pedestrian
  demo zooms on J1.
- **None of this changes the simulation.** Colours, shape class, highlight ring, camera, POI labels,
  view scheme and GUI pacing are drawing-only. The demo behaves exactly like the evaluated runs (see
  the code comments in `src/ut05/coordinator.py` and `src/ut05/demo_cli.py`).
- Card 1 uses a thin UT-05 wrapper, because UT-04's `run_multi_agent.py` is accepted work and does not
  take these options. The control is the same: UT-04 network, UT-04 route file, same configuration.

## Self-test (done 2026-11-10)
```
python scripts/ut05_launcher.py --no-browser          # terminal 1
python scripts/ut05_launcher_selftest.py              # terminal 2
```
- The self-test launches every card in both views in test mode (end = start + 60 s, closes at the end,
  one screenshot per window). Result: **11/11 OK**, 15 screenshots in
  `results/ut05/launcher/screenshots/`. Report: `results/ut05/launcher/selftest.json`.
- Stop and error display were also tested: Stop killed both side-by-side windows, and a bad argument
  showed the argparse error on the page.

## Troubleshooting
- **"SUMO_HOME" / `traci` or `sumolib` not found**: set `SUMO_HOME` to the SUMO install folder (here
  `C:\Program Files (x86)\SUMO\`) and make sure `%SUMO_HOME%\tools` is importable. Run
  `python -c "import traci, sumolib"` to check, and start the launcher from the same Python
  environment (conda base here), because launches reuse `sys.executable`.
- **Port in use**: the launcher prints "Cannot start the server on port 8050". Use
  `python scripts/ut05_launcher.py --port 8060`.
- **Flask missing**: the launcher falls back to `http.server` automatically, with the same page.
- **A window opened on the wrong monitor, or is too big**: side by side reads the physical screen size.
  On a second screen, move the windows by hand or use "Agent only".
- **Nothing happens after Launch**: look at the red error box, then `results/ut05/launcher/logs/<latest>.log`.
- **A demo is still open from before**: press Stop, or close the sumo-gui windows. Launch is disabled
  while one is running.
- **Slow start**: the first launch of the RL or pedestrian demo loads the network and the forecaster
  (a few seconds), then fast-forwards to the start time with no GUI delay.
