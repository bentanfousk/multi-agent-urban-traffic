"""Verified network and signal-program facts for the UT-04 agents (read-only).

Everything is read from the accepted files, never typed in by hand:
- incoming lanes, approach groups, TLS link indices: config/intersection_lanes.json
- movements (link index -> direction -> outgoing lane): network/urban.net.xml
- phase indices, durations, states and names: config/traffic_lights.add.xml

`load_topology()` cross-checks the three sources and raises `TopologyError`
on any disagreement, so the agents never run on an unverified mapping.
"""

import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
NET_FILE = PROJECT_ROOT / "network" / "urban.net.xml"
TLS_FILE = PROJECT_ROOT / "config" / "traffic_lights.add.xml"
MAPPING_FILE = PROJECT_ROOT / "config" / "intersection_lanes.json"
PROGRAM_ID = "baseline_fixed"
GROUPS = ("NS", "EW")


class TopologyError(ValueError):
    pass


@dataclass(frozen=True)
class Phase:
    index: int
    name: str
    duration_s: int
    state: str
    kind: str            # "green" | "yellow" | "all_red"
    group: str | None    # served approach group for green/yellow phases


@dataclass(frozen=True)
class Movement:
    link_index: int
    direction: str       # r / s / l
    to_lane: str
    downstream_tls: str | None   # neighbour that owns `to_lane` as an incoming lane


@dataclass(frozen=True)
class IncomingLane:
    lane_id: str
    group: str
    approach: str
    upstream_tls: str | None     # neighbour this lane comes from (None for boundary lanes)
    link_indices: tuple
    movements: tuple
    length_m: float


@dataclass(frozen=True)
class Intersection:
    tls_id: str
    lanes: tuple                 # IncomingLane, sorted by lane ID
    phases: tuple                # Phase, program order
    neighbors: tuple

    def lanes_in(self, group):
        return [lane for lane in self.lanes if lane.group == group]

    @property
    def green_phases(self):
        return {p.index: p for p in self.phases if p.kind == "green"}

    def yellow_after(self, green_index):
        """Index of the yellow phase that legally ends the given green phase."""
        nxt = self.phases[(green_index + 1) % len(self.phases)]
        if self.phases[green_index].kind != "green" or nxt.kind != "yellow":
            raise TopologyError(f"{self.tls_id}: phase {green_index} is not a green followed by yellow")
        return nxt.index

    def lane(self, lane_id):
        return next(lane for lane in self.lanes if lane.lane_id == lane_id)


def _group_of_links(links, lanes):
    groups = {lane["group"] for lane in lanes if set(lane["tls_link_indices"]) & links}
    if len(groups) != 1:
        raise TopologyError(f"links {sorted(links)} serve groups {sorted(groups)}")
    return groups.pop()


def load_phases(tls_id, mapping_lanes, tls_file=TLS_FILE, program_id=PROGRAM_ID):
    """Phases of the static program, classified from their state strings and checked for legality."""
    logic = next((x for x in ET.parse(tls_file).getroot().iter("tlLogic")
                  if x.get("id") == tls_id and x.get("programID") == program_id), None)
    if logic is None or logic.get("type") != "static":
        raise TopologyError(f"{tls_id}: no static program {program_id!r}")
    phases = []
    for i, p in enumerate(logic.iter("phase")):
        state = p.get("state")
        green = {k for k, c in enumerate(state) if c in "Gg"}
        yellow = {k for k, c in enumerate(state) if c in "yY"}
        if green and not yellow:
            kind, group = "green", _group_of_links(green, mapping_lanes)
        elif yellow and not green:
            kind, group = "yellow", _group_of_links(yellow, mapping_lanes)
        elif set(state) == {"r"}:
            kind, group = "all_red", None
        else:
            raise TopologyError(f"{tls_id} phase {i}: unclassifiable state {state}")
        phases.append(Phase(i, p.get("name"), int(float(p.get("duration"))), state, kind, group))
    # Legal cycle: every green -> yellow on exactly its links -> all-red -> next green.
    n = len(phases)
    for p in phases:
        if p.kind == "green":
            y, r = phases[(p.index + 1) % n], phases[(p.index + 2) % n]
            green_links = {k for k, c in enumerate(p.state) if c in "Gg"}
            yellow_links = {k for k, c in enumerate(y.state) if c in "yY"}
            if y.kind != "yellow" or yellow_links != green_links or r.kind != "all_red":
                raise TopologyError(f"{tls_id}: green phase {p.index} is not followed by yellow + all-red")
    if sorted(p.group for p in phases if p.kind == "green") != sorted(GROUPS):
        raise TopologyError(f"{tls_id}: expected one green phase per group {GROUPS}")
    return tuple(phases)


