"""UT-05 RL v2 driver (plan: docs/ut05/RL_V2_PLAN.md, with the approved changes).

    python scripts/run_ut05_rl_v2.py --pregen                       # all route/person files, serially
    python scripts/run_ut05_rl_v2.py --smoke                        # 2 short episodes + 1 validation
    python scripts/run_ut05_rl_v2.py --train rl --budget 640        # main RL
    python scripts/run_ut05_rl_v2.py --train rl_no_forecast --budget 320
    python scripts/run_ut05_rl_v2.py --train rl_no_messages --budget 320
    python scripts/run_ut05_rl_v2.py --eval                          # 4200 s, 4 demands x seeds 50-54, 7 modes
    python scripts/run_ut05_rl_v2.py --analyse                       # tables for the notebook
    python scripts/run_ut05_rl_v2.py --demo                          # sumo-gui: best checkpoint, medium, seed 50

Seeds: training 60-69, validation 70-73 (x medium/high), evaluation 50-54. Outputs in results/ut05/rl_v2/.
"""

import argparse
import csv
import json
import os
import random
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

sys.dont_write_bytecode = True
os.environ.setdefault("LOKY_MAX_CPU_COUNT", str(os.cpu_count() or 1))
PROJECT_ROOT = Path(__file__).resolve().parent.parent
for p in (PROJECT_ROOT / "src", PROJECT_ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from ut05.rl_v2 import RLV2  # noqa: E402

DEMANDS = ["low", "medium", "high", "asymmetric"]
TRAIN_SEEDS = list(range(60, 70))
VAL = [(d, s) for s in (70, 71, 72, 73) for d in ("medium", "high")]
EVAL_SEEDS = [50, 51, 52, 53, 54]
WORKERS = 10
ROUND = 10
TRAIN_END = 1800
VAL_EVERY = 8          # rounds
PATIENCE, MIN_CKPT = 4, 3
GRAD_STEPS = 500
EVAL_MODES = ["fixed", "cooperative", "full_rules", "always_switch", "rl"]   # ablations skipped (time), see notebook


def files_train(demand, seed):
    from ut05.pedestrians import PEDS_NET
    from ut05.routes import pedestrian_route, training_emergency_route
    return [str(training_emergency_route(demand, seed)), str(pedestrian_route("high", seed, PEDS_NET))]


def files_eval(demand, seed):
    from ut05.pedestrians import PEDS_NET
    from ut05.routes import emergency_route, pedestrian_route
    return [str(emergency_route(demand, seed)), str(pedestrian_route("high", seed, PEDS_NET))]


def pregen():
    t0 = time.time()
    n = 0
    for d in DEMANDS:
        for s in TRAIN_SEEDS:
            files_train(d, s); n += 1
        for s in EVAL_SEEDS:
            files_eval(d, s); n += 1
    for d, s in VAL:
        files_eval(d, s); n += 1
    print(f"route/person files ready for {n} (demand, seed) pairs in {time.time() - t0:.0f} s")


def epsilon(ep, budget):
    return max(0.05, 1.0 - 0.95 * ep / (0.6 * budget))


def validate(pool, params, variant, tag, end_s=TRAIN_END):
    from ut05.rl_v2 import run_episode
    tasks = [dict(mode=variant, params=params, epsilon=0.0, scenario=d, seed=s, end_s=end_s, routes=files_eval(d, s),
                  out_dir=str(RLV2 / "tmp" / tag / f"val_{d}_{s}"), keep_outputs=False, learn=False, rng_seed=0)
             for d, s in VAL]
    res = list(pool.map(run_episode, tasks))
    bad = [r for r in res if not r["completed"]]
    if bad:
        raise RuntimeError(f"validation failed: {bad[0]['error']}")
    return sum(r["reward_per_agent_epoch"] for r in res) / len(res), res


def train(variant, budget, smoke=False):
    from ut05.rl_v2 import Learner, run_episode, save_params, worker_init
    out = RLV2 / ("smoke" if smoke else variant)
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(f"rlv2-train-{variant}")      # same draw sequence logic per variant
    learner = Learner(seed=0)
    curve, vals = [], []
    best, since_best, ep = None, 0, 0
    stop_reason = "budget exhausted"
    t_start = time.time()
    rounds = budget // ROUND
    with ProcessPoolExecutor(max_workers=WORKERS, initializer=worker_init) as pool:
        for rnd in range(rounds):
            params = learner.params()
            tasks = []
            for k in range(ROUND):
                d, s = rng.choice(DEMANDS), rng.choice(TRAIN_SEEDS)
                tasks.append(dict(mode=variant, params=params, epsilon=epsilon(ep + k, budget), scenario=d, seed=s,
                                  end_s=600 if smoke else TRAIN_END, routes=files_train(d, s),
                                  out_dir=str(RLV2 / "tmp" / variant / f"ep{ep + k}"), keep_outputs=False, learn=True,
                                  rng_seed=hash((variant, ep + k)) % 2**31))
            t0 = time.time()
            res = list(pool.map(run_episode, tasks))
            sim_s = time.time() - t0
            for r in res:
                if not r["completed"]:
                    raise RuntimeError(f"episode failed: {r['error']}")
                if r.get("transitions") is not None:
                    learner.replay.add(r["transitions"])
            loss = learner.train(50 if smoke else GRAD_STEPS)
            ep += ROUND
            req = {a: sum(r["requests"][a] for r in res) for a in ("HOLD", "SWITCH", "EXTEND")}
            row = {"round": rnd, "episodes": ep, "epsilon": round(tasks[-1]["epsilon"], 3),
                   "train_reward": round(sum(r["reward_per_agent_epoch"] for r in res) / len(res), 4),
                   "loss": None if loss is None else round(loss, 5), "replay": learner.replay.n,
                   "mean_queue": round(sum(r["mean_network_queue_veh"] or 0 for r in res) / len(res), 3),
                   "switches_applied": sum(r["switches_applied"] or 0 for r in res),
                   "extends_applied": sum(r["extensions"] or 0 for r in res),
                   **{f"req_{a}": v for a, v in req.items()},
                   "vetoes": sum(sum(r["vetoes"].values()) for r in res), "sim_wall_s": round(sim_s, 1),
                   "elapsed_min": round((time.time() - t_start) / 60, 1)}
            curve.append(row)
            print(f"[{variant}] round {rnd:3d} ep {ep:4d} eps {row['epsilon']:.2f} reward {row['train_reward']:+.3f} "
                  f"loss {row['loss']} switch/ext req {req['SWITCH']}/{req['EXTEND']} ({sim_s:.0f}s, "
                  f"{row['elapsed_min']} min)", flush=True)
            if smoke or (rnd + 1) % VAL_EVERY == 0:
                score, vres = validate(pool, learner.params(), variant, variant, end_s=600 if smoke else TRAIN_END)
                ck = out / f"ckpt_ep{ep:04d}.npz"
                save_params(learner.params(), ck)
                improved = best is None or score > best[0]
                if improved:
                    best = (score, ep)
                    save_params(learner.params(), out / "best.npz")
                    since_best = 0
                else:
                    since_best += 1
                vals.append({"episodes": ep, "val_reward": round(score, 4), "best_so_far": round(best[0], 4),
                             "best_episode": best[1], "improved": improved,
                             "val_switch_req": sum(r["requests"]["SWITCH"] for r in vres),
                             "val_extend_req": sum(r["requests"]["EXTEND"] for r in vres),
                             "elapsed_min": round((time.time() - t_start) / 60, 1)})
                print(f"[{variant}] VALIDATION ep {ep}: {score:+.4f} (best {best[0]:+.4f} @ ep {best[1]}, "
                      f"no improvement x{since_best})", flush=True)
                _write(out / "validation.csv", vals)
                if not smoke and len(vals) >= MIN_CKPT and since_best >= PATIENCE:
                    stop_reason = f"early stop: no validation improvement for {PATIENCE} checkpoints"
                    break
            _write(out / "learning_curve.csv", curve)
            if smoke and rnd >= 0:
                break
    _write(out / "learning_curve.csv", curve)
    meta = {"variant": variant, "budget_episodes": budget, "episodes_trained": ep, "stop_reason": stop_reason,
            "best_val_reward": best[0] if best else None, "best_episode": best[1] if best else None,
            "train_minutes": round((time.time() - t_start) / 60, 1), "workers": WORKERS, "episode_s": TRAIN_END,
            "grad_steps_per_round": GRAD_STEPS, "validation": VAL, "train_seeds": TRAIN_SEEDS}
    (out / "training_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(json.dumps(meta))


def _write(path, rows):
    if not rows:
        return
    keys = list(rows[0]) + [k for r in rows[1:] for k in r if k not in rows[0]]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, list(dict.fromkeys(keys)))
        w.writeheader()
        w.writerows(rows)


def evaluate(modes, seeds, extra=None):
    from ut05.rl_v2 import load_params, run_episode, worker_init
    tasks = []
    for d in DEMANDS:
        for s in seeds:
            for m in modes:
                label, variant, ckpt = m, m, None
                if m.startswith("rl"):
                    ckpt = RLV2 / m / "best.npz"
                if extra and m in extra:
                    label, variant, ckpt = m, extra[m][0], extra[m][1]
                out = RLV2 / "eval" / d / f"seed_{s}" / label
                if (out / "summary.json").is_file() and json.loads((out / "summary.json").read_text())["completed"]:
                    continue
                tasks.append(dict(mode=variant, label=label, variant=variant,
                                  params=load_params(ckpt) if ckpt else None, epsilon=0.0, scenario=d, seed=s,
                                  end_s=4200, routes=files_eval(d, s), out_dir=str(out), keep_outputs=True,
                                  learn=False, rng_seed=0))
    print(f"{len(tasks)} evaluation runs", flush=True)
    with ProcessPoolExecutor(max_workers=WORKERS, initializer=worker_init) as pool:
        futs = {pool.submit(run_episode, t): t for t in tasks}
        for f in as_completed(futs):
            r = f.result()
            print(f"  {r['scenario']:<10} seed {r['seed']} {r['mode']:<16} {'ok' if r['completed'] else 'FAILED ' + str(r['error'])}"
                  f" ({r['wall_s']} s)", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pregen", action="store_true")
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--train", choices=["rl", "rl_no_forecast", "rl_no_messages"])
    ap.add_argument("--budget", type=int, default=640)
    ap.add_argument("--eval", action="store_true")
    ap.add_argument("--eval-equal", type=int, default=None,
                    help="also evaluate the main RL checkpoint at this episode count on seeds 50-52 (label rl_at<N>)")
    ap.add_argument("--analyse", action="store_true")
    ap.add_argument("--demo", action="store_true", help="sumo-gui run of the best RL v2 checkpoint (greedy)")
    ap.add_argument("--demand", default="medium", choices=DEMANDS)
    ap.add_argument("--seed", type=int, default=50)
    ap.add_argument("--end", type=int, default=4200)
    ap.add_argument("--begin", type=int, default=580, help="demo: fast-forward until this time (first ambulance 600 s)")
    ap.add_argument("--screenshot-at", nargs="*", type=int, default=[])
    ap.add_argument("--mode", default="rl", choices=["rl", "full_rules"], help="demo: learned policy or the rule baseline")
    from ut05.demo_cli import add_view_args, view_options
    add_view_args(ap)
    a = ap.parse_args()
    if a.pregen:
        pregen()
    if a.smoke:
        train("rl", 20, smoke=True)
    if a.train:
        train(a.train, a.budget)
    if a.eval:
        evaluate(EVAL_MODES, EVAL_SEEDS)
    if a.eval_equal:
        lab = f"rl_at{a.eval_equal}"
        evaluate([lab], [50, 51, 52], extra={lab: ("rl", RLV2 / "rl" / f"ckpt_ep{a.eval_equal:04d}.npz")})
    if a.demo:
        from ut05.rl_v2 import load_params, run_episode
        out = RLV2 / "demo" / f"{a.demand}_seed{a.seed}_{a.mode}"
        print(f"RL v2 demo ({a.mode}): best checkpoint, {a.demand} demand, seed {a.seed}, pedestrian network; "
              f"fast-forward to {a.begin} s; ambulances red with a ring")
        r = run_episode(dict(mode=a.mode, params=load_params(RLV2 / "rl" / "best.npz") if a.mode == "rl" else None, epsilon=0.0, scenario=a.demand,
                             seed=a.seed, end_s=a.end, routes=files_eval(a.demand, a.seed), out_dir=str(out),
                             keep_outputs=True, learn=False, rng_seed=0, gui=True, gui_delay_ms=a.gui_delay,
                             log_every_s=300, demo=view_options(a, out, show_from_s=a.begin,
                                                                screenshot_at=tuple(a.screenshot_at))))
        print({k: r[k] for k in ("completed", "error", "switches_applied", "extensions", "vetoes")})
    if a.analyse:
        from ut05.rl_v2_analysis import analyse
        analyse()


if __name__ == "__main__":
    main()
