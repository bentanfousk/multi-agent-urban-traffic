"""UT-05 RL v2: shared Double-DQN signal controller trained on the full UT-05 world.

World: network/ut05_peds/ (sidewalks + crossings), UT-01 vehicle demand (low/medium/high/asymmetric),
ambulances (scenario-A vType and routes), pedestrians at the high level. The full supervisor chain
(UT-04 checks + EXTEND checks + pedestrian vetoes, `PedestrianSafetySupervisor`) is the shield: a vetoed
request is executed as HOLD and the Q-update uses the EXECUTED action.

Observation (27 values, normalised; see FEATURES). Ablations zero blocks: no_forecast, no_messages.
Reward (fixed before training; see docs/ut05/RL_V2_PLAN.md + approval changes):
    own_j(t) = stopped vehicles on j's 4 lanes + 1.0 x pedestrians waiting at j's crossings
               + 10 x stopped ambulances on j's lanes + 0.5 x max stopped on one of j's lanes
               + vehicles waiting for insertion on j's boundary entry edges
    r_i(t)   = -(own_i(t) + 0.5 x mean_{j in neighbours(i)} own_j(t)) / 20
Semi-MDP: an agent decides only while its junction shows a green; rewards of the epochs until its next
decision are summed with discount gamma per 10 s epoch.

Workers run episodes with a numpy copy of the network (no torch in workers); the learner (torch) trains.
"""

import math
import os
import random
import shutil
import time
from pathlib import Path

import numpy as np

from multi_agent.policies import HOLD, SWITCH, CooperativePolicy, PolicyOutput
from multi_agent.topology import PROJECT_ROOT

from .emergency import EXTEND

ACTIONS = (HOLD, SWITCH, EXTEND)
LANE_CAP = 38.0
NORMALISER = 20.0
NEIGHBOUR_WEIGHT = 0.5
GAMMA = 0.95
FEATURES = [
    # vehicles (g = current green group, h = red group)
    "n_g", "q_g", "n_h", "q_h", "P_g", "P_h",
    # forecast
    "forecast_valid",
    # messages
    "B_g", "B_h", "R_g", "R_h", "eta_min",
    # signal
    "green_is_NS", "green_elapsed", "remaining_green", "max_lane_stopped",
    # ambulance (own lanes)
    "amb_present", "amb_on_g", "amb_on_h", "amb_dist", "amb_eta",
    # pedestrians
    "ped_wait_h", "ped_maxwait_h", "ped_on_g", "ped_wait_g", "ped_maxwait_g",
    # bias
    "bias",
]
N_OBS = len(FEATURES)
MASKS = {
    "rl": (),
    "rl_no_forecast": ("P_g", "P_h", "forecast_valid"),
    "rl_no_messages": ("B_g", "B_h", "R_g", "R_h", "eta_min"),
}
RLV2 = PROJECT_ROOT / "results" / "ut05" / "rl_v2"


def _other(g):
    return "EW" if g == "NS" else "NS"


# ---------------------------------------------------------------------------- network (numpy forward)
def init_params(rng, sizes=(N_OBS, 64, 64, len(ACTIONS))):
    params = []
    for a, b in zip(sizes, sizes[1:]):
        params.append((rng.standard_normal((a, b)) * math.sqrt(2.0 / a)).astype(np.float32))
        params.append(np.zeros(b, dtype=np.float32))
    return params


def q_values(params, x):
    h = x
    for k in range(0, len(params) - 2, 2):
        h = np.maximum(h @ params[k] + params[k + 1], 0.0)
    return h @ params[-2] + params[-1]


