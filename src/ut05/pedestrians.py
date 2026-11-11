"""Pedestrians (UT-05 part B): network loader, perception, policy and supervisor rules.

Network: network/ut05_peds/ (built by scripts/build_ut05_peds_network.py). Agents keep the UT-04
LOGICAL lane IDs (X_0); SUMO's road lane is X_1 because the sidewalk is lane 0. `load_peds_network`
cross-checks mapping, net and signal program like UT-04 `load_topology`, but classifies phases on the
vehicle links only and checks the crossing links separately.

Rules (mode "ped_coop" / "ped_reactive"):
- policy: waiting score of the red group  +=  w_p x pedestrians waiting at its crossings;
          SWITCH forced (reason ped_max_wait) when a pedestrian waited >= X s at a red crossing;
- supervisor (`PedestrianSafetySupervisor`), after all UT-04 checks:
          veto SWITCH while a pedestrian is ON a crossing that the current green serves (ped_on_crossing);
          veto SWITCH before  max(min_green, crossing length / 1.2 m/s)  when pedestrians were waiting
          for that green (ped_min_green; non-binding here: 6.4 m / 1.2 = 5.3 s < 10 s).
"""

import csv
import json
import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from multi_agent.policies import HOLD, SWITCH, CooperativePolicy, PolicyOutput, ReactivePolicy, switch_rule
from multi_agent.topology import (GROUPS, Intersection, IncomingLane, Movement, Phase, PROJECT_ROOT,
                                  TopologyError, load_net_connections)
from multi_agent.policies import observed_gap

from .emergency import EmergencySafetySupervisor
from .coordinator import NetworkSpec

PEDS_DIR = PROJECT_ROOT / "network" / "ut05_peds"
PEDS_NET = PEDS_DIR / "urban_peds.net.xml"
PEDS_TLS = PEDS_DIR / "traffic_lights_peds.add.xml"
PEDS_MAPPING = PEDS_DIR / "intersection_lanes_peds.json"


@dataclass(frozen=True)
class Crossing:
    tls_id: str
    edge: str
    link_index: int
    length_m: float
    served_group: str
    crossed_arm: str
    walkingareas: tuple


def logical(lane):
    return lane[:-2] + "_0" if lane.endswith("_1") and not lane.startswith(":") else lane


def _phases(tls_id, tls_file, vehicle_links, crossings):
    logic = next((x for x in ET.parse(tls_file).getroot().iter("tlLogic")
                  if x.get("id") == tls_id and x.get("programID") == "baseline_fixed"), None)
    if logic is None:
        raise TopologyError(f"{tls_id}: no static program baseline_fixed")
    phases = []
    for i, p in enumerate(logic.iter("phase")):
        state = p.get("state")
        veh = {k: state[k] for k in vehicle_links}
        green = {k for k, c in veh.items() if c in "Gg"}
        yellow = {k for k, c in veh.items() if c in "yY"}
        groups = {vehicle_links[k] for k in green | yellow}
        if green and not yellow and len(groups) == 1:
            kind = "green"
        elif yellow and not green and len(groups) == 1:
            kind = "yellow"
        elif not green and not yellow and set(state) == {"r"}:
            kind, groups = "all_red", {None}
        else:
            raise TopologyError(f"{tls_id} phase {i}: unclassifiable state {state}")
        group = groups.pop()
        for c in crossings:           # crossing green exactly in the green of its served group
            should = kind == "green" and group == c.served_group
            if (state[c.link_index] in "Gg") != should:
                raise TopologyError(f"{tls_id} phase {i}: crossing {c.edge} state {state[c.link_index]!r}")
        phases.append(Phase(i, p.get("name"), int(float(p.get("duration"))), state, kind, group))
    n = len(phases)
    for p in phases:
        if p.kind == "green":
            y, r = phases[(p.index + 1) % n], phases[(p.index + 2) % n]
            g_links = {k for k in vehicle_links if p.state[k] in "Gg"}
            y_links = {k for k in vehicle_links if y.state[k] in "yY"}
            if y.kind != "yellow" or y_links != g_links or r.kind != "all_red":
                raise TopologyError(f"{tls_id}: green phase {p.index} is not followed by yellow + all-red")
    if sorted(p.group for p in phases if p.kind == "green") != sorted(GROUPS):
        raise TopologyError(f"{tls_id}: expected one green phase per group")
    return tuple(phases)


