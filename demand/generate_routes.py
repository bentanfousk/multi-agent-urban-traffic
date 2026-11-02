"""Deterministic route generation for the traffic-demand scenarios (UT-01, Step 3).

Reads a scenario JSON file from `demand/scenarios/`, discovers the network
with sumolib and writes a SUMO route file with Poisson arrivals.

Route-selection policy
----------------------
* Origin: boundary entry node drawn with the scenario's `entry_weights`.
* Destination: uniform over all other boundary exit nodes (the exit on the
  origin's own boundary node is excluded; reaching it would need a loop).
* Path: among all simple paths (no junction visited twice, no U-turns) from
  the entry edge to the exit edge, keep those with the minimum number of
  edges; when several tie, one is drawn uniformly at random.

All random draws come from one `random.Random(seed)` stream, so the same
seed, network and configuration give a byte-identical route file.

Usage (from the project root):
    python demand/generate_routes.py --scenario low [--seed 42]
    python demand/generate_routes.py --all
"""

import argparse
import json
import os
import random
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCENARIO_DIR = PROJECT_ROOT / "demand" / "scenarios"
ROUTES_DIR = PROJECT_ROOT / "routes"
NET_FILE = PROJECT_ROOT / "network" / "urban.net.xml"

SCENARIOS = ["low", "medium", "high", "asymmetric"]

if "SUMO_HOME" in os.environ:
    sys.path.append(str(Path(os.environ["SUMO_HOME"]) / "tools"))
import sumolib  # noqa: E402


def load_scenario(name):
    with open(SCENARIO_DIR / f"{name}.json", encoding="utf-8") as fh:
        return json.load(fh)


def route_file_path(config, seed):
    """Canonical route file: `<name>.rou.xml` for the configured seed, else `<name>_seed<N>.rou.xml`."""
    if seed == config["seed"]:
        return ROUTES_DIR / f"{config['name']}.rou.xml"
    return ROUTES_DIR / f"{config['name']}_seed{seed}.rou.xml"


# ---------------------------------------------------------------------------
# Network discovery
# ---------------------------------------------------------------------------
def load_topology(net_file=NET_FILE):
    """Return entry/exit edges per boundary node and the edge successor map."""
    net = sumolib.net.readNet(str(net_file))
    tls_nodes = {tls.getID() for tls in net.getTrafficLights()}
    entries, exits, successors = {}, {}, {}
    for edge in sorted(net.getEdges(), key=lambda e: e.getID()):
        src, dst = edge.getFromNode().getID(), edge.getToNode().getID()
        if src not in tls_nodes:
            entries[src] = edge.getID()
        if dst not in tls_nodes:
            exits[dst] = edge.getID()
        successors[edge.getID()] = sorted(e.getID() for e in edge.getOutgoing())
    nodes = {e.getID(): (e.getFromNode().getID(), e.getToNode().getID()) for e in net.getEdges()}
    return {"entries": entries, "exits": exits, "successors": successors,
            "edge_nodes": nodes, "tls_nodes": sorted(tls_nodes)}


def simple_paths(topo, entry_edge, exit_edge):
    """All edge paths from entry to exit that never revisit a node."""
    nodes = topo["edge_nodes"]
    paths = []

    def extend(path, visited):
        last = path[-1]
        if last == exit_edge:
            paths.append(tuple(path))
            return
        for nxt in topo["successors"][last]:
            node = nodes[nxt][1]
            if node not in visited:
                extend(path + [nxt], visited | {node})

    extend([entry_edge], set(nodes[entry_edge]))
    return paths


def od_route_table(topo):
    """{(origin node, destination node): [minimum-hop simple paths]} for all valid OD pairs."""
    table = {}
    for origin, entry_edge in sorted(topo["entries"].items()):
        for dest, exit_edge in sorted(topo["exits"].items()):
            if dest == origin:
                continue
            paths = simple_paths(topo, entry_edge, exit_edge)
            if not paths:
                continue
            shortest = min(len(p) for p in paths)
            table[(origin, dest)] = sorted(p for p in paths if len(p) == shortest)
    return table


# ---------------------------------------------------------------------------
# Demand generation
# ---------------------------------------------------------------------------
def generate_vehicles(config, seed, topo):
    """Return [(depart, vehicle id, origin, destination, edges)] sorted by departure."""
    rng = random.Random(seed)
    table = od_route_table(topo)
    origins = sorted(config["entry_weights"])
    weights = [config["entry_weights"][o] for o in origins]
    rate_per_s = config["total_rate_veh_per_hour"] / 3600.0
    begin = config["demand_begin_s"]
    end = begin + config["demand_period_s"]

    vehicles = []
    t = begin
    while True:
        t += rng.expovariate(rate_per_s)
        if t >= end:
            break
        origin = rng.choices(origins, weights=weights)[0]
        dest = rng.choice(sorted(d for (o, d) in table if o == origin))
        edges = rng.choice(table[(origin, dest)])
        depart = round(t, 2)
        vehicles.append((depart, f"{config['name']}_{len(vehicles):05d}", origin, dest, edges))
    vehicles.sort(key=lambda v: (v[0], v[1]))
    return vehicles


def write_route_file(config, seed, vehicles, path):
    root = ET.Element("routes")
    root.append(ET.Comment(
        f" Scenario '{config['name']}', seed {seed}, {config['total_rate_veh_per_hour']} veh/h, "
        f"Poisson arrivals over [{config['demand_begin_s']}, "
        f"{config['demand_begin_s'] + config['demand_period_s']}) s, policy "
        f"{config['route_policy']}. Generated by demand/generate_routes.py. "))
    ET.SubElement(root, "vType", attrib=config["vehicle_type"])
    for depart, vid, origin, dest, edges in vehicles:
        veh = ET.SubElement(root, "vehicle", id=vid, type=config["vehicle_type"]["id"],
                            depart=f"{depart:.2f}", attrib=config["vehicle_depart"])
        ET.SubElement(veh, "route", edges=" ".join(edges))
        ET.SubElement(veh, "param", key="od", value=f"{origin}-{dest}")
    ET.indent(root, space="    ")
    path.parent.mkdir(exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(b'<?xml version="1.0" encoding="UTF-8"?>\n')
        fh.write(ET.tostring(root, encoding="utf-8"))
        fh.write(b"\n")


def generate(name, seed=None, output=None):
    config = load_scenario(name)
    seed = config["seed"] if seed is None else seed
    path = Path(output) if output else route_file_path(config, seed)
    vehicles = generate_vehicles(config, seed, load_topology())
    write_route_file(config, seed, vehicles, path)
    return path, vehicles


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--scenario", choices=SCENARIOS)
    group.add_argument("--all", action="store_true")
    parser.add_argument("--seed", type=int, help="override the scenario's configured seed")
    parser.add_argument("--output", help="output path (single scenario only)")
    args = parser.parse_args()

    names = SCENARIOS if args.all else [args.scenario]
    for name in names:
        try:
            path, vehicles = generate(name, args.seed, args.output if not args.all else None)
        except (OSError, KeyError, ValueError) as exc:
            print(f"ERROR: {name}: {exc}", file=sys.stderr)
            return 1
        print(f"{name}: {len(vehicles)} vehicles -> {path.relative_to(PROJECT_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
