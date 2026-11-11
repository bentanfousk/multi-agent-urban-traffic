"""UT-05 part C: tabular Q-learning proof-of-concept with the safety supervisor as a shield.

Training: short episodes (1200 s), medium demand + ambulances, TRAINING seeds 60-69 only (never used
elsewhere). Evaluation: held-out seeds 50-54, same 1200 s horizon and same route files for every
controller (reactive, cooperative, priority, rl greedy). libsumo is not used (its DLL does not load
on this machine), so this runs over TraCI.

Usage (from the project root):
    python scripts/run_ut05_rl.py --train --episodes 60
    python scripts/run_ut05_rl.py --eval --jobs 6
    python scripts/run_ut05_rl.py --demo --seed 50          # greedy policy in sumo-gui

Outputs: results/ut05/rl/  q_table.json, learning_curve.csv, eval/<seed>/<mode>/, eval_runs.csv
"""

import argparse
import csv
import hashlib
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

sys.dont_write_bytecode = True
os.environ.setdefault("LOKY_MAX_CPU_COUNT", str(os.cpu_count() or 1))
PROJECT_ROOT = Path(__file__).resolve().parent.parent
for p in (PROJECT_ROOT / "src", PROJECT_ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

OUT = PROJECT_ROOT / "results" / "ut05" / "rl"
TRAIN_SEEDS = list(range(60, 70))
EVAL_SEEDS = [50, 51, 52, 53, 54]
EPISODE_S = 1200
SCENARIO = "medium"
EVAL_MODES = ["reactive", "cooperative", "priority", "rl", "always_switch"]
# always_switch: trivial rule "request SWITCH at every epoch" (the shield enforces min green). Added after
# inspecting the learned policy, which turned out to be almost exactly this rule.


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def coordinator(mode, seed, out_dir, table=None, gui=False, scenario=None, end_s=EPISODE_S, demo=None):
    from ut05.config import UT05Config
    from ut05.coordinator import ExtendedCoordinator
    from ut05.rl import RLPolicy
    from ut05.routes import emergency_route
    from multi_agent.policies import SWITCH, PolicyOutput

    class AlwaysSwitch:
        name = "always_switch"

        def decide(self, inp, fallback_reason=""):
            return PolicyOutput(SWITCH, "always_switch")

    cfg = UT05Config(mode="rl" if mode == "always_switch" else mode, shadow_forecast=False)
    factory = ((lambda c: RLPolicy(c, table)) if mode == "rl" else
               (lambda c: AlwaysSwitch()) if mode == "always_switch" else None)
    scenario = scenario or SCENARIO
    return ExtendedCoordinator(cfg, scenario, seed, emergency_route(scenario, seed), out_dir, end_s=end_s,
                               gui=gui, log_every_s=300 if gui else 0, verbose=gui, policy_factory=factory, demo=demo)


def train(episodes, eps_start=0.3, eps_end=0.02):
    from ut05.rl import QTable, save_table
    table = QTable(epsilon=eps_start, seed=1)
    rows = []
    for ep in range(episodes):
        table.epsilon = eps_start + (eps_end - eps_start) * ep / max(episodes - 1, 1)
        seed = TRAIN_SEEDS[ep % len(TRAIN_SEEDS)]
        out = OUT / "train_runs" / f"ep{ep:03d}"
        coord = coordinator("rl", seed, out, table)
        s = coord.run()
        if not s["completed"]:
            raise RuntimeError(f"episode {ep} failed: {s['error']}")
        reward = sum(a.policy.episode_reward for a in coord.agents.values())
        rows.append({"episode": ep, "seed": seed, "epsilon": round(table.epsilon, 4), "total_reward": round(reward, 2),
                     "mean_network_queue_veh": s["mean_network_queue_veh"],
                     "mean_waiting_time_s": s["mean_waiting_time_s"], "switches_applied": s["switches_applied"],
                     "switch_requests": s["switch_requests"],
                     "shield_vetoes": sum(v for k, v in s["supervisor_vetoes"].items()), "states_seen": len(table.q),
                     "wall_clock_s": s["wall_clock_s"]})
        print(f"ep {ep:3d} seed {seed} eps {table.epsilon:.3f} reward {reward:9.1f} "
              f"queue {s['mean_network_queue_veh']:.2f} wait {s['mean_waiting_time_s']:.1f} "
              f"vetoes {rows[-1]['shield_vetoes']} states {len(table.q)}", flush=True)
        for f in out.glob("*"):                      # keep training runs small: summary + decisions only
            if f.name not in ("summary.json",):
                f.unlink()
    save_table(table, OUT / "q_table.json")
    with open(OUT / "learning_curve.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def eval_tag(scenario):
    """medium keeps the original paths (eval/, eval_runs.csv); other demands get their own suffix."""
    return "" if scenario == SCENARIO else f"_{scenario}"


def eval_one(mode, seed, scenario=SCENARIO):
    from ut05.analysis import ambulance_rows
    from ut05.rl import load_table
    table = None
    if mode == "rl":
        table = load_table(OUT / "q_table.json")
        table.learning = False
        table.epsilon = 0.0
    out = OUT / f"eval{eval_tag(scenario)}" / f"seed_{seed}" / mode
    s = coordinator(mode, seed, out, table, scenario=scenario).run()
    amb = ambulance_rows(out) if s["completed"] else []
    return {"scenario": scenario, "seed": seed, "mode": mode, "completed": s["completed"],
            "mean_network_queue_veh": s.get("mean_network_queue_veh"), "mean_waiting_time_s": s.get("mean_waiting_time_s"),
            "mean_time_loss_s": s.get("mean_time_loss_s"), "trips_completed": s.get("trips_completed"),
            "switches_applied": s.get("switches_applied"), "switch_requests": s.get("switch_requests"),
            "shield_vetoes": json.dumps(s.get("supervisor_vetoes", {}), sort_keys=True),
            "amb_travel_time_s": round(sum(a["travel_time_s"] for a in amb) / len(amb), 2) if amb else None,
            "amb_stops": round(sum(a["stops"] for a in amb) / len(amb), 2) if amb else None,
            "route_sha256": s.get("route_sha256")}


def evaluate(jobs, scenario=SCENARIO):
    rows = []
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        futs = [pool.submit(eval_one, m, s, scenario) for s in EVAL_SEEDS for m in EVAL_MODES]
        for f in as_completed(futs):
            r = f.result()
            print(f"  seed {r['seed']} {r['mode']:<12} queue {r['mean_network_queue_veh']} wait {r['mean_waiting_time_s']}",
                  flush=True)
            rows.append(r)
    rows.sort(key=lambda r: (r["seed"], EVAL_MODES.index(r["mode"])))
    for s in EVAL_SEEDS:
        if len({r["route_sha256"] for r in rows if r["seed"] == s}) != 1:
            raise RuntimeError(f"seed {s}: modes ran on different route files")
    with open(OUT / f"eval_runs{eval_tag(scenario)}.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--train", action="store_true")
    ap.add_argument("--episodes", type=int, default=60)
    ap.add_argument("--eval", action="store_true")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--seed", type=int, default=50)
    ap.add_argument("--scenario", default=SCENARIO, choices=["medium", "high"],
                    help="eval/demo demand (the policy is always the one trained on medium)")
    ap.add_argument("--end", type=int, default=EPISODE_S, help="demo end time")
    ap.add_argument("--begin", type=int, default=580, help="demo: fast-forward until this time")
    ap.add_argument("--screenshot-at", nargs="*", type=int, default=[])
    a = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    if a.train:
        train(a.episodes)
    if a.eval:
        evaluate(a.jobs, a.scenario)
    if a.demo:
        from ut05.rl import load_table
        table = load_table(OUT / "q_table.json")
        table.learning, table.epsilon = False, 0.0
        out = OUT / "demo" / f"{a.scenario}_seed_{a.seed}"
        demo = {"show_from_s": a.begin, "screenshot_at": tuple(a.screenshot_at), "screenshot_dir": out / "screenshots"}
        s = coordinator("rl", a.seed, out, table, gui=True, scenario=a.scenario, end_s=a.end, demo=demo).run()
        print({k: s.get(k) for k in ("completed", "switches_applied", "supervisor_vetoes")})
    return 0


if __name__ == "__main__":
    sys.exit(main())