def load_net_connections(net_file=NET_FILE):
    """{tls_id: {link_index: (from_lane, to_lane, dir)}} and {edge_id: to_node} from the compiled net."""
    root = ET.parse(net_file).getroot()
    edge_to = {e.get("id"): e.get("to") for e in root.iter("edge") if e.get("function") != "internal"}
    links = {}
    for c in root.iter("connection"):
        if c.get("tl") is None:
            continue
        from_lane = f"{c.get('from')}_{c.get('fromLane')}"
        to_lane = f"{c.get('to')}_{c.get('toLane')}"
        links.setdefault(c.get("tl"), {})[int(c.get("linkIndex"))] = (from_lane, to_lane, c.get("dir"))
    return links, edge_to


@lru_cache(maxsize=None)
def load_topology(mapping_file=MAPPING_FILE, net_file=NET_FILE, tls_file=TLS_FILE):
    """{tls_id: Intersection}, cross-validated between mapping, net and signal program."""
    mapping = json.loads(Path(mapping_file).read_text(encoding="utf-8"))["intersections"]
    net_links, edge_to = load_net_connections(net_file)
    tls_ids = sorted(mapping)
    if sorted(net_links) != tls_ids:
        raise TopologyError(f"TLS in net {sorted(net_links)} != mapping {tls_ids}")
    result = {}
    for j in tls_ids:
        entry = mapping[j]
        if entry["tls_id"] != j:
            raise TopologyError(f"{j}: mapping tls_id {entry['tls_id']} differs from junction ID")
        links = net_links[j]
        if sorted(links) != list(range(len(links))):
            raise TopologyError(f"{j}: link indices not contiguous")
        lanes = []
        for e in sorted(entry["incoming_lanes"], key=lambda e: e["lane"]):
            net_idx = sorted(k for k, (frm, _, _) in links.items() if frm == e["lane"])
            if net_idx != sorted(e["tls_link_indices"]):
                raise TopologyError(f"{e['lane']}: mapping links {e['tls_link_indices']} != net {net_idx}")
            moves = []
            for k in net_idx:
                _, to_lane, direction = links[k]
                dest = edge_to[to_lane.rsplit("_", 1)[0]]
                moves.append(Movement(k, direction, to_lane, dest if dest in mapping else None))
            upstream = e["from_node"] if e["from_node"] in mapping else None
            lanes.append(IncomingLane(e["lane"], e["group"], e["approach_from"], upstream,
                                      tuple(net_idx), tuple(moves), float(e["length_m"])))
        if len(lanes) != 4:
            raise TopologyError(f"{j}: expected 4 incoming lanes, got {len(lanes)}")
        phases = load_phases(j, entry["incoming_lanes"], tls_file)
        if any(len(p.state) != len(links) for p in phases):
            raise TopologyError(f"{j}: state length differs from {len(links)} controlled links")
        neighbors = sorted({lane.upstream_tls for lane in lanes if lane.upstream_tls})
        result[j] = Intersection(j, tuple(lanes), phases, tuple(neighbors))
    for j, inter in result.items():   # neighbourhood must be symmetric
        for k in inter.neighbors:
            if j not in result[k].neighbors:
                raise TopologyError(f"asymmetric neighbourhood {j}-{k}")
    return result
