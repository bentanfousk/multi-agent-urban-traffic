"""UT-05 demand files: ambulance injection and pedestrian demand.

Vehicle demand always comes from the accepted UT-01 generator (unchanged): UT-04 route files
are read from results/ut04/routes/ (read-only); seeds that UT-04 never generated are created
with the same generator into results/ut05/routes/base/.
"""

import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from multi_agent.coordinator import ut01_routes
from multi_agent.topology import PROJECT_ROOT

UT04_ROUTES = PROJECT_ROOT / "results" / "ut04" / "routes"
UT05_ROUTES = PROJECT_ROOT / "results" / "ut05" / "routes"

AMBULANCE_TYPE = {"id": "ambulance", "vClass": "emergency", "color": "1,0,0", "guiShape": "emergency",
                  "speedFactor": "1", "speedDev": "0"}
# Each route crosses two signalised junctions (UT-05 requirement: >= 2 intersections).
AMBULANCE_ROUTES = [
    ("W1-E1", "W1_to_J1 J1_to_J2 J2_to_E1"),
    ("N1-S1", "N1_to_J1 J1_to_J3 J3_to_S1"),
    ("E2-W2", "E2_to_J4 J4_to_J3 J3_to_W2"),
    ("S2-N2", "S2_to_J4 J4_to_J2 J2_to_N2"),
]
AMBULANCE_TIMES = tuple(range(600, 2701, 300))     # 8 ambulances, fixed times, same in every run


def base_route(scenario, seed):
    """Vehicle-only route file of the UT-04 protocol (generated once if UT-04 never made it)."""
    for path in (PROJECT_ROOT / "data" / "routes" / f"{scenario}_seed{seed}.rou.xml",
                 UT04_ROUTES / f"{scenario}_seed{seed}.rou.xml"):
        if path.is_file():
            return path
    path = UT05_ROUTES / "base" / f"{scenario}_seed{seed}.rou.xml"
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        ut01_routes.generate(scenario, seed, path)
    return path


def ambulance_schedule(times=AMBULANCE_TIMES):
    return [(float(t), f"ambulance_{k:02d}", *AMBULANCE_ROUTES[k % len(AMBULANCE_ROUTES)])
            for k, t in enumerate(times)]


def emergency_route(scenario, seed, out_dir=UT05_ROUTES / "emergency"):
    """Base route file + 8 ambulances inserted in departure order (written once, then reused)."""
    path = Path(out_dir) / f"{scenario}_seed{seed}_amb.rou.xml"
    if path.is_file():
        return path
    tree = ET.parse(base_route(scenario, seed))
    root = tree.getroot()
    vehicles = [v for v in root if v.tag == "vehicle"]
    others = [e for e in root if e.tag != "vehicle"]
    for e in list(root):
        root.remove(e)
    for e in others:
        root.append(e)
    root.append(ET.Element("vType", attrib=AMBULANCE_TYPE))
    amb = []
    for depart, vid, od, edges in ambulance_schedule():
        v = ET.Element("vehicle", id=vid, type="ambulance", depart=f"{depart:.2f}", departLane="best",
                       departSpeed="max")
        ET.SubElement(v, "route", edges=edges)
        ET.SubElement(v, "param", key="od", value=od)
        amb.append(v)
    merged = sorted(vehicles + amb, key=lambda v: (float(v.get("depart")), v.get("id")))
    for v in merged:
        root.append(v)
    root.insert(0, ET.Comment(f" UT-05: {scenario} seed {seed} + {len(amb)} ambulances at "
                              f"{list(AMBULANCE_TIMES)} s (src/ut05/routes.py) "))
    ET.indent(root, space="    ")
    path.parent.mkdir(parents=True, exist_ok=True)
    tree.write(path, encoding="UTF-8", xml_declaration=True)
    return path


# ---------------------------------------------------------------------------- pedestrians
PED_LEVELS = {"low": 400, "high": 1200}     # persons per hour over [0, 3600) s


def pedestrian_route(level, seed, net_file, out_dir=UT05_ROUTES / "peds"):
    """Person trips from SUMO's randomTrips.py --pedestrians (deterministic for a seed)."""
    path = Path(out_dir) / f"peds_{level}_seed{seed}.rou.xml"
    if path.is_file():
        return path
    import sumolib
    tools = Path(sumolib.__file__).resolve().parent.parent
    period = 3600.0 / PED_LEVELS[level]
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, str(tools / "randomTrips.py"), "-n", str(Path(net_file).resolve()), "-o", str(path.resolve()),
           "--pedestrians", "--seed", str(seed), "-b", "0", "-e", "3600", "-p", f"{period:.4f}",
           "--prefix", "ped", "--min-distance", "300", "--fringe-factor", "10",
           "--validate"]
    # --validate also writes routes.rou.xml into the working directory: keep it out of the project root
    subprocess.run(cmd, check=True, capture_output=True, text=True, cwd=path.parent)
    (path.parent / "routes.rou.xml").unlink(missing_ok=True)
    return path


# ---------------------------------------------------------------------------- RL v2 training ambulances
def training_ambulance_schedule(scenario, seed, n=5, lo=200.0, hi=1600.0):
    """n ambulances at random times in [lo, hi] s on random scenario-A routes; deterministic per (scenario, seed)."""
    import random
    rng = random.Random(f"ut05-rlv2-amb-{scenario}-{seed}")
    times = sorted(round(rng.uniform(lo, hi), 1) for _ in range(n))
    return [(t, f"ambulance_{k:02d}", *AMBULANCE_ROUTES[rng.randrange(len(AMBULANCE_ROUTES))])
            for k, t in enumerate(times)]


def training_emergency_route(scenario, seed, out_dir=UT05_ROUTES / "rl_v2"):
    """UT-01 vehicles + 5 ambulances at random times (RL v2 training only; same vType and routes as scenario A)."""
    path = Path(out_dir) / f"{scenario}_seed{seed}_amb5.rou.xml"
    if path.is_file():
        return path
    tree = ET.parse(base_route(scenario, seed))
    root = tree.getroot()
    vehicles = [v for v in root if v.tag == "vehicle"]
    others = [e for e in root if e.tag != "vehicle"]
    for e in list(root):
        root.remove(e)
    for e in others:
        root.append(e)
    root.append(ET.Element("vType", attrib=AMBULANCE_TYPE))
    sched = training_ambulance_schedule(scenario, seed)
    amb = []
    for depart, vid, od, edges in sched:
        v = ET.Element("vehicle", id=vid, type="ambulance", depart=f"{depart:.2f}", departLane="best",
                       departSpeed="max")
        ET.SubElement(v, "route", edges=edges)
        ET.SubElement(v, "param", key="od", value=od)
        amb.append(v)
    for v in sorted(vehicles + amb, key=lambda v: (float(v.get("depart")), v.get("id"))):
        root.append(v)
    root.insert(0, ET.Comment(f" UT-05 RL v2 training: {scenario} seed {seed} + 5 ambulances at "
                              f"{[s[0] for s in sched]} s (src/ut05/routes.py) "))
    ET.indent(root, space="    ")
    path.parent.mkdir(parents=True, exist_ok=True)
    tree.write(path, encoding="UTF-8", xml_declaration=True)
    return path