def load_peds_network(mapping_file=PEDS_MAPPING, net_file=PEDS_NET, tls_file=PEDS_TLS):
    mapping = json.loads(Path(mapping_file).read_text(encoding="utf-8"))["intersections"]
    net_links, edge_to = load_net_connections(net_file)
    if sorted(net_links) != sorted(mapping):
        raise TopologyError("TLS set differs between net and mapping")
    topology, alias, crossings_all = {}, {}, {}
    for j in sorted(mapping):
        entry = mapping[j]
        links = net_links[j]
        if sorted(links) != list(range(len(links))) or len(links) != entry["n_links"]:
            raise TopologyError(f"{j}: link indices not contiguous / count differs")
        crossings = tuple(Crossing(j, c["edge"], c["link_index"], c["length_m"], c["served_group"],
                                   c["crossed_arm"], tuple(c["walkingareas"])) for c in entry["crossings"])
        for c in crossings:
            if links[c.link_index][1].rsplit("_", 1)[0] != c.edge and links[c.link_index][0].rsplit("_", 1)[0] != c.edge:
                raise TopologyError(f"{j}: link {c.link_index} is not crossing {c.edge}")
        lanes, vehicle_links = [], {}
        for e in sorted(entry["incoming_lanes"], key=lambda e: e["logical_lane"]):
            net_idx = sorted(k for k, (frm, _, _) in links.items() if frm == e["lane"])
            if net_idx != sorted(e["tls_link_indices"]):
                raise TopologyError(f"{e['lane']}: mapping links {e['tls_link_indices']} != net {net_idx}")
            moves = []
            for k in net_idx:
                _, to_lane, direction = links[k]
                dest = edge_to[to_lane.rsplit("_", 1)[0]]
                moves.append(Movement(k, direction, logical(to_lane), dest if dest in mapping else None))
                vehicle_links[k] = e["group"]
            upstream = e["from_node"] if e["from_node"] in mapping else None
            lanes.append(IncomingLane(e["logical_lane"], e["group"], e["approach_from"], upstream, tuple(net_idx),
                                      tuple(moves), float(e["length_m"])))
            alias[e["logical_lane"]] = e["lane"]
        if len(lanes) != 4:
            raise TopologyError(f"{j}: expected 4 incoming lanes")
        phases = _phases(j, tls_file, vehicle_links, crossings)
        if any(len(p.state) != len(links) for p in phases):
            raise TopologyError(f"{j}: state length differs from {len(links)} controlled links")
        neighbors = sorted({lane.upstream_tls for lane in lanes if lane.upstream_tls})
        topology[j] = Intersection(j, tuple(lanes), phases, tuple(neighbors))
        crossings_all[j] = crossings
    return NetworkSpec("ut05_peds", topology, alias, Path(net_file), Path(tls_file), crossings_all)


# ---------------------------------------------------------------------------- perception
class PedestrianMonitor:
    """Read-only pedestrian perception at decision epochs (TraCI edge/person calls)."""

    FIELDS = ["sim_time_s", "tls", "crossing", "served_group", "crossing_green", "on_crossing", "waiting",
              "max_wait_s"]

    def __init__(self, network):
        self.network = network
        self.max_wait_seen = 0.0
        self.samples = 0
        self.waiting_sum = 0

    def start(self, conn, run_dir):
        self.fh = open(Path(run_dir) / "ped_samples.csv", "w", newline="", encoding="utf-8")
        self.w = csv.DictWriter(self.fh, self.FIELDS)
        self.w.writeheader()

    def on_step(self, conn, t):
        pass

    def epoch(self, conn, t, views):
        out = {}
        person = conn.person
        for j, crossings in self.network.crossings.items():
            ctx = {"on_crossing": {g: 0 for g in GROUPS}, "waiting": {g: 0 for g in GROUPS},
                   "max_wait": {g: 0.0 for g in GROUPS}, "len": {g: 0.0 for g in GROUPS}}
            on_wa = {}
            for c in crossings:
                for wa in c.walkingareas:
                    if wa not in on_wa:
                        on_wa[wa] = conn.edge.getLastStepPersonIDs(wa)
            for c in crossings:
                g = c.served_group
                on = len(conn.edge.getLastStepPersonIDs(c.edge))
                waiting, max_w = 0, 0.0
                for wa in c.walkingareas:
                    for pid in on_wa[wa]:
                        if person.getNextEdge(pid) == c.edge and person.getSpeed(pid) < 0.1:
                            waiting += 1
                            max_w = max(max_w, person.getWaitingTime(pid))
                ctx["on_crossing"][g] += on
                ctx["waiting"][g] += waiting
                ctx["max_wait"][g] = max(ctx["max_wait"][g], max_w)
                ctx["len"][g] = max(ctx["len"][g], c.length_m)
                self.max_wait_seen = max(self.max_wait_seen, max_w)
                self.waiting_sum += waiting
                state = views[j].state
                self.w.writerow({"sim_time_s": t, "tls": j, "crossing": c.edge, "served_group": g,
                                 "crossing_green": int(state[c.link_index] in "Gg"), "on_crossing": on,
                                 "waiting": waiting, "max_wait_s": round(max_w, 1)})
            out[j] = ctx
        self.samples += 1
        return out

    def close(self):
        if getattr(self, "fh", None):
            self.fh.close()

    def summary(self):
        return {"epochs": self.samples, "max_wait_seen_s": round(self.max_wait_seen, 1),
                "waiting_person_epochs": self.waiting_sum}


