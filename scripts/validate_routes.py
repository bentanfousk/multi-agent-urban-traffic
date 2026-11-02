"""Validate the generated scenario route files (UT-01, Step 3).

Checks every `routes/<scenario>.rou.xml` and `routes/<scenario>_seed<N>.rou.xml`
against the actual network, the route-selection policy and the scenario
configuration, and verifies that regeneration is byte-identical.

Usage (from the project root):
    python scripts/validate_routes.py
"""

import math
import os
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ROUTES_DIR = PROJECT_ROOT / "routes"
NET_FILE = PROJECT_ROOT / "network" / "urban.net.xml"

sys.path.insert(0, str(PROJECT_ROOT / "demand"))
import generate_routes as gr  # noqa: E402

if "SUMO_HOME" in os.environ:
    sys.path.append(str(Path(os.environ["SUMO_HOME"]) / "tools"))
import sumolib  # noqa: E402

Z_LIMIT = 4.0  # tolerance (standard deviations) for random demand counts

results = Counter()


def check(condition, message, detail=""):
    status = "PASS" if condition else "FAIL"
    results[status] += 1
    print(f"[{status}] {message}" + (f" -> {detail}" if detail and not condition else
                                     (f" ({detail})" if detail else "")))


def info(message):
    print(f"[INFO] {message}")


def route_files():
    """[(scenario, seed, path)] for canonical and seed-variant route files."""
    files = []
    for name in gr.SCENARIOS:
        config = gr.load_scenario(name)
        files.append((name, config["seed"], ROUTES_DIR / f"{name}.rou.xml"))
        for path in sorted(ROUTES_DIR.glob(f"{name}_seed*.rou.xml")):
            files.append((name, int(re.search(r"_seed(\d+)\.rou\.xml$", path.name).group(1)), path))
    return files


def movement_table(net):
    dirs = {}
    for edge in net.getEdges():
        for conns in edge.getOutgoing().values():
            for c in conns:
                dirs[(edge.getID(), c.getTo().getID())] = c.getDirection()
    return dirs


