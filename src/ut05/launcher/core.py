"""Urban Traffic Supervisor launcher: cards, commands and process management (no web framework here).

The server (scripts/ut05_launcher.py, Flask or http.server fallback) only calls the functions below.
Every launch runs an EXISTING UT-05 demo script with sys.executable from the project root; the launcher
adds view options only (real-world scheme, window placement, label, speed), which are drawing/pacing only.
"""

import datetime as dt
import os
import subprocess
import sys
import threading
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
OUT = PROJECT_ROOT / "results" / "ut05" / "launcher"
LOG_DIR = OUT / "logs"
LAUNCH_LOG = OUT / "launch_log.txt"
SWEEP_PNG = PROJECT_ROOT / "results" / "ut05" / "peds" / "sweep" / "tradeoff.png"

CARDS = [
    {"id": 1, "title": "Rush hour", "story": "Fixed-time signals collapse at high demand; the cooperative agents cope.",
     "result": "Mean waiting 104 s (cooperative) vs 151 s (fixed time) at high demand (UT-04, 3 seeds).",
     "script": "scripts/run_ut05_rush_hour_demo.py", "args": ["--seed", "50"], "begin": 1200,
     "agent": "cooperative", "baseline": "fixed"},
    {"id": 2, "title": "Ambulance, normal traffic",
     "story": "An ambulance crosses two junctions; lights turn green ahead of it.",
     "result": "Ambulance travel 103 → 74 s, stops 1.4 → 0.2 per trip (CLEAR, 5/5 seeds).",
     "script": "scripts/run_ut05_emergency.py", "args": ["--demo", "--scenario", "medium", "--seed", "50"],
     "begin": 580, "agent": "priority", "baseline": "cooperative"},
    {"id": 3, "title": "Ambulance, rush hour",
     "story": "Same at high demand: greens held past 30 s, the forecaster falls back and says so.",
     "result": "Ambulance travel 234 → 153 s (better on 5/5 seeds); ~42 green holds per run.",
     "script": "scripts/run_ut05_emergency.py", "args": ["--demo", "--scenario", "high", "--seed", "50"],
     "begin": 580, "agent": "priority", "baseline": "cooperative"},
    {"id": 4, "title": "Safe crossing",
     "story": "The supervisor refuses to cut a green while people are on the crossing.",
     "result": "Greens cut with people on the crossing: 20 → 0 per run (CLEAR, 5/5 seeds).",
     "script": "scripts/run_ut05_peds.py", "args": ["--demo", "--ped-level", "high", "--seed", "50"],
     "begin": 300, "agent": "ped_coop", "baseline": "cooperative"},
    {"id": 5, "title": "Pedestrian weight sweep",
     "story": "Does giving pedestrians more weight cost the cars? (results figure, no simulation)",
     "result": "No trade-off: w_p 0 → 6 lowers pedestrian (14.4 → 10.5 s) and vehicle (26.8 → 24.7 s) waiting.",
     "figure": "/figure/sweep.png",
     "reading": ["Raising the pedestrian weight w_p from 0 to 6 lowered pedestrian AND vehicle waiting together "
                 "(3 seeds, high pedestrian demand, medium vehicle demand).",
                 "Mechanism: more pedestrian weight → more switching → shorter greens, which also helps cars "
                 "below saturation.",
                 "The forced switch at X = 30 s never changes an action (the program ends that green anyway); "
                 "X = 20 s does."]},
    {"id": 6, "title": "Learning agent",
     "story": "A DQN trained on all demand levels adapts its switching to demand; the shield blocks ~760 unsafe "
              "requests per run; the ambulance rule still wins → hybrid next.",
     "result": "Vehicle wait 21.2 vs 26.5 s for full_rules at medium (CLEAR, 5/5); ambulances slower than full_rules.",
     "script": "scripts/run_ut05_rl_v2.py", "args": ["--demo", "--demand", "medium", "--seed", "50"],
     "begin": 580, "agent": "rl", "baseline": "full_rules"},
]
SPEEDS = {"real": 1.0, "2x": 2.0, "5x": 5.0}


def real_time_ms():
    sys.path.insert(0, str(PROJECT_ROOT / "src"))
    try:
        from ut05.demo_cli import real_time_delay_ms
        return real_time_delay_ms()
    except Exception:
        return 1000


def screen_size():
    """Physical screen size (sumo-gui uses physical pixels); falls back to tkinter, then 1920x1080."""
    try:
        import ctypes
        u = ctypes.windll.user32
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            u.SetProcessDPIAware()
        w, h = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
        if w > 0 and h > 0:
            return w, h
    except Exception:
        pass
    try:
        import tkinter as tk
        r = tk.Tk()
        w, h = r.winfo_screenwidth(), r.winfo_screenheight()
        r.destroy()
        return w, h
    except Exception:
        return 1920, 1080


def card(cid):
    return next(c for c in CARDS if c["id"] == int(cid))


