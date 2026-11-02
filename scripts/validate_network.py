"""Structural validation of the 2x2 urban road network (UT-01, Step 2.3).

Checks the plain XML sources in `network/` and the generated
`network/urban.net.xml` against the locked network specification.
The expected specification is defined here independently of
build_network.py so the build output is checked, not trusted.

Usage (from the project root):
    python scripts/validate_network.py
"""

import math
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
NETWORK_DIR = PROJECT_ROOT / "network"

NODES_FILE = NETWORK_DIR / "nodes.nod.xml"
EDGES_FILE = NETWORK_DIR / "edges.edg.xml"
NET_FILE = NETWORK_DIR / "urban.net.xml"

# Make sumolib importable from SUMO_HOME/tools if it is not installed as a package.
if "SUMO_HOME" in os.environ:
    sys.path.append(str(Path(os.environ["SUMO_HOME"]) / "tools"))
try:
    import sumolib
except ImportError:
    print("ERROR: sumolib not found. Install it or set SUMO_HOME.", file=sys.stderr)
    sys.exit(1)

# ---------------------------------------------------------------------------
# Expected specification
# ---------------------------------------------------------------------------
SPEED_LIMIT = 13.89
SPACING = 300.0
TOLERANCE = 0.01

INTERSECTIONS = {"J1": (0, 300), "J2": (300, 300), "J3": (0, 0), "J4": (300, 0)}
BOUNDARY_NODES = {
    "N1": (0, 600), "N2": (300, 600),
    "S1": (0, -300), "S2": (300, -300),
    "W1": (-300, 300), "W2": (-300, 0),
    "E1": (600, 300), "E2": (600, 0),
}
ALL_NODES = {**INTERSECTIONS, **BOUNDARY_NODES}

SEGMENTS = [
    ("J1", "J2"), ("J1", "J3"), ("J2", "J4"), ("J3", "J4"),
    ("N1", "J1"), ("N2", "J2"), ("S1", "J3"), ("S2", "J4"),
    ("W1", "J1"), ("W2", "J3"), ("E1", "J2"), ("E2", "J4"),
]
# edge id -> (origin, destination)
EXPECTED_EDGES = {}
for a, b in SEGMENTS:
    EXPECTED_EDGES[f"{a}_to_{b}"] = (a, b)
    EXPECTED_EDGES[f"{b}_to_{a}"] = (b, a)

ENTRY_EDGES = {eid for eid, (src, _) in EXPECTED_EDGES.items() if src in BOUNDARY_NODES}
EXIT_EDGES = {eid for eid, (_, dst) in EXPECTED_EDGES.items() if dst in BOUNDARY_NODES}


def expected_direction(origin, junction, destination):
    """Classify a movement as 's', 'l', 'r' or 't' (U-turn) from node coordinates."""
    ox, oy = ALL_NODES[origin]
    jx, jy = ALL_NODES[junction]
    dx, dy = ALL_NODES[destination]
    in_vec = (jx - ox, jy - oy)
    out_vec = (dx - jx, dy - jy)
    cross = in_vec[0] * out_vec[1] - in_vec[1] * out_vec[0]
    dot = in_vec[0] * out_vec[0] + in_vec[1] * out_vec[1]
    if cross > 0:
        return "l"
    if cross < 0:
        return "r"
    return "s" if dot > 0 else "t"


def expected_turns():
    """Return {(in_edge, out_edge): direction} for every allowed movement at J1-J4."""
    turns = {}
    for junction in INTERSECTIONS:
        for in_edge, (origin, dst) in EXPECTED_EDGES.items():
            if dst != junction:
                continue
            for out_edge, (src, destination) in EXPECTED_EDGES.items():
                if src != junction or destination == origin:
                    continue
                turns[(in_edge, out_edge)] = expected_direction(origin, junction, destination)
    return turns


# ---------------------------------------------------------------------------
# Reporting helpers
# ---------------------------------------------------------------------------
results = {"pass": 0, "fail": 0}


def check(condition, message, detail=""):
    if condition:
        results["pass"] += 1
        print(f"[PASS] {message}")
    else:
        results["fail"] += 1
        print(f"[FAIL] {message}" + (f" -> {detail}" if detail else ""))
    return condition


def info(message):
    print(f"[INFO] {message}")


def section(title):
    print(f"\n=== {title} ===")