def validate_file(name, seed, path, net, topo, od_table, dirs):
    print(f"\n=== {path.relative_to(PROJECT_ROOT)} (scenario {name}, seed {seed}) ===")
    config = gr.load_scenario(name)
    if not path.is_file():
        check(False, "Route file exists")
        return None
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as exc:
        check(False, "Route file is well-formed XML", str(exc))
        return None
    check(root.tag == "routes", "Well-formed XML with <routes> root")

    vtypes = root.findall("vType")
    check(len(vtypes) == 1 and vtypes[0].attrib == config["vehicle_type"],
          "Single vType matching the scenario configuration", str([v.attrib for v in vtypes]))

    vehicles = root.findall("vehicle")
    ids = [v.get("id") for v in vehicles]
    check(len(ids) == len(set(ids)), "Vehicle IDs are unique", f"{len(ids)} vehicles")
    check(all(i.startswith(f"{name}_") for i in ids), f"Vehicle IDs use the '{name}_' prefix")

    begin = config["demand_begin_s"]
    end = begin + config["demand_period_s"]
    departs = [float(v.get("depart")) for v in vehicles]
    check(all(begin <= d < end for d in departs), f"Departures within demand period [{begin}, {end}) s",
          f"min={min(departs, default=None)}, max={max(departs, default=None)}")
    check(departs == sorted(departs), "Departures sorted non-decreasing")
    check(all(v.get("type") == config["vehicle_type"]["id"] for v in vehicles),
          "Every vehicle uses the scenario vType")

    edge_nodes = topo["edge_nodes"]
    entry_to_node = {e: n for n, e in topo["entries"].items()}
    exit_to_node = {e: n for n, e in topo["exits"].items()}
    problems = Counter()
    examples = {}
    entries, movements, od_used = Counter(), Counter(), Counter()

    def flag(kind, vid):
        problems[kind] += 1
        examples.setdefault(kind, vid)

    for veh in vehicles:
        vid = veh.get("id")
        routes = veh.findall("route")
        if len(routes) != 1:
            flag("not exactly one route", vid)
            continue
        edges = routes[0].get("edges").split()
        if any(e not in edge_nodes for e in edges):
            flag("unknown edge", vid)
            continue
        pairs = list(zip(edges, edges[1:]))
        if any(p not in dirs for p in pairs):
            flag("disconnected successive edges", vid)
        if any(edge_nodes[a][0] == edge_nodes[b][1] for a, b in pairs):
            flag("U-turn", vid)
        nodes = [edge_nodes[edges[0]][0]] + [edge_nodes[e][1] for e in edges]
        if len(nodes) != len(set(nodes)):
            flag("repeated node (loop)", vid)
        origin, dest = entry_to_node.get(edges[0]), exit_to_node.get(edges[-1])
        if origin is None:
            flag("does not start at a boundary entry edge", vid)
        if dest is None:
            flag("does not end at a boundary exit edge", vid)
        if not any(n in topo["tls_nodes"] for n in nodes):
            flag("no controlled intersection", vid)
        params = {p.get("key"): p.get("value") for p in veh.findall("param")}
        if params.get("od") != f"{origin}-{dest}":
            flag("od param inconsistent with route", vid)
        if (origin, dest) not in od_table or tuple(edges) not in od_table[(origin, dest)]:
            flag("not a minimum-hop simple path of its OD pair (policy)", vid)
        entries[origin] += 1
        od_used[(origin, dest)] += 1
        for p in pairs:
            if p in dirs:
                movements[p] += 1

    for kind in ["not exactly one route", "unknown edge", "disconnected successive edges", "U-turn",
                 "repeated node (loop)", "does not start at a boundary entry edge",
                 "does not end at a boundary exit edge", "no controlled intersection",
                 "od param inconsistent with route",
                 "not a minimum-hop simple path of its OD pair (policy)"]:
        check(problems[kind] == 0, f"No vehicle with: {kind}",
              f"{problems[kind]} vehicles, e.g. {examples.get(kind)}" if problems[kind] else "")

    # Demand statistics against the configuration (Poisson / multinomial tolerances).
    n = len(vehicles)
    expected = config["total_rate_veh_per_hour"] * config["demand_period_s"] / 3600.0
    z = (n - expected) / math.sqrt(expected)
    check(abs(z) <= Z_LIMIT, f"Vehicle count consistent with Poisson mean {expected:.0f}",
          f"{n} vehicles, z={z:+.2f}")
    weights = config["entry_weights"]
    total_w = sum(weights.values())
    bad_entries = []
    for node, w in sorted(weights.items()):
        p = w / total_w
        zi = (entries[node] - n * p) / math.sqrt(n * p * (1 - p)) if 0 < p < 1 else 0
        if abs(zi) > Z_LIMIT:
            bad_entries.append(f"{node}: {entries[node]} (z={zi:+.2f})")
    check(not bad_entries, "Entry counts consistent with configured entry weights",
          "; ".join(bad_entries) or ", ".join(f"{k}={entries[k]}" for k in sorted(entries)))
    ew = sum(c for node, c in entries.items() if node[0] in "EW")
    ew_expected = sum(w for node, w in weights.items() if node[0] in "EW") / total_w
    info(f"East-West entry share {ew / n:.3f} (configured {ew_expected:.3f})")

    by_dir = Counter()
    for p, c in movements.items():
        by_dir[dirs[p]] += c
    check(all(by_dir[d] > 0 for d in "lsr"), "Left, straight and right movements present",
          ", ".join(f"{d}={by_dir[d]}" for d in "lsr"))
    info(f"Controlled movements used: {len(movements)}/{len(dirs)}; OD pairs used: "
         f"{len(od_used)}/{len(od_table)}")

    # Byte-identical regeneration.
    with tempfile.TemporaryDirectory() as tmp:
        regen = Path(tmp) / path.name
        gr.write_route_file(config, seed, gr.generate_vehicles(config, seed, topo), regen)
        check(regen.read_bytes() == path.read_bytes(),
              "Regenerating with the same seed/network/config is byte-identical")
    return {"vehicles": n, "departs": departs, "bytes": path.read_bytes()}


def main():
    net = sumolib.net.readNet(str(NET_FILE))
    topo = gr.load_topology()
    od_table = gr.od_route_table(topo)
    dirs = movement_table(net)

    print("=== Route-selection policy ===")
    reachable = {m for paths in od_table.values() for p in paths for m in zip(p, p[1:])}
    ties = sum(len(p) > 1 for p in od_table.values())
    info(f"{len(od_table)} OD pairs (8 entries x 7 other exits), {ties} with equal-length "
         f"alternatives, max {max(len(p[0]) for p in od_table.values())} edges")
    check(len(od_table) == 56, "Every entry reaches every other boundary exit by a simple path")
    check(reachable == set(dirs), f"Policy can use all {len(dirs)} controlled movements",
          f"{len(reachable)} reachable")

    files = route_files()
    by_scenario = {}
    for name, seed, path in files:
        result = validate_file(name, seed, path, net, topo, od_table, dirs)
        if result:
            by_scenario.setdefault(name, {})[seed] = result

    print("\n=== Seed variation ===")
    variants = [(name, seed) for name, seed, _ in files if seed != gr.load_scenario(name)["seed"]]
    if not variants:
        print("[UNVERIFIED] No seed-variant route file present (e.g. routes/medium_seed123.rou.xml)")
        results["UNVERIFIED"] += 1
    for name, seed in variants:
        base = by_scenario[name][gr.load_scenario(name)["seed"]]
        other = by_scenario[name][seed]
        check(base["bytes"] != other["bytes"] and base["departs"] != other["departs"],
              f"{name}: seed {seed} produces different demand than the configured seed",
              f"{other['vehicles']} vs {base['vehicles']} vehicles")

    print(f"\n=== Summary ===\nPASS: {results['PASS']}, FAIL: {results['FAIL']}, "
          f"UNVERIFIED: {results['UNVERIFIED']}")
    return 1 if results["FAIL"] else 0


if __name__ == "__main__":
    sys.exit(main())