def build_commands(cid, view="agent", speed="real", test=False):
    """[(label, argv)] for one launch. view: 'agent' or 'side' (baseline left, agent right)."""
    c = card(cid)
    if "script" not in c:
        raise ValueError("this card shows results only")
    delay = int(real_time_ms() / SPEEDS.get(speed, 1.0))
    runs = [("AGENT", c["agent"])] if view != "side" else [("BASELINE", c["baseline"]), ("AGENT", c["agent"])]
    w, h = screen_size()
    out = []
    for k, (role, mode) in enumerate(runs):
        argv = [sys.executable, c["script"], *c["args"], "--mode", mode, "--real-world", "--gui-delay", str(delay),
                "--begin", str(c["begin"]), "--label", f"{role}: {mode}"]
        if view == "side":
            half = w // 2
            argv += ["--window-pos", f"{k * half},0", "--window-size", f"{half},{h - 80}"]
        if test:
            shots = OUT / "screenshots" / f"card{cid}_{view}_{role.lower()}_{mode}"
            argv += ["--end", str(c["begin"] + 60), "--close-at-end", "--gui-delay", "50",
                     "--screenshot-at", str(c["begin"] + 30), "--screenshot-dir", str(shots)]
        out.append((f"{role}: {mode}", argv))
    return out


class Launcher:
    def __init__(self):
        self.lock = threading.Lock()
        self.procs = []          # [(label, Popen, log_path)]
        self.title = None
        self.error = None
        self.last = None
        LOG_DIR.mkdir(parents=True, exist_ok=True)

    def running(self):
        return any(p.poll() is None for _, p, _ in self.procs)

    def status(self):
        with self.lock:
            run = self.running()
            if self.procs and not run and self.title:
                bad = [(lab, p.returncode, log) for lab, p, log in self.procs if p.returncode not in (0, None)]
                self.last = {"title": self.title, "ok": not bad}
                if bad and not self.error:
                    self.error = "\n\n".join(f"{lab} exited with code {rc}:\n{tail(log)}" for lab, rc, log in bad)
                self.title = None
            return {"running": run, "title": self.title if run else None, "error": self.error, "last": self.last,
                    "processes": [{"label": lab, "pid": p.pid, "alive": p.poll() is None} for lab, p, _ in self.procs]}

    def launch(self, cid, view="agent", speed="real", test=False):
        with self.lock:
            if self.running():
                return {"ok": False, "error": f"'{self.title}' is still running. Stop it first."}
            self.procs, self.error = [], None
            c = card(cid)
            try:
                cmds = build_commands(cid, view, speed, test)
            except Exception as exc:
                return {"ok": False, "error": str(exc)}
            env = dict(os.environ, LOKY_MAX_CPU_COUNT=str(os.cpu_count() or 1), PYTHONDONTWRITEBYTECODE="1")
            stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
            for k, (label, argv) in enumerate(cmds):
                log = LOG_DIR / f"{stamp}_card{cid}_{k}_{label.split(':')[1].strip()}.log"
                with open(LAUNCH_LOG, "a", encoding="utf-8") as fh:
                    fh.write(f"{dt.datetime.now().isoformat(timespec='seconds')}  card {cid} ({c['title']})  view={view}"
                             f"  speed={speed}  test={test}\n    {subprocess.list2cmdline(argv)}\n")
                try:
                    fh = open(log, "w", encoding="utf-8")
                    p = subprocess.Popen(argv, cwd=PROJECT_ROOT, stdout=fh, stderr=subprocess.STDOUT, env=env)
                except Exception as exc:          # e.g. script missing, interpreter not found
                    self.stop_locked()
                    self.error = f"Could not start {label}: {exc}"
                    return {"ok": False, "error": self.error}
                self.procs.append((label, p, log))
            self.title = f"{c['title']} ({'side by side' if view == 'side' else 'agent only'}, {speed})"
            return {"ok": True, "title": self.title, "commands": [subprocess.list2cmdline(a) for _, a in cmds]}

    def stop_locked(self):
        for _, p, _ in self.procs:
            if p.poll() is None:
                if os.name == "nt":           # kill the python demo AND its sumo-gui child
                    subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
                else:
                    p.kill()
        for _, p, _ in self.procs:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        self.title = None

    def stop(self):
        with self.lock:
            self.stop_locked()
            self.last = {"title": "stopped by user", "ok": True}
            self.procs = []
            return {"ok": True}


NOISE = ("loky", "wmic", "_count_physical_cores", "subprocess.py", "cpu_info", "Popen", "_execute_child",
         "CreateProcess", "^^^^", "Traceback (most recent call last)", "FileNotFoundError: [WinError 2]",
         "warnings.warn", "Le fichier sp")


def tail(log, n=15):
    try:
        lines = Path(log).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return "(no log)"
    keep = [l for l in lines if not any(x in l for x in NOISE)]
    return "\n".join(keep[-n:]) or "(empty log)"


def ensure_sweep_figure():
    if SWEEP_PNG.is_file():
        return SWEEP_PNG
    runs = PROJECT_ROOT / "results" / "ut05" / "peds" / "sweep" / "runs.csv"
    if not runs.is_file():
        return None
    sys.path.insert(0, str(PROJECT_ROOT / "src"))
    import matplotlib
    matplotlib.use("Agg")
    import pandas as pd
    from ut05.report import tradeoff_figure
    fig, _ = tradeoff_figure(pd.read_csv(runs), path=SWEEP_PNG)
    return SWEEP_PNG
