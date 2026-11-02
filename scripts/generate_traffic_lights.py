"""Generate the baseline fixed-time traffic-light programs (UT-01, Step 2.4).

Reads `network/urban.net.xml` with sumolib, discovers the controlled links of
J1-J4, derives the phase state strings from the actual link indices and
junction right-of-way data, and writes `config/traffic_lights.add.xml`.

The network itself is not modified.

Usage (from the project root):
    python scripts/generate_traffic_lights.py
"""

import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
NET_FILE = PROJECT_ROOT / "network" / "urban.net.xml"
CONFIG_DIR = PROJECT_ROOT / "config"
TLS_FILE = CONFIG_DIR / "traffic_lights.add.xml"

if "SUMO_HOME" in os.environ:
    sys.path.append(str(Path(os.environ["SUMO_HOME"]) / "tools"))
try:
    import sumolib
except ImportError:
    print("ERROR: sumolib not found. Install it or set SUMO_HOME.", file=sys.stderr)
    sys.exit(1)

XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"

TLS_IDS = ["J1", "J2", "J3", "J4"]
PROGRAM_ID = "baseline_fixed"

GREEN_TIME = 30
YELLOW_TIME = 3
ALL_RED_TIME = 2

# (phase name, approach group served, signal kind, duration)
PHASE_PLAN = [
    ("NS_green", "NS", "green", GREEN_TIME),
    ("NS_yellow", "NS", "yellow", YELLOW_TIME),
    ("all_red_1", None, "red", ALL_RED_TIME),
    ("EW_green", "EW", "green", GREEN_TIME),
    ("EW_yellow", "EW", "yellow", YELLOW_TIME),
    ("all_red_2", None, "red", ALL_RED_TIME),
]


def approach_group(conn):
    """Return 'NS' or 'EW' from the geometry of the connection's incoming edge."""
    fx, fy = conn.getFrom().getFromNode().getCoord()
    tx, ty = conn.getFrom().getToNode().getCoord()
    return "NS" if abs(ty - fy) > abs(tx - fx) else "EW"


def controlled_links(net, tls_id):
    """Return the controlled links of a junction, sorted by traffic-light link index."""
    node = net.getNode(tls_id)
    links = []
    for edge in node.getIncoming():
        for conns in edge.getOutgoing().values():
            for conn in conns:
                if conn.getTLSID() != tls_id:
                    continue
                links.append({
                    "conn": conn,
                    "tl_index": conn.getTLLinkIndex(),
                    "from": conn.getFrom().getID(),
                    "to": conn.getTo().getID(),
                    "dir": conn.getDirection(),
                    "group": approach_group(conn),
                })
    links.sort(key=lambda link: link["tl_index"])
    indices = [link["tl_index"] for link in links]
    if indices != list(range(len(links))):
        raise ValueError(f"{tls_id}: link indices are not contiguous from 0: {indices}")
    return links


def green_state(node, links, group):
    """Green for the given approach group, red elsewhere.

    A served link gets priority green 'G' unless the junction right-of-way
    rules require it to yield to another link that is green at the same time,
    in which case it gets permissive green 'g'.
    """
    served = [link for link in links if link["group"] == group]
    state = []
    for link in links:
        if link["group"] != group:
            state.append("r")
            continue
        must_yield = any(
            other is not link and node.forbids(other["conn"], link["conn"])
            for other in served
        )
        state.append("g" if must_yield else "G")
    return "".join(state)


def yellow_state(links, group):
    return "".join("y" if link["group"] == group else "r" for link in links)


def build_program(net, tls_id):
    node = net.getNode(tls_id)
    links = controlled_links(net, tls_id)
    phases = []
    for name, group, kind, duration in PHASE_PLAN:
        if kind == "green":
            state = green_state(node, links, group)
        elif kind == "yellow":
            state = yellow_state(links, group)
        else:
            state = "r" * len(links)
        phases.append((name, duration, state))
    return links, phases


def write_additional(programs):
    ET.register_namespace("xsi", XSI_NS)
    root = ET.Element("additional")
    root.set(f"{{{XSI_NS}}}noNamespaceSchemaLocation", "http://sumo.dlr.de/xsd/additional_file.xsd")
    for tls_id, (_, phases) in programs.items():
        logic = ET.SubElement(root, "tlLogic", id=tls_id, type="static",
                              programID=PROGRAM_ID, offset="0")
        for name, duration, state in phases:
            ET.SubElement(logic, "phase", duration=str(duration), state=state, name=name)
    ET.indent(root, space="    ")
    ET.ElementTree(root).write(TLS_FILE, encoding="UTF-8", xml_declaration=True)


def report(tls_id, links, phases):
    print(f"\n=== {tls_id} ({len(links)} controlled links) ===")
    print(f"{'idx':>3}  {'from':<10} {'to':<10} {'dir':<3} group")
    for link in links:
        print(f"{link['tl_index']:>3}  {link['from']:<10} {link['to']:<10} "
              f"{link['dir']:<3} {link['group']}")
    print(f"{'phase':<10} {'dur':>4}  state")
    for name, duration, state in phases:
        print(f"{name:<10} {duration:>4}  {state}")


def main():
    if not NET_FILE.is_file():
        print(f"ERROR: {NET_FILE.relative_to(PROJECT_ROOT)} not found. "
              "Run scripts/build_network.py first.", file=sys.stderr)
        return 1

    net = sumolib.net.readNet(str(NET_FILE), withFoes=True)
    found = sorted(tls.getID() for tls in net.getTrafficLights())
    if found != TLS_IDS:
        print(f"ERROR: expected traffic lights {TLS_IDS}, found {found}", file=sys.stderr)
        return 1

    programs = {}
    try:
        for tls_id in TLS_IDS:
            programs[tls_id] = build_program(net, tls_id)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    for tls_id, (links, phases) in programs.items():
        report(tls_id, links, phases)

    CONFIG_DIR.mkdir(exist_ok=True)
    write_additional(programs)
    cycle = sum(duration for _, _, _, duration in PHASE_PLAN)
    print(f"\nWrote {TLS_FILE.relative_to(PROJECT_ROOT)} "
          f"({len(programs)} programs, programID={PROGRAM_ID}, cycle={cycle} s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