# ---------------------------------------------------------------------------- policy (runs inside workers)
class RLv2Policy:
    name = "rl_v2"

    def __init__(self, config, params, epsilon, variant, rng):
        self.config = config
        self.params = params
        self.epsilon = epsilon
        self.rng = rng
        self.mask = np.ones(N_OBS, dtype=np.float32)
        for f in MASKS[variant]:
            self.mask[FEATURES.index(f)] = 0.0
        self.context = {}
        self.obs = None          # observation of this epoch's decision (None during yellow/all-red)
        self.action = None       # requested action index
        self.executed = None     # executed action index (after the shield)
        self.requests = {a: 0 for a in ACTIONS}

    def observe(self, inp):
        ctx = self.context
        g = inp.green_group
        h = _other(g)
        inter = inp.intersection
        f = dict.fromkeys(FEATURES, 0.0)
        fc = inp.forecast
        for grp, tag in ((g, "g"), (h, "h")):
            n = q = p = 0.0
            for lane in inter.lanes_in(grp):
                ql, nl = inp.lanes[lane.lane_id]
                n += nl
                q += ql
                p += max(ql, fc.values[lane.lane_id]) if fc.valid else ql
            f[f"n_{tag}"], f[f"q_{tag}"], f[f"P_{tag}"] = n / LANE_CAP, q / LANE_CAP, p / LANE_CAP
        f["forecast_valid"] = float(fc.valid)
        if inp.messages:
            blocking, release = CooperativePolicy.adjustments(None, inp)
            f["B_g"], f["B_h"] = blocking[g], blocking[h]
            f["R_g"], f["R_h"] = release[g] / 10.0, release[h] / 10.0
        t = ctx.get("t", 0)
        etas = [m.eta_s - (t - m.sim_time_s) for m in ctx.get("eta_messages", ())]
        f["eta_min"] = min(1.0, max(0.0, min(etas) / 60.0)) if etas else 1.0
        view = ctx["view"]
        f["green_is_NS"] = float(g == "NS")
        f["green_elapsed"] = view.elapsed_s / 60.0
        f["remaining_green"] = max(0.0, view.next_switch_s - t) / 30.0
        f["max_lane_stopped"] = max(inp.lanes[l.lane_id][0] for l in inter.lanes) / LANE_CAP
        amb = ctx.get("ambulances", ())
        if amb:
            f["amb_present"] = 1.0
            f["amb_on_g"] = float(any(a.group == g for a in amb))
            f["amb_on_h"] = float(any(a.group == h for a in amb))
            f["amb_dist"] = min(a.dist_m for a in amb) / 300.0
            f["amb_eta"] = min(1.0, min(a.eta_here_s for a in amb) / 60.0)
        else:
            f["amb_dist"] = f["amb_eta"] = 1.0
        ped = ctx.get("ped")
        if ped:
            f["ped_wait_h"], f["ped_maxwait_h"] = ped["waiting"][h] / 10.0, ped["max_wait"][h] / 60.0
            f["ped_on_g"] = ped["on_crossing"][g] / 5.0
            f["ped_wait_g"], f["ped_maxwait_g"] = ped["waiting"][g] / 10.0, ped["max_wait"][g] / 60.0
        f["bias"] = 1.0
        return np.array([f[k] for k in FEATURES], dtype=np.float32) * self.mask

    def decide(self, inp, fallback_reason=""):
        self.executed = None
        if inp.green_group is None:
            self.obs = self.action = None
            return PolicyOutput(HOLD, "rl_transition")
        self.obs = self.observe(inp)
        if self.epsilon > 0 and self.rng.random() < self.epsilon:
            a, why = self.rng.randrange(len(ACTIONS)), "rl_explore"
        else:
            a, why = int(np.argmax(q_values(self.params, self.obs))), "rl_greedy"
        self.action = a
        self.requests[ACTIONS[a]] += 1
        return PolicyOutput(ACTIONS[a], why)

    def commit(self, applied):
        if self.obs is not None:
            self.executed = ACTIONS.index(applied)