# ---------------------------------------------------------------------------- policy
def _other(g):
    return "EW" if g == "NS" else "NS"


class PedMixin:
    def ped_adjust(self, inp, base):
        ped = (getattr(self, "context", {}) or {}).get("ped")
        if inp.green_group is None or ped is None or base.served_score is None:
            return base
        g, h = inp.green_group, _other(inp.green_group)
        if ped["max_wait"][h] >= self.config.ped_max_wait_s and ped["waiting"][h] > 0:
            return PolicyOutput(SWITCH, "ped_max_wait", base.served_score, base.waiting_score, base.used_forecast,
                                base.fallback_reason, base.used_messages, base.coop_terms)
        waiting = base.waiting_score + self.config.ped_weight * ped["waiting"][h]
        gap = observed_gap(inp) or (base.served_score == 0 and ped["waiting"][h] > 0)
        action, reason = switch_rule(base.served_score, waiting, self.config.switch_threshold_veh, gap)
        if action != base.action:
            reason = f"ped_{reason}"
        return PolicyOutput(action, reason, base.served_score, waiting, base.used_forecast, base.fallback_reason,
                            base.used_messages, base.coop_terms)


class PedCooperativePolicy(PedMixin, CooperativePolicy):
    name = "ped_coop"

    def __init__(self, config):
        super().__init__(config)
        self.context = {}

    def decide(self, inp, fallback_reason=""):
        return self.ped_adjust(inp, CooperativePolicy.decide(self, inp, fallback_reason))


class PedReactivePolicy(PedMixin, ReactivePolicy):
    name = "ped_reactive"

    def __init__(self, config):
        super().__init__(config)
        self.context = {}

    def decide(self, inp, fallback_reason=""):
        return self.ped_adjust(inp, ReactivePolicy.decide(self, inp, fallback_reason))


def make_ped_policy(config):
    return PedCooperativePolicy(config) if config.mode == "ped_coop" else PedReactivePolicy(config)


# ---------------------------------------------------------------------------- supervisor
class PedestrianSafetySupervisor(EmergencySafetySupervisor):
    """UT-04 (+ EXTEND) checks first; pedestrian checks only on a SWITCH that passed them all."""

    def __init__(self, topology, config):
        super().__init__(topology, config)
        self.ped_context = {j: None for j in topology}

    def _review(self, tls_id, request, view):
        verdict = super()._review(tls_id, request, view)
        if verdict.approved != SWITCH or not self.config.ped_rules:
            return verdict
        ped = self.ped_context.get(tls_id)
        green = self.topology[tls_id].green_phases[view.phase]
        if ped is None:
            return verdict
        g = green.group
        if ped["on_crossing"][g] > 0:
            return type(verdict)(HOLD, "ped_on_crossing")
        ped_min = max(self.config.min_green_s, math.ceil(ped["len"][g] / self.config.ped_speed_mps))
        if (ped["waiting"][g] > 0 or ped["on_crossing"][g] > 0) and view.elapsed_s < ped_min:
            return type(verdict)(HOLD, "ped_min_green")
        return verdict


class GreenEndPedestrianMonitor(PedestrianMonitor):
    """PedestrianMonitor + per-step record of every green termination (UT-05 audit).

    Called by the coordinator at the first step a green is no longer shown (yellow observed at t):
    counts persons on the crossings that the ended green served, and records who ended it
    (AGENT = approved SWITCH at t-1, PROGRAM = the 30 s timeout). Read-only; control is unchanged.
    """

    END_FIELDS = ["sim_time_s", "tls", "green_group", "cause", "persons_on_served_crossings"]

    def start(self, conn, run_dir):
        super().start(conn, run_dir)
        self.end_fh = open(Path(run_dir) / "green_ends.csv", "w", newline="", encoding="utf-8")
        self.end_w = csv.DictWriter(self.end_fh, self.END_FIELDS)
        self.end_w.writeheader()
        self.ends = {"AGENT": [0, 0], "PROGRAM": [0, 0]}     # cause -> [ends, ends with persons on crossing]

    def on_green_end(self, conn, t, tls, group, cause):
        n = sum(len(conn.edge.getLastStepPersonIDs(c.edge)) for c in self.network.crossings[tls]
                if c.served_group == group)
        self.ends[cause][0] += 1
        self.ends[cause][1] += n > 0
        self.end_w.writerow({"sim_time_s": t, "tls": tls, "green_group": group, "cause": cause,
                             "persons_on_served_crossings": n})

    def close(self):
        super().close()
        if getattr(self, "end_fh", None):
            self.end_fh.close()

    def summary(self):
        return {**super().summary(),
                "agent_green_ends": self.ends["AGENT"][0], "agent_green_ends_with_peds_on_crossing": self.ends["AGENT"][1],
                "program_green_ends": self.ends["PROGRAM"][0],
                "program_green_ends_with_peds_on_crossing": self.ends["PROGRAM"][1]}