# ---------------------------------------------------------------------------
# Source XML checks
# ---------------------------------------------------------------------------
def validate_sources():
    section("Source XML definitions")

    nodes = {n.get("id"): n for n in ET.parse(NODES_FILE).getroot().iter("node")}
    check(set(nodes) == set(ALL_NODES) and len(nodes) == 12,
          "Exactly 12 expected named nodes defined in nodes.nod.xml",
          f"found {sorted(nodes)}")

    bad_coords = [nid for nid, (x, y) in ALL_NODES.items()
                  if nid in nodes and (abs(float(nodes[nid].get("x")) - x) > TOLERANCE
                                       or abs(float(nodes[nid].get("y")) - y) > TOLERANCE)]
    check(not bad_coords, "Node coordinates match specification", f"mismatch: {bad_coords}")

    tl_nodes = sorted(nid for nid, n in nodes.items() if n.get("type") == "traffic_light")
    check(tl_nodes == sorted(INTERSECTIONS),
          "J1-J4 defined with type=traffic_light", f"found {tl_nodes}")
    prio_nodes = sorted(nid for nid, n in nodes.items() if n.get("type") == "priority")
    check(prio_nodes == sorted(BOUNDARY_NODES),
          "Boundary nodes defined with type=priority", f"found {prio_nodes}")

    edges = {e.get("id"): e for e in ET.parse(EDGES_FILE).getroot().iter("edge")}
    check(set(edges) == set(EXPECTED_EDGES) and len(edges) == 24,
          "Exactly 24 expected directed edges defined in edges.edg.xml",
          f"unexpected={sorted(set(edges) - set(EXPECTED_EDGES))}, "
          f"missing={sorted(set(EXPECTED_EDGES) - set(edges))}")

    wrong_ends = [eid for eid, (src, dst) in EXPECTED_EDGES.items()
                  if eid in edges and (edges[eid].get("from"), edges[eid].get("to")) != (src, dst)]
    check(not wrong_ends, "Source edges have expected from/to nodes", f"wrong: {wrong_ends}")

    wrong_lanes = [eid for eid, e in edges.items() if e.get("numLanes") != "1"]
    check(not wrong_lanes, "Source edges have numLanes=1", f"wrong: {wrong_lanes}")

    wrong_speed = [eid for eid, e in edges.items()
                   if abs(float(e.get("speed", "nan")) - SPEED_LIMIT) > TOLERANCE]
    check(not wrong_speed, f"Source edges have speed={SPEED_LIMIT} m/s", f"wrong: {wrong_speed}")