def _coordinator_class():
    from .coordinator import ExtendedCoordinator

    class RLv2Coordinator(ExtendedCoordinator):
        """ExtendedCoordinator + RL v2 reward, insertion backlog and transition collection (read-only hooks)."""

        def setup_rl(self, learn):
            self.learn = learn
            self.pending = {j: None for j in self.agents}      # [obs, action, R, k]
            self.transitions = []
            self.reward_sum = 0.0
            self.reward_n = 0
            self._first_edge = {}
            self.entry_tls = {}
            for j, inter in self.topology.items():
                for lane in inter.lanes:
                    if lane.upstream_tls is None:
                        self.entry_tls[lane.lane_id.rsplit("_", 1)[0]] = j
            self.backlog_sum = 0

        def backlog(self, conn):
            out = {j: 0 for j in self.agents}
            for vid in conn.simulation.getPendingVehicles():
                e = self._first_edge.get(vid)
                if e is None:
                    e = self._first_edge[vid] = conn.vehicle.getRoute(vid)[0]
                j = self.entry_tls.get(e)
                if j is not None:
                    out[j] += 1
            return out

        def after_epoch(self, conn, t, snap, views):
            back = self.backlog(conn)
            self.backlog_sum += sum(back.values())
            own = {}
            for j, inter in self.topology.items():
                stopped = [snap.lanes[l.lane_id].halting for l in inter.lanes]
                ped = (self._ped or {}).get(j)
                peds = (ped["waiting"]["NS"] + ped["waiting"]["EW"]) if ped else 0
                amb = sum(1 for a in self._seen.get(j, ()) if a.speed_mps < 0.1)
                own[j] = sum(stopped) + 1.0 * peds + 10.0 * amb + 0.5 * max(stopped) + back[j]
            for j, agent in self.agents.items():
                nb = self.topology[j].neighbors
                r = -(own[j] + NEIGHBOUR_WEIGHT * (sum(own[k] for k in nb) / len(nb) if nb else 0.0)) / NORMALISER
                self.reward_sum += r
                self.reward_n += 1
                p = self.pending[j]
                if p is not None:
                    p[2] += (GAMMA ** p[3]) * r
                    p[3] += 1
                pol = agent.policy
                if pol.obs is not None and pol.executed is not None:
                    if p is not None and self.learn:
                        self.transitions.append((p[0], p[1], p[2], pol.obs, GAMMA ** p[3]))
                    self.pending[j] = [pol.obs, pol.executed, 0.0, 0]

    return RLv2Coordinator


# ---------------------------------------------------------------------------- one episode (worker entry point)
def run_episode(task):
    """task: dict(mode, variant, params, epsilon, scenario, seed, end_s, routes, out_dir, keep_outputs, learn, rng_seed)."""
    import sys
    sys.dont_write_bytecode = True
    from .config import UT05Config
    from .coordinator import ExtendedCoordinator
    from .pedestrians import PedestrianMonitor, PedestrianSafetySupervisor, load_peds_network
    from .rl import AlwaysSwitchPolicy
    from .emergency import EmergencySafetySupervisor
    net = load_peds_network()
    mode = task["mode"]
    out = Path(task["out_dir"])
    t0 = time.perf_counter()
    rl = mode.startswith("rl")
    if rl or mode == "always_switch":
        cfg = UT05Config(mode="rl")
    else:
        cfg = UT05Config(mode=mode)
    common = dict(end_s=task["end_s"], log_every_s=task.get("log_every_s", 0), network=net,
                  ped_monitor=PedestrianMonitor(net), gui=task.get("gui", False), demo=task.get("demo"),
                  gui_delay_ms=task.get("gui_delay_ms", 100), verbose=task.get("gui", False))
    if rl:
        rng = random.Random(task["rng_seed"])
        params = [np.asarray(p, dtype=np.float32) for p in task["params"]]
        coord = _coordinator_class()(cfg, task["scenario"], task["seed"], task["routes"], out,
                                     policy_factory=lambda c: RLv2Policy(c, params, task["epsilon"],
                                                                         task.get("variant", mode), rng),
                                     supervisor_cls=PedestrianSafetySupervisor, **common)
        coord.setup_rl(task["learn"])
    elif mode == "always_switch":
        coord = ExtendedCoordinator(cfg, task["scenario"], task["seed"], task["routes"], out,
                                    policy_factory=AlwaysSwitchPolicy, supervisor_cls=PedestrianSafetySupervisor,
                                    **common)
    else:
        sup = PedestrianSafetySupervisor if mode == "full_rules" else EmergencySafetySupervisor
        coord = ExtendedCoordinator(cfg, task["scenario"], task["seed"], task["routes"], out, supervisor_cls=sup,
                                    **common)
    s = coord.run()
    res = {"mode": task.get("label", mode), "scenario": task["scenario"], "seed": task["seed"], "completed": s["completed"],
           "error": s.get("error"), "wall_s": round(time.perf_counter() - t0, 1),
           "mean_network_queue_veh": s.get("mean_network_queue_veh"), "switches_applied": s.get("switches_applied"),
           "extensions": s.get("emergency_extensions_sent"), "vetoes": s.get("supervisor_vetoes", {})}
    if rl:
        res["reward_per_agent_epoch"] = coord.reward_sum / max(coord.reward_n, 1)
        res["requests"] = {a: sum(ag.policy.requests[a] for ag in coord.agents.values()) for a in ACTIONS}
        res["mean_backlog"] = coord.backlog_sum / max(coord.reward_n / 4, 1)
        if task["learn"]:
            tr = coord.transitions
            res["transitions"] = (np.stack([x[0] for x in tr]), np.array([x[1] for x in tr], dtype=np.int64),
                                  np.array([x[2] for x in tr], dtype=np.float32), np.stack([x[3] for x in tr]),
                                  np.array([x[4] for x in tr], dtype=np.float32)) if tr else None
    if not task.get("keep_outputs"):
        shutil.rmtree(out, ignore_errors=True)
    return res


