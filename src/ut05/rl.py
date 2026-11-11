"""Light RL proof-of-concept (UT-05 part C): one tabular Q-learning policy shared by the 4 agents.

Observation (discretised from what the UT-04 agent already sees):
    (bucket(vehicles on green lanes), bucket(stopped on red lanes), green-elapsed bucket, ambulance flag)
    ambulance flag: 0 none, 1 on a green approach, 2 on a red approach (own incoming lanes only)
    During yellow / all-red the state is ("transition",) and the only action is HOLD.
Actions: HOLD / SWITCH (requests). The UT-04 SignalSafetySupervisor stays as a SHIELD: a vetoed
SWITCH is not executed, and the Q-update uses the EXECUTED action.
Reward per agent and epoch: -(stopped vehicles on its 4 lanes) - w_e * (ambulances stopped on them), / 10.
"""

import json
import random
from collections import defaultdict

from multi_agent.policies import HOLD, SWITCH, PolicyOutput

Q_BUCKETS = (0, 1, 3, 6, 11, 21)        # lower bounds
ELAPSED_BUCKETS = (0, 10, 20, 30)


def bucket(x, bounds):
    return max(k for k, b in enumerate(bounds) if x >= b)


class QTable:
    def __init__(self, alpha=0.1, gamma=0.9, epsilon=0.2, ambulance_weight=5.0, seed=0):
        self.q = defaultdict(lambda: [0.0, 0.0])
        self.alpha, self.gamma, self.epsilon = alpha, gamma, epsilon
        self.ambulance_weight = ambulance_weight
        self.rng = random.Random(seed)
        self.learning = True
        self.updates = 0

    def act(self, state):
        if state == ("transition",):
            return 0, "rl_transition"
        if self.learning and self.rng.random() < self.epsilon:
            return self.rng.randrange(2), "rl_explore"
        v = self.q[state]
        return (1 if v[1] > v[0] else 0), "rl_greedy"

    def update(self, s, a, r, s2):
        target = r + self.gamma * (self.q[s2][0] if s2 == ("transition",) else max(self.q[s2]))
        self.q[s][a] += self.alpha * (target - self.q[s][a])
        self.updates += 1

    def to_json(self):
        return {"alpha": self.alpha, "gamma": self.gamma, "ambulance_weight": self.ambulance_weight,
                "q": {"|".join(map(str, k)): v for k, v in self.q.items()}}

    @classmethod
    def from_json(cls, d):
        t = cls(d["alpha"], d["gamma"], 0.0, d["ambulance_weight"])
        for k, v in d["q"].items():
            parts = k.split("|")
            t.q[tuple(int(p) if p.lstrip("-").isdigit() else p for p in parts)] = list(v)
        return t


class RLPolicy:
    """Per-agent wrapper around the shared QTable (one instance per agent, same table)."""
    name = "rl"

    def __init__(self, config, table):
        self.config = config
        self.table = table
        self.context = {}
        self.pending = None            # (state, executed action) of the previous epoch
        self.last = None               # (state, requested action) of this epoch
        self.episode_reward = 0.0

    def observe(self, inp):
        g = inp.green_group
        stopped = sum(inp.lanes[l.lane_id][0] for l in inp.intersection.lanes)
        amb = self.context.get("ambulances", ())
        amb_stopped = sum(1 for a in amb if a.speed_mps < 0.1)
        reward = -(stopped + self.table.ambulance_weight * amb_stopped) / 10.0
        if g is None:
            return ("transition",), reward
        h = "EW" if g == "NS" else "NS"
        served = sum(inp.lanes[l.lane_id][1] for l in inp.intersection.lanes_in(g))
        waiting = sum(inp.lanes[l.lane_id][0] for l in inp.intersection.lanes_in(h))
        view = self.context.get("view")
        elapsed = view.elapsed_s if view is not None else 0
        flag = 0
        if amb:
            flag = 1 if any(a.group == g for a in amb) else 2
        return (bucket(served, Q_BUCKETS), bucket(waiting, Q_BUCKETS), bucket(elapsed, ELAPSED_BUCKETS), flag), reward

    def decide(self, inp, fallback_reason=""):
        state, reward = self.observe(inp)
        if self.pending is not None:
            if self.table.learning:
                self.table.update(*self.pending, reward, state)
            self.episode_reward += reward
        a, reason = self.table.act(state)
        self.last = (state, a)
        return PolicyOutput((HOLD, SWITCH)[a], reason)

    def commit(self, applied):
        """Called by the coordinator with the EXECUTED action (shield-aware learning)."""
        if self.last is not None:
            self.pending = (self.last[0], 1 if applied == SWITCH else 0)


def save_table(table, path):
    path.write_text(json.dumps(table.to_json()), encoding="utf-8")


def load_table(path):
    return QTable.from_json(json.loads(path.read_text(encoding="utf-8")))


class AlwaysSwitchPolicy:
    """Trivial rule: request SWITCH at every epoch; the supervisor's min-green check decides when it happens."""
    name = "always_switch"

    def __init__(self, config=None):
        self.config = config
        self.context = {}

    def decide(self, inp, fallback_reason=""):
        return PolicyOutput(SWITCH, "always_switch")