# ---------------------------------------------------------------------------
# Generated network checks
# ---------------------------------------------------------------------------
def validate_network():
    net = sumolib.net.readNet(str(NET_FILE), withInternal=True)

    section("Global properties")
    lefthand = ET.parse(NET_FILE).getroot().get("lefthand", "false").lower() == "true"
    check(not lefthand, "Right-hand traffic (no lefthand flag in urban.net.xml)")

    section("Nodes")
    net_nodes = {n.getID(): n for n in net.getNodes() if not n.getID().startswith(":")}
    check(set(net_nodes) == set(ALL_NODES),
          "Exactly the 12 expected nodes exist in urban.net.xml",
          f"found {sorted(net_nodes)}")

    tl_junctions = sorted(nid for nid, n in net_nodes.items() if n.getType() == "traffic_light")
    check(tl_junctions == sorted(INTERSECTIONS),
          "Exactly 4 traffic-light-controlled junctions (J1-J4)", f"found {tl_junctions}")

    boundary = sorted(nid for nid in net_nodes if nid in BOUNDARY_NODES)
    check(len(boundary) == 8, "Exactly 8 boundary nodes", f"found {boundary}")
    boundary_types = sorted({net_nodes[nid].getType() for nid in boundary})
    info(f"Boundary node type in urban.net.xml: {boundary_types} "
         "(netconvert converts fringe nodes without connections to dead_end)")

    bad_coords = [nid for nid, (x, y) in ALL_NODES.items()
                  if nid in net_nodes and math.dist(net_nodes[nid].getCoord(), (x, y)) > TOLERANCE]
    check(not bad_coords, "Generated node coordinates match specification",
          f"mismatch: {bad_coords}")

    section("Edges and lanes")
    regular_edges = {e.getID(): e for e in net.getEdges(withInternal=True)
                     if not e.getID().startswith(":")}
    check(len(regular_edges) == 24, "Exactly 24 regular directed edges",
          f"found {len(regular_edges)}")
    unexpected = sorted(set(regular_edges) - set(EXPECTED_EDGES))
    missing = sorted(set(EXPECTED_EDGES) - set(regular_edges))
    check(not unexpected and not missing, "No unexpected or missing regular edges",
          f"unexpected={unexpected}, missing={missing}")

    regular_lanes = [lane for e in regular_edges.values() for lane in e.getLanes()]
    check(len(regular_lanes) == 24, "Exactly 24 regular vehicle lanes",
          f"found {len(regular_lanes)}")

    multi_lane = sorted(eid for eid, e in regular_edges.items() if e.getLaneNumber() != 1)
    check(not multi_lane, "All regular edges have exactly one lane", f"wrong: {multi_lane}")

    wrong_speed = sorted(lane.getID() for lane in regular_lanes
                         if abs(lane.getSpeed() - SPEED_LIMIT) > TOLERANCE)
    check(not wrong_speed, f"All regular lanes have speed {SPEED_LIMIT} m/s",
          f"wrong: {wrong_speed}")

    wrong_ends = sorted(
        eid for eid, (src, dst) in EXPECTED_EDGES.items()
        if eid in regular_edges
        and (regular_edges[eid].getFromNode().getID(), regular_edges[eid].getToNode().getID())
        != (src, dst))
    check(not wrong_ends, "Every directed edge has the expected origin and destination",
          f"wrong: {wrong_ends}")

    wrong_spacing = sorted(
        eid for eid, (src, dst) in EXPECTED_EDGES.items()
        if abs(math.dist(ALL_NODES[src], ALL_NODES[dst]) - SPACING) > TOLERANCE)
    check(not wrong_spacing, f"Adjacent nodes are {SPACING:.0f} m apart",
          f"wrong: {wrong_spacing}")

    section("Signalized intersections")
    for jid in INTERSECTIONS:
        node = net_nodes.get(jid)
        if node is None:
            check(False, f"{jid} exists")
            continue
        incoming = [e.getID() for e in node.getIncoming() if not e.getID().startswith(":")]
        outgoing = [e.getID() for e in node.getOutgoing() if not e.getID().startswith(":")]
        check(len(incoming) == 4 and len(outgoing) == 4,
              f"{jid} has 4 incoming and 4 outgoing regular edges",
              f"in={sorted(incoming)}, out={sorted(outgoing)}")

    section("Turning movements")
    expected = expected_turns()
    actual = {}
    for eid, edge in regular_edges.items():
        for to_edge, conns in edge.getOutgoing().items():
            for conn in conns:
                actual[(eid, to_edge.getID())] = conn

    missing_turns = sorted(k for k in expected if k not in actual)
    check(not missing_turns, f"All {len(expected)} required turning connections exist",
          f"missing: {missing_turns}")

    extra_turns = sorted(k for k in actual if k not in expected)
    check(not extra_turns, "No connections beyond the required turns",
          f"unexpected: {extra_turns}")

    uturns = sorted(k for k, c in actual.items() if c.getDirection().lower() == "t")
    check(not uturns, "No U-turn connections", f"found: {uturns}")

    wrong_dir = sorted(f"{k[0]}->{k[1]} expected {d}, got {actual[k].getDirection()}"
                       for k, d in expected.items()
                       if k in actual and actual[k].getDirection().lower() != d)
    check(not wrong_dir, "Every connection has the expected left/straight/right direction",
          "; ".join(wrong_dir))

    for jid in INTERSECTIONS:
        for in_edge in sorted(e for e, (_, dst) in EXPECTED_EDGES.items() if dst == jid):
            dirs = sorted(actual[k].getDirection() for k in actual if k[0] == in_edge)
            check(dirs == ["l", "r", "s"],
                  f"{jid}: approach {in_edge} has left, straight and right", f"found {dirs}")

    section("Traffic lights")
    tls_ids = sorted(tls.getID() for tls in net.getTrafficLights())
    check(tls_ids == sorted(INTERSECTIONS),
          "Traffic lights J1-J4 identifiable through sumolib", f"found {tls_ids}")

    uncontrolled = sorted(f"{k[0]}->{k[1]}" for k, c in actual.items()
                          if c.getTLSID() != regular_edges[k[0]].getToNode().getID())
    check(not uncontrolled, "Every turning connection is controlled by its junction's traffic light",
          f"wrong: {uncontrolled}")

    section("Connectivity")
    unreachable = {}
    reached_any = set()
    for entry in sorted(ENTRY_EDGES):
        seen = {entry}
        stack = [entry]
        while stack:
            current = stack.pop()
            for (frm, to) in actual:
                if frm == current and to not in seen:
                    seen.add(to)
                    stack.append(to)
        reached_any |= seen
        missing_exits = sorted(EXIT_EDGES - seen)
        if missing_exits:
            unreachable[entry] = missing_exits
    check(not unreachable, "Every entry edge can reach all 8 exit edges",
          f"unreachable: {unreachable}")
    never_used = sorted(set(EXPECTED_EDGES) - reached_any)
    check(not never_used, "Every regular edge is reachable from some entry edge",
          f"unreachable: {never_used}")

    return net_nodes, regular_edges, regular_lanes, tls_ids


def main():
    for path in (NODES_FILE, EDGES_FILE, NET_FILE):
        if not path.is_file():
            print(f"ERROR: missing {path.relative_to(PROJECT_ROOT)}. "
                  "Run scripts/build_network.py first.", file=sys.stderr)
            return 1

    validate_sources()
    net_nodes, regular_edges, regular_lanes, tls_ids = validate_network()

    section("Summary")
    print(f"Signalized intersections: {sum(1 for n in net_nodes if n in INTERSECTIONS)}")
    print(f"Boundary nodes:           {sum(1 for n in net_nodes if n in BOUNDARY_NODES)}")
    print(f"Regular directed edges:   {len(regular_edges)}")
    print(f"Regular lanes:            {len(regular_lanes)}")
    print(f"Traffic-light IDs:        {', '.join(tls_ids)}")
    print(f"Checks passed: {results['pass']}, failed: {results['fail']}")

    if results["fail"]:
        print("\nVALIDATION FAILED")
        return 1
    print("\nVALIDATION PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
