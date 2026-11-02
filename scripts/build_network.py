"""Build the 2x2 urban road network for the SUMO environment (UT-01, Step 2.3).

Generates the plain XML source files (nodes, edges, connections) in
`network/` and compiles them into `network/urban.net.xml` with netconvert.

Usage (from the project root):
    python scripts/build_network.py
"""

import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
NETWORK_DIR = PROJECT_ROOT / "network"

NODES_FILE = NETWORK_DIR / "nodes.nod.xml"
EDGES_FILE = NETWORK_DIR / "edges.edg.xml"
CONNECTIONS_FILE = NETWORK_DIR / "connections.con.xml"
NET_FILE = NETWORK_DIR / "urban.net.xml"

XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"

SPEED_LIMIT = 13.89  # m/s (50 km/h)
NUM_LANES = 1

# Node coordinates in meters (x, y).
INTERSECTIONS = {
    "J1": (0, 300),
    "J2": (300, 300),
    "J3": (0, 0),
    "J4": (300, 0),
}
BOUNDARY_NODES = {
    "N1": (0, 600),
    "N2": (300, 600),
    "S1": (0, -300),
    "S2": (300, -300),
    "W1": (-300, 300),
    "W2": (-300, 0),
    "E1": (600, 300),
    "E2": (600, 0),
}

# Undirected road segments; each becomes two directed edges.
SEGMENTS = [
    # Internal segments
    ("J1", "J2"),
    ("J1", "J3"),
    ("J2", "J4"),
    ("J3", "J4"),
    # External segments
    ("N1", "J1"),
    ("N2", "J2"),
    ("S1", "J3"),
    ("S2", "J4"),
    ("W1", "J1"),
    ("W2", "J3"),
    ("E1", "J2"),
    ("E2", "J4"),
]


def edge_id(origin, destination):
    return f"{origin}_to_{destination}"


def directed_edges():
    """Return the 24 directed edges as (edge_id, from_node, to_node), in a fixed order."""
    edges = []
    for a, b in SEGMENTS:
        edges.append((edge_id(a, b), a, b))
        edges.append((edge_id(b, a), b, a))
    return edges


def turn_connections():
    """Return every non-U-turn movement at the signalized intersections.

    For each intersection, every incoming edge is connected to every outgoing
    edge except the one leading back to the incoming edge's origin.
    """
    edges = directed_edges()
    connections = []
    for junction in INTERSECTIONS:
        incoming = [(eid, src) for eid, src, dst in edges if dst == junction]
        outgoing = [(eid, dst) for eid, src, dst in edges if src == junction]
        for in_edge, origin in incoming:
            for out_edge, destination in outgoing:
                if destination == origin:
                    continue  # U-turn
                connections.append((in_edge, out_edge))
    return connections


def make_root(tag, schema):
    ET.register_namespace("xsi", XSI_NS)
    root = ET.Element(tag)
    root.set(f"{{{XSI_NS}}}noNamespaceSchemaLocation", f"http://sumo.dlr.de/xsd/{schema}")
    return root


def write_xml(root, path):
    ET.indent(root, space="    ")
    ET.ElementTree(root).write(path, encoding="UTF-8", xml_declaration=True)


def write_nodes():
    root = make_root("nodes", "nodes_file.xsd")
    for node_id, (x, y) in INTERSECTIONS.items():
        ET.SubElement(root, "node", id=node_id, x=f"{x:.2f}", y=f"{y:.2f}", type="traffic_light")
    for node_id, (x, y) in BOUNDARY_NODES.items():
        ET.SubElement(root, "node", id=node_id, x=f"{x:.2f}", y=f"{y:.2f}", type="priority")
    write_xml(root, NODES_FILE)


def write_edges():
    root = make_root("edges", "edges_file.xsd")
    for eid, src, dst in directed_edges():
        ET.SubElement(
            root,
            "edge",
            id=eid,
            attrib={"from": src, "to": dst},
            numLanes=str(NUM_LANES),
            speed=f"{SPEED_LIMIT:.2f}",
        )
    write_xml(root, EDGES_FILE)


def write_connections():
    root = make_root("connections", "connections_file.xsd")
    for in_edge, out_edge in turn_connections():
        ET.SubElement(
            root,
            "connection",
            attrib={"from": in_edge, "to": out_edge, "fromLane": "0", "toLane": "0"},
        )
    write_xml(root, CONNECTIONS_FILE)


def find_netconvert():
    found = shutil.which("netconvert")
    if found:
        return found
    sumo_home = os.environ.get("SUMO_HOME")
    if sumo_home:
        for name in ("netconvert.exe", "netconvert"):
            candidate = Path(sumo_home) / "bin" / name
            if candidate.is_file():
                return str(candidate)
    return None


def run_netconvert(netconvert):
    command = [
        netconvert,
        "--node-files", str(NODES_FILE),
        "--edge-files", str(EDGES_FILE),
        "--connection-files", str(CONNECTIONS_FILE),
        "--output-file", str(NET_FILE),
        "--no-turnarounds", "true",
        "--offset.disable-normalization", "true",
    ]
    print("Running:", " ".join(command))
    result = subprocess.run(command, capture_output=True, text=True)
    if result.stdout.strip():
        print(result.stdout.rstrip())
    if result.stderr.strip():
        print(result.stderr.rstrip(), file=sys.stderr)
    return result.returncode


def main():
    NETWORK_DIR.mkdir(exist_ok=True)

    write_nodes()
    write_edges()
    write_connections()
    print(f"Wrote {NODES_FILE.relative_to(PROJECT_ROOT)}")
    print(f"Wrote {EDGES_FILE.relative_to(PROJECT_ROOT)}")
    print(f"Wrote {CONNECTIONS_FILE.relative_to(PROJECT_ROOT)}")

    netconvert = find_netconvert()
    if netconvert is None:
        print("ERROR: netconvert not found on PATH or under SUMO_HOME/bin.", file=sys.stderr)
        return 1

    try:
        returncode = run_netconvert(netconvert)
    except OSError as exc:
        print(f"ERROR: failed to start netconvert: {exc}", file=sys.stderr)
        return 1

    if returncode != 0:
        print(f"ERROR: netconvert exited with code {returncode}.", file=sys.stderr)
        return 1
    if not NET_FILE.is_file():
        print(f"ERROR: netconvert reported success but {NET_FILE} is missing.", file=sys.stderr)
        return 1

    print(f"Network written to {NET_FILE.relative_to(PROJECT_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