# ---------------------------------------------------------------------------- learner (main process, torch)
class Replay:
    def __init__(self, cap=200_000):
        self.cap, self.n, self.i = cap, 0, 0
        self.s = np.zeros((cap, N_OBS), np.float32)
        self.a = np.zeros(cap, np.int64)
        self.r = np.zeros(cap, np.float32)
        self.s2 = np.zeros((cap, N_OBS), np.float32)
        self.g = np.zeros(cap, np.float32)

    def add(self, batch):
        s, a, r, s2, g = batch
        for k in range(len(a)):
            self.s[self.i], self.a[self.i], self.r[self.i], self.s2[self.i], self.g[self.i] = s[k], a[k], r[k], s2[k], g[k]
            self.i = (self.i + 1) % self.cap
            self.n = min(self.n + 1, self.cap)

    def sample(self, rng, n):
        idx = rng.integers(0, self.n, n)
        return self.s[idx], self.a[idx], self.r[idx], self.s2[idx], self.g[idx]


class Learner:
    def __init__(self, seed=0, lr=1e-3, tau=0.01, batch=256):
        import torch
        torch.manual_seed(seed)
        torch.set_num_threads(2)
        self.torch = torch
        self.net = self._mlp()
        self.tgt = self._mlp()
        self.set_params(init_params(np.random.default_rng(seed)))
        self.tgt.load_state_dict(self.net.state_dict())
        self.opt = torch.optim.Adam(self.net.parameters(), lr=lr)
        self.tau, self.batch = tau, batch
        self.rng = np.random.default_rng(seed)
        self.replay = Replay()
        self.losses = []

    def _mlp(self):
        nn = self.torch.nn
        return nn.Sequential(nn.Linear(N_OBS, 64), nn.ReLU(), nn.Linear(64, 64), nn.ReLU(), nn.Linear(64, len(ACTIONS)))

    def params(self):
        out = []
        for m in self.net:
            if hasattr(m, "weight"):
                out += [m.weight.detach().numpy().T.copy(), m.bias.detach().numpy().copy()]
        return out

    def set_params(self, params):
        torch = self.torch
        layers = [m for m in self.net if hasattr(m, "weight")]
        with torch.no_grad():
            for k, m in enumerate(layers):
                m.weight.copy_(torch.from_numpy(np.ascontiguousarray(params[2 * k].T)))
                m.bias.copy_(torch.from_numpy(params[2 * k + 1]))

    def train(self, steps):
        torch = self.torch
        if self.replay.n < 2000:
            return None
        tot = 0.0
        for _ in range(steps):
            s, a, r, s2, g = (torch.from_numpy(x) for x in self.replay.sample(self.rng, self.batch))
            q = self.net(s).gather(1, a[:, None]).squeeze(1)
            with torch.no_grad():
                a2 = self.net(s2).argmax(1, keepdim=True)                 # Double DQN: online selects
                target = r + g * self.tgt(s2).gather(1, a2).squeeze(1)  # target evaluates
            loss = torch.nn.functional.smooth_l1_loss(q, target)
            self.opt.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(self.net.parameters(), 10.0)
            self.opt.step()
            with torch.no_grad():
                for p, pt in zip(self.net.parameters(), self.tgt.parameters()):
                    pt.mul_(1 - self.tau).add_(self.tau * p)
            tot += float(loss)
        self.losses.append(tot / steps)
        return tot / steps


def save_params(params, path):
    np.savez(path, *params)


def load_params(path):
    d = np.load(path)
    return [d[f"arr_{k}"] for k in range(len(d.files))]


def worker_init():
    os.environ.setdefault("LOKY_MAX_CPU_COUNT", str(os.cpu_count() or 1))
    import sys
    sys.dont_write_bytecode = True
