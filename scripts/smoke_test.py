"""Vehicle-based SUMO smoke test of the network and baseline signals (UT-01, Step 2.5).

Generates a small deterministic route file (`routes/smoke_test.rou.xml`),
runs SUMO twice with identical settings, observes vehicle/signal behaviour
through read-only TraCI queries (no control commands are sent), checks the
results against SUMO's own outputs and writes the evidence to
`results/smoke_test/`.

Usage (from the project root):
    python scripts/smoke_test.py
"""

import hashlib
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
NET_FILE = PROJECT_ROOT / "network" / "urban.net.xml"
TLS_FILE = PROJECT_ROOT / "config" / "traffic_lights.add.xml"
ROUTE_FILE = PROJECT_ROOT / "routes" / "smoke_test.rou.xml"
RESULTS_DIR = PROJECT_ROOT / "results" / "smoke_test"

if "SUMO_HOME" in os.environ:
    sys.path.append(str(Path(os.environ["SUMO_HOME"]) / "tools"))
try:
    import sumolib
    import traci
    import traci.constants as tc
except ImportError:
    print("ERROR: sumolib/traci not found. Install them or set SUMO_HOME.", file=sys.stderr)
    sys.exit(1)

# ---------------------------------------------------------------------------
# Test configuration
# ---------------------------------------------------------------------------
SEED = 42
STEP_LENGTH = 1
END_TIME = 600
TLS_IDS = ["J1", "J2", "J3", "J4"]
PROGRAM_ID = "baseline_fixed"
YELLOW_TIME = 3
ALL_RED_TIME = 2

VTYPE_ID = "smoke_passenger"  # SUMO passenger defaults, nothing overridden
WAVES = 5                     # each route departs once per wave
WAVE_PERIOD = 60              # seconds between waves; last departure < 300 s

STOPPED_SPEED = 0.1           # m/s
STOP_LINE_DIST = 3.0          # m, vehicle front considered "at the stop line"
YELLOW_ONSET_RANGE = 100.0    # m, approaching vehicles examined at yellow onset


# ---------------------------------------------------------------------------
# Network model
# ---------------------------------------------------------------------------
def approach_group(edge):
    fx, fy = edge.getFromNode().getCoord()
    tx, ty = edge.getToNode().getCoord()
    return "NS" if abs(ty - fy) > abs(tx - fx) else "EW"


def load_network():
    """Collect controlled movements and the internal lanes each one uses."""
    net = sumolib.net.readNet(str(NET_FILE), withInternal=True)
    movements = {}       # (from_edge, to_edge) -> movement info
    internal_lane = {}   # internal lane id -> (junction, tl link index)
    for tls_id in TLS_IDS:
        node = net.getNode(tls_id)
        for edge in node.getIncoming():
            if edge.getFunction() == "internal":
                continue
            for conns in edge.getOutgoing().values():
                for conn in conns:
                    if conn.getTLSID() != tls_id:
                        continue
                    idx = conn.getTLLinkIndex()
                    chain = [conn.getViaLaneID()]
                    while True:
                        nxt = [c.getViaLaneID() for c in net.getLane(chain[-1]).getOutgoing()
                               if c.getViaLaneID()]
                        if not nxt:
                            break
                        chain.append(nxt[0])
                    movements[(edge.getID(), conn.getTo().getID())] = {
                        "junction": tls_id, "index": idx, "dir": conn.getDirection(),
                        "group": approach_group(edge), "internal": chain,
                    }
                    for lane in chain:
                        internal_lane[lane] = (tls_id, idx)
    link_info = {(m["junction"], m["index"]): {**m, "from": f, "to": t}
                 for (f, t), m in movements.items()}
    entries = sorted(e.getID() for e in net.getEdges()
                     if e.getFunction() != "internal" and e.getFromNode().getID() not in TLS_IDS)
    exits = sorted(e.getID() for e in net.getEdges()
                   if e.getFunction() != "internal" and e.getToNode().getID() not in TLS_IDS)
    return net, movements, link_info, internal_lane, entries, exits


# ---------------------------------------------------------------------------
# Route generation
# ---------------------------------------------------------------------------
def candidate_paths(net, movements, entries, exits):
    """All loop-free entry->exit edge paths that use only controlled movements."""
    outgoing = defaultdict(list)
    for (f, t) in movements:
        outgoing[f].append(t)
    paths = []

    def extend(path, visited):
        last = path[-1]
        if last in exits:
            paths.append(tuple(path))
            return
        for nxt in sorted(outgoing[last]):
            node = net.getEdge(nxt).getToNode().getID()
            if node not in visited:
                extend(path + [nxt], visited | {node})

    for entry in entries:
        edge = net.getEdge(entry)
        extend([entry], {edge.getFromNode().getID(), edge.getToNode().getID()})
    return paths


def select_routes(paths):
    """Greedy, deterministic selection of paths until all 48 movements are covered."""
    def moves(path):
        return set(zip(path, path[1:]))

    uncovered = set().union(*(moves(p) for p in paths))
    selected = []
    while uncovered:
        best = min(paths, key=lambda p: (-len(moves(p) & uncovered), len(p), p))
        selected.append(best)
        uncovered -= moves(best)
    return sorted(selected)


def build_schedule(routes):
    """Return [(depart, vehicle id, route id)], spreading routes evenly inside each wave."""
    schedule = []
    for k in range(WAVES):
        for i, _ in enumerate(routes):
            offset = (i * WAVE_PERIOD) // len(routes)
            schedule.append((k * WAVE_PERIOD + offset, f"smoke_r{i:02d}_{k}", f"r{i:02d}"))
    return sorted(schedule)


def write_route_file(routes, schedule):
    root = ET.Element("routes")
    root.append(ET.Comment(
        f" UT-01 Step 2.5 smoke test only. {len(routes)} routes x {WAVES} waves, "
        f"wave period {WAVE_PERIOD} s. Vehicle type uses SUMO passenger defaults. "))
    ET.SubElement(root, "vType", id=VTYPE_ID, vClass="passenger")
    for i, path in enumerate(routes):
        ET.SubElement(root, "route", id=f"r{i:02d}", edges=" ".join(path))
    for depart, vid, rid in schedule:
        ET.SubElement(root, "vehicle", id=vid, type=VTYPE_ID, route=rid, depart=f"{depart:.2f}")
    ET.indent(root, space="    ")
    ROUTE_FILE.parent.mkdir(exist_ok=True)
    ET.ElementTree(root).write(ROUTE_FILE, encoding="UTF-8", xml_declaration=True)


def validate_routes(net, movements, routes, entries, exits):
    problems = []
    for path in routes:
        if path[0] not in entries or path[-1] not in exits:
            problems.append(f"{path}: does not run boundary entry -> boundary exit")
        for a, b in zip(path, path[1:]):
            if (a, b) not in movements:
                problems.append(f"{a}->{b}: no controlled connection")
            if net.getEdge(a).getFromNode() == net.getEdge(b).getToNode():
                problems.append(f"{a}->{b}: U-turn")
    return problems


# ---------------------------------------------------------------------------
# Simulation run with read-only observation
# ---------------------------------------------------------------------------
def sumo_command(run_dir):
    return [
        sumolib.checkBinary("sumo"),
        "-n", str(NET_FILE),
        "-a", str(TLS_FILE),
        "-r", str(ROUTE_FILE),
        "--seed", str(SEED),
        "--step-length", str(STEP_LENGTH),
        "--begin", "0",
        "--end", str(END_TIME),
        "--collision.action", "warn",
        "--collision.check-junctions", "true",
        "--tripinfo-output", str(run_dir / "tripinfo.xml"),
        "--summary-output", str(run_dir / "summary.xml"),
        "--statistic-output", str(run_dir / "statistics.xml"),
        "--collision-output", str(run_dir / "collisions.xml"),
        "--duration-log.statistics", "true",
        "--log", str(run_dir / "sumo.log"),
        "--no-step-log", "true",
    ]


def run_simulation(run_dir, net_model, label):
    net, movements, link_info, internal_lane, _, _ = net_model
    run_dir.mkdir(parents=True, exist_ok=True)
    stdout_file = open(run_dir / "sumo_stdout.txt", "w")
    traci.start(sumo_command(run_dir), label=label, stdout=stdout_file)
    conn = traci.getConnection(label)
    process = getattr(conn, "_process", None)

    obs = {
        "departed": [], "arrived": [], "teleported": [], "colliding": [], "emergency_stops": [],
        "entries": [], "red_stops": set(), "inside_junction_red": set(),
        "yellow_seen": set(), "green_seen": set(),
        "yields": [], "waits_without_foe": [], "yellow_onsets": [], "inside_at_yellow": [],
        "clearance_events": [],
        "tls_missing_steps": 0, "program_mismatch_steps": 0,
        "brake_samples": 0, "hard_brake_samples": 0, "emergency_brake_samples": 0, "max_decel": 0.0,
    }
    vtype = {}
    prev_state = {}           # (junction, idx) -> state char during previous step
    yellow_start = {}         # (junction, idx) -> time yellow began
    prev_snapshot = {}        # vehicle -> (lane, pos, speed, next_tls) at end of previous step
    in_junction = {}          # vehicle -> entry record while it occupies a junction
    entry_by_vehicle = {}     # vehicle -> list of entry records
    sub_vars = [tc.VAR_LANE_ID, tc.VAR_LANEPOSITION, tc.VAR_SPEED, tc.VAR_ACCELERATION,
                tc.VAR_NEXT_TLS, tc.VAR_LENGTH]

    try:
        while conn.simulation.getTime() < END_TIME:
            conn.simulationStep()
            t = conn.simulation.getTime() - STEP_LENGTH  # time of the step just executed

            for vid in conn.simulation.getDepartedIDList():
                obs["departed"].append(vid)
                conn.vehicle.subscribe(vid, sub_vars)
                if not vtype:
                    vtype = {
                        "accel": conn.vehicletype.getAccel(VTYPE_ID),
                        "decel": conn.vehicletype.getDecel(VTYPE_ID),
                        "emergencyDecel": conn.vehicletype.getEmergencyDecel(VTYPE_ID),
                        "apparentDecel": conn.vehicletype.getApparentDecel(VTYPE_ID),
                        "sigma": conn.vehicletype.getImperfection(VTYPE_ID),
                        "tau": conn.vehicletype.getTau(VTYPE_ID),
                        "length": conn.vehicletype.getLength(VTYPE_ID),
                        "minGap": conn.vehicletype.getMinGap(VTYPE_ID),
                        "maxSpeed": conn.vehicletype.getMaxSpeed(VTYPE_ID),
                        "speedFactor": conn.vehicletype.getSpeedFactor(VTYPE_ID),
                        "speedDev": conn.vehicletype.getSpeedDeviation(VTYPE_ID),
                        "carFollowModel": conn.vehicletype.getParameter(VTYPE_ID, "carFollowModel"),
                    }
            obs["arrived"].extend(conn.simulation.getArrivedIDList())
            obs["teleported"].extend((t, v) for v in conn.simulation.getStartingTeleportIDList())
            obs["colliding"].extend((t, v) for v in conn.simulation.getCollidingVehiclesIDList())
            obs["emergency_stops"].extend(
                (t, v) for v in conn.simulation.getEmergencyStoppingVehiclesIDList())

            # Signal states and program (read-only).
            available = set(conn.trafficlight.getIDList())
            if not set(TLS_IDS) <= available:
                obs["tls_missing_steps"] += 1
            state = {}
            for j in TLS_IDS:
                if conn.trafficlight.getProgram(j) != PROGRAM_ID:
                    obs["program_mismatch_steps"] += 1
                state[j] = conn.trafficlight.getRedYellowGreenState(j)

            # Signal transitions: yellow onset and green onset.
            green_onset = defaultdict(set)
            for (j, idx), link in link_info.items():
                s, p = state[j][idx], prev_state.get((j, idx))
                if s == "y" and p in ("G", "g"):
                    yellow_start[(j, idx)] = t
                    for vid, snap in prev_snapshot.items():
                        if internal_lane.get(snap[0]) == (j, idx):
                            # Already past the stop line (e.g. left turner at the
                            # internal waiting point): must clear, cannot stop.
                            obs["inside_at_yellow"].append({"t": t, "veh": vid, "junction": j,
                                                            "index": idx, "lane": snap[0]})
                            continue
                        if snap[0].startswith(":"):
                            continue
                        tls = snap[3]
                        if tls and tls[0][0] == j and tls[0][1] == idx and tls[0][2] <= YELLOW_ONSET_RANGE:
                            dist, speed = tls[0][2], snap[2]
                            obs["yellow_onsets"].append({
                                "t": t, "veh": vid, "junction": j, "index": idx, "dist": round(dist, 2),
                                "speed": round(speed, 2),
                                "required_decel": round(speed * speed / (2 * dist), 2) if dist > 0 else None,
                                "time_to_stop_line": round(dist / speed, 2) if speed > 0 else None,
                            })
                if s in ("G", "g") and p == "r":
                    green_onset[j].add(link["group"])

            # A newly green group must not find vehicles of the other group still in the junction.
            for j, groups in green_onset.items():
                for vid, rec in in_junction.items():
                    if rec["junction"] == j and rec["group"] not in groups:
                        obs["clearance_events"].append({
                            "t": t, "veh": vid, "junction": j, "index": rec["index"],
                            "entry_t": rec["t"], "entry_state": rec["state"],
                        })

            results = conn.vehicle.getAllSubscriptionResults()
            snapshot = {}
            for vid, r in results.items():
                lane, pos, speed = r[tc.VAR_LANE_ID], r[tc.VAR_LANEPOSITION], r[tc.VAR_SPEED]
                accel, next_tls, length = r[tc.VAR_ACCELERATION], r[tc.VAR_NEXT_TLS], r[tc.VAR_LENGTH]
                snapshot[vid] = (lane, pos, speed, next_tls)
                prev_lane = prev_snapshot.get(vid, ("",))[0]

                # Braking classes (ordinary / above comfortable decel / emergency).
                if vtype and accel < -0.1:
                    decel = -accel
                    obs["brake_samples"] += 1
                    obs["max_decel"] = max(obs["max_decel"], decel)
                    if decel > vtype["decel"] + 1e-6:
                        obs["hard_brake_samples"] += 1
                    if decel >= vtype["emergencyDecel"] - 1e-6:
                        obs["emergency_brake_samples"] += 1

                # Junction entry: front crossed the stop line during this step. With
                # 1 s steps a vehicle can skip a short internal lane (or, in principle,
                # all of them), so any move off an approach lane into the movement counts.
                link = None
                if prev_lane and not prev_lane.startswith(":") and lane != prev_lane:
                    if lane in internal_lane:
                        link = internal_lane[lane]
                    else:
                        move = movements.get((prev_lane.rsplit("_", 1)[0], lane.rsplit("_", 1)[0]))
                        if move:
                            link = (move["junction"], move["index"])
                if link:
                    j, idx = link
                    rec = {"t": t, "veh": vid, "junction": j, "index": idx,
                           "dir": link_info[(j, idx)]["dir"], "group": link_info[(j, idx)]["group"],
                           "state": state[j][idx], "speed": round(speed, 2),
                           "yellow_elapsed": (t - yellow_start[(j, idx)]) if state[j][idx] == "y" else None,
                           "front_exit_t": None, "rear_clear_t": None}
                    obs["entries"].append(rec)
                    entry_by_vehicle.setdefault(vid, []).append(rec)
                    in_junction[vid] = rec

                # Junction exit (front leaves the internal lanes, then the rear clears).
                if vid in in_junction:
                    rec = in_junction[vid]
                    if not lane.startswith(":") and rec["front_exit_t"] is None:
                        rec["front_exit_t"] = t
                    if not lane.startswith(":") and pos >= length:
                        rec["rear_clear_t"] = t
                        del in_junction[vid]

                # Signal exposure.
                if next_tls:
                    tls_id, idx, dist, s = next_tls[0]
                    if dist <= YELLOW_ONSET_RANGE:
                        if s == "y":
                            obs["yellow_seen"].add(vid)
                        elif s in ("G", "g"):
                            obs["green_seen"].add(vid)
                    if s == "r" and dist <= STOP_LINE_DIST and speed < STOPPED_SPEED:
                        if lane.startswith(":"):
                            obs["inside_junction_red"].add(vid)
                        else:
                            obs["red_stops"].add(vid)

                # Yielding at a permissive green: stopped at the stop line or at the
                # internal waiting position while SUMO reports a foe with priority.
                waiting_link = None
                if speed < STOPPED_SPEED:
                    if lane in internal_lane:
                        j, idx = internal_lane[lane]
                        if state[j][idx] == "g":
                            waiting_link = (j, idx)
                    elif next_tls and next_tls[0][2] <= STOP_LINE_DIST and next_tls[0][3] == "g":
                        waiting_link = (next_tls[0][0], next_tls[0][1])
                if waiting_link:
                    foes = [f for f in conn.vehicle.getJunctionFoes(vid, 50.0) if f[7]]
                    if foes:
                        obs["yields"].append({
                            "t": t, "veh": vid, "junction": waiting_link[0], "index": waiting_link[1],
                            "dir": link_info[waiting_link]["dir"], "lane": lane,
                            "foes": sorted({f[0] for f in foes}),
                            "foe_lanes": sorted({f[6] for f in foes}),
                        })
                    else:
                        # Waiting on 'g' although getJunctionFoes reports no foe (SUMO may
                        # still be yielding to a distant approaching vehicle).
                        obs["waits_without_foe"].append({
                            "t": t, "veh": vid, "junction": waiting_link[0],
                            "index": waiting_link[1], "lane": lane,
                        })

            prev_snapshot = snapshot
            prev_state = {(j, idx): state[j][idx] for (j, idx) in link_info}

        obs["running_at_end"] = sorted(conn.vehicle.getIDList())
        obs["end_time"] = conn.simulation.getTime()
    finally:
        conn.close()
        stdout_file.close()
    obs["returncode"] = process.returncode if process is not None else None
    obs["vtype"] = vtype

    # What each vehicle did after yellow onset: first entry into that movement.
    for onset in obs["yellow_onsets"]:
        later = [e for e in entry_by_vehicle.get(onset["veh"], [])
                 if e["junction"] == onset["junction"] and e["index"] == onset["index"]
                 and e["t"] >= onset["t"]]
        onset["entered_state"] = later[0]["state"] if later else None
        onset["entered_t"] = later[0]["t"] if later else None
    return obs


# ---------------------------------------------------------------------------
# SUMO output parsing and metrics
# ---------------------------------------------------------------------------
def parse_outputs(run_dir):
    stats = ET.parse(run_dir / "statistics.xml").getroot()
    vehicles = stats.find("vehicles").attrib
    teleports = stats.find("teleports").attrib
    safety = stats.find("safety").attrib
    trips = [t.attrib for t in ET.parse(run_dir / "tripinfo.xml").getroot().iter("tripinfo")]
    collisions = list(ET.parse(run_dir / "collisions.xml").getroot().iter("collision"))
    log = (run_dir / "sumo.log").read_text(errors="replace").splitlines()
    return vehicles, teleports, safety, trips, collisions, log


def strip_comments(path):
    text = path.read_text(errors="replace")
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


def compute_metrics(run_dir, obs, schedule, routes):
    vehicles, teleports, safety, trips, collisions, log = parse_outputs(run_dir)
    route_of = {vid: routes[int(rid[1:])] for _, vid, rid in schedule}
    warnings = [line for line in log if line.startswith("Warning")]
    errors = [line for line in log if line.startswith("Error")]
    completed = [e for e in obs["entries"] if e["front_exit_t"] is not None]

    wrong_dest = [t["id"] for t in trips
                  if t["arrivalLane"].rsplit("_", 1)[0] != route_of[t["id"]][-1]]
    vaporized = [t["id"] for t in trips if t.get("vaporized")]
    departed, arrived, running = set(obs["departed"]), set(obs["arrived"]), set(obs["running_at_end"])
    removed = sorted(departed - arrived - running)

    n = len(trips)
    yellow_entries = [e for e in obs["entries"] if e["state"] == "y"]
    # Time between the rear clearing the junction and the conflicting green.
    clearance_margins = [
        e["t"] - e["yellow_elapsed"] + YELLOW_TIME + ALL_RED_TIME - e["rear_clear_t"]
        for e in yellow_entries if e["rear_clear_t"] is not None
    ]
    required = [o["required_decel"] for o in obs["yellow_onsets"] if o["required_decel"] is not None]
    comfortable = obs["vtype"]["decel"]
    # Above comfortable decel to stop (continuous-time estimate v^2 / 2d).
    exceeded = [o for o in obs["yellow_onsets"]
                if o["required_decel"] is not None and o["required_decel"] > comfortable]
    # Dilemma zone: cannot stop comfortably AND cannot reach the stop line during yellow.
    dilemma = [o for o in exceeded
               if o["time_to_stop_line"] is not None and o["time_to_stop_line"] > YELLOW_TIME]

    metrics = {
        "scheduled": len(schedule),
        "loaded": int(vehicles["loaded"]),
        "inserted": int(vehicles["inserted"]),
        "arrived": len(trips),
        "running_at_end": int(vehicles["running"]),
        "waiting_insertion_at_end": int(vehicles["waiting"]),
        "avg_trip_duration_s": round(sum(float(t["duration"]) for t in trips) / n, 3) if n else None,
        "avg_trip_waiting_s": round(sum(float(t["waitingTime"]) for t in trips) / n, 3) if n else None,
        "avg_time_loss_s": round(sum(float(t["timeLoss"]) for t in trips) / n, 3) if n else None,
        "max_trip_duration_s": max((float(t["duration"]) for t in trips), default=None),
        "collisions_stats": int(safety["collisions"]),
        "collisions_output": len(collisions),
        "collisions_traci": len(obs["colliding"]),
        "emergency_braking_stats": int(safety["emergencyBraking"]),
        "emergency_stops_stats": int(safety["emergencyStops"]),
        "emergency_braking_log": sum("emergency braking" in w.lower() for w in warnings),
        "teleports_stats": int(teleports["total"]),
        "teleports_traci": len(obs["teleported"]),
        "unexpected_removals": len(removed) + len(vaporized),
        "wrong_destination": len(wrong_dest),
        "warnings": len(warnings),
        "errors": len(errors),
        "returncode": obs["returncode"],
        "end_time": obs["end_time"],
        "turns_completed": dict(sorted(Counter(e["dir"] for e in completed).items())),
        "movements_used": len({(e["junction"], e["index"]) for e in completed}),
        "entries_by_state": dict(sorted(Counter(e["state"] for e in obs["entries"]).items())),
        "entries_by_junction": dict(sorted(Counter(e["junction"] for e in obs["entries"]).items())),
        "red_light_entries": sum(e["state"] == "r" for e in obs["entries"]),
        "vehicles_stopped_at_red": len(obs["red_stops"]),
        "vehicles_seeing_yellow": len(obs["yellow_seen"]),
        "vehicles_seeing_green": len(obs["green_seen"]),
        "yield_observations": len(obs["yields"]),
        "vehicles_yielding": len({y["veh"] for y in obs["yields"]}),
        "yielding_left_turners": len({y["veh"] for y in obs["yields"] if y["dir"] == "l"}),
        "permissive_waits_without_reported_foe": len(obs["waits_without_foe"]),
        "vehicles_waiting_without_reported_foe": len({w["veh"] for w in obs["waits_without_foe"]}),
        "max_wait_without_reported_foe_s": max(
            Counter(w["veh"] for w in obs["waits_without_foe"]).values(), default=0),
        "yellow_entries": len(yellow_entries),
        "max_yellow_elapsed_at_entry_s": max((e["yellow_elapsed"] for e in yellow_entries), default=None),
        "min_clearance_margin_s": min(clearance_margins, default=None),
        "yellow_onset_vehicles": len(obs["yellow_onsets"]),
        "max_required_decel_at_yellow": max(required, default=None),
        "comfortable_decel_exceeded_at_yellow": len(exceeded),
        "exceeded_outcomes": dict(sorted(Counter(str(o["entered_state"]) for o in exceeded).items())),
        "dilemma_zone_vehicles": len(dilemma),
        "vehicles_inside_junction_at_yellow": len({o["veh"] for o in obs["inside_at_yellow"]}),
        "vehicles_stopped_inside_junction_on_red": len(obs["inside_junction_red"]),
        "clearance_events": len(obs["clearance_events"]),
        "brake_samples": obs["brake_samples"],
        "hard_brake_samples": obs["hard_brake_samples"],
        "emergency_brake_samples": obs["emergency_brake_samples"],
        "max_decel": round(obs["max_decel"], 3),
        "tls_missing_steps": obs["tls_missing_steps"],
        "program_mismatch_steps": obs["program_mismatch_steps"],
        "tripinfo_sha1": hashlib.sha1(strip_comments(run_dir / "tripinfo.xml").encode()).hexdigest(),
    }
    details = {"warnings": warnings, "errors": errors, "wrong_destination": wrong_dest,
               "removed": removed, "vaporized": vaporized}
    return metrics, details


def write_evidence(run_dir, obs):
    def dump(name, rows):
        with open(run_dir / name, "w") as fh:
            json.dump(rows, fh, indent=1, sort_keys=True)
    dump("junction_entries.json", obs["entries"])
    dump("yield_events.json", obs["yields"])
    dump("permissive_waits_without_foe.json", obs["waits_without_foe"])
    dump("yellow_onsets.json", obs["yellow_onsets"])
    dump("inside_junction_at_yellow.json", obs["inside_at_yellow"])
    dump("clearance_events.json", obs["clearance_events"])


# ---------------------------------------------------------------------------
# Checks and report
# ---------------------------------------------------------------------------
class Report:
    def __init__(self):
        self.lines = []
        self.counts = Counter()

    def line(self, text=""):
        print(text)
        self.lines.append(text)

    def section(self, title):
        self.line(f"\n=== {title} ===")

    def result(self, status, message, detail=""):
        self.counts[status] += 1
        self.line(f"[{status}] {message}" + (f" -> {detail}" if detail else ""))

    def check(self, condition, message, detail=""):
        self.result("PASS" if condition else "FAIL", message, detail)


def main():
    for path in (NET_FILE, TLS_FILE):
        if not path.is_file():
            print(f"ERROR: missing {path.relative_to(PROJECT_ROOT)}", file=sys.stderr)
            return 1

    rep = Report()
    net_model = load_network()
    net, movements, link_info, _, entries, exits = net_model

    paths = candidate_paths(net, movements, entries, exits)
    routes = select_routes(paths)
    schedule = build_schedule(routes)
    write_route_file(routes, schedule)

    rep.section("Smoke-test demand")
    rep.line(f"Route file: {ROUTE_FILE.relative_to(PROJECT_ROOT)}")
    rep.line(f"{len(routes)} routes (selected from {len(paths)} loop-free entry->exit paths), "
             f"{WAVES} waves every {WAVE_PERIOD} s, {len(schedule)} vehicles")
    for i, path in enumerate(routes):
        dirs = "".join(movements[(a, b)]["dir"] for a, b in zip(path, path[1:]))
        departs = [d for d, _, rid in schedule if rid == f"r{i:02d}"]
        rep.line(f"  r{i:02d} [{dirs}] {' '.join(path)}  depart={departs}")

    rep.section("Route validity")
    problems = validate_routes(net, movements, routes, entries, exits)
    rep.check(not problems, "Routes are connected boundary->boundary paths without U-turns",
              "; ".join(problems))
    route_moves = {m for p in routes for m in zip(p, p[1:])}
    rep.check(route_moves == set(movements),
              f"Routes cover all {len(movements)} controlled movements",
              f"missing {sorted(set(movements) - route_moves)}")
    rep.check(set(p[0] for p in routes) == set(entries),
              "Vehicles enter from all 8 boundary entries (all four directions)")

    runs = {}
    for run in ("run1", "run2"):
        run_dir = RESULTS_DIR / run
        print(f"\nRunning SUMO ({run}) ...")
        obs = run_simulation(run_dir, net_model, f"smoke_{run}")
        metrics, details = compute_metrics(run_dir, obs, schedule, routes)
        write_evidence(run_dir, obs)
        runs[run] = (obs, metrics, details)

    obs, m, details = runs["run1"]
    rep.section("SUMO configuration")
    rep.line("Command: " + " ".join(Path(a).name if i == 0 else a
                                    for i, a in enumerate(sumo_command(RESULTS_DIR / "run1"))))
    rep.line("Collision settings: collision.action=warn, collision.check-junctions=true, "
             "collision.check-junctions.mingap=0 (default), collision.mingap-factor=-1 "
             "(default: car-following model value), emergencydecel.warning-threshold=1 (default), "
             "time-to-teleport=300 (default), ignore-junction-blocker=-1 (default)")
    rep.line(f"Vehicle type '{VTYPE_ID}' (SUMO passenger defaults, read back via TraCI): "
             + ", ".join(f"{k}={v}" for k, v in obs["vtype"].items()))

    rep.section("Metrics (run1, from SUMO statistic/tripinfo output)")
    for key in ("scheduled", "loaded", "inserted", "arrived", "running_at_end",
                "waiting_insertion_at_end", "avg_trip_duration_s", "avg_trip_waiting_s",
                "avg_time_loss_s", "max_trip_duration_s", "collisions_stats",
                "emergency_braking_stats", "emergency_stops_stats", "teleports_stats",
                "unexpected_removals", "turns_completed", "movements_used", "entries_by_state",
                "entries_by_junction"):
        rep.line(f"  {key}: {m[key]}")

    rep.section("Signal, yielding and timing observations (run1, read-only TraCI)")
    for key in ("vehicles_seeing_green", "vehicles_seeing_yellow", "vehicles_stopped_at_red",
                "red_light_entries", "yield_observations", "vehicles_yielding",
                "yielding_left_turners", "permissive_waits_without_reported_foe",
                "vehicles_waiting_without_reported_foe", "max_wait_without_reported_foe_s",
                "yellow_entries", "max_yellow_elapsed_at_entry_s",
                "min_clearance_margin_s", "yellow_onset_vehicles", "max_required_decel_at_yellow",
                "comfortable_decel_exceeded_at_yellow", "exceeded_outcomes", "dilemma_zone_vehicles",
                "vehicles_inside_junction_at_yellow", "vehicles_stopped_inside_junction_on_red",
                "clearance_events", "brake_samples", "hard_brake_samples",
                "emergency_brake_samples", "max_decel"):
        rep.line(f"  {key}: {m[key]}")
    for y in obs["yields"][:5]:
        rep.line(f"  yield example: t={y['t']:.0f} {y['veh']} at {y['junction']} link {y['index']} "
                 f"({y['dir']}) on {y['lane']} yields to {y['foes']} on {y['foe_lanes']}")
    for w in details["warnings"][:10]:
        rep.line(f"  SUMO {w}")

    rep.section("Checks")
    rep.check(m["errors"] == 0 and m["end_time"] >= END_TIME and m["returncode"] == 0,
              "1. SUMO ran to the end (600 s) without errors and exited with code 0",
              f"errors={m['errors']}, end={m['end_time']}, returncode={m['returncode']}")
    route_errors = [w for w in details["warnings"] + details["errors"]
                    if "route" in w.lower() or "connection" in w.lower()]
    rep.check(not problems and not route_errors, "2. Routes valid (script check and SUMO load)",
              "; ".join(route_errors[:3]))
    rep.check(m["inserted"] == m["scheduled"] == m["loaded"],
              "3. All scheduled vehicles were inserted",
              f"scheduled={m['scheduled']}, loaded={m['loaded']}, inserted={m['inserted']}")
    rep.check(set(m["entries_by_junction"]) == set(TLS_IDS),
              "4. Vehicles crossed all four controlled intersections", str(m["entries_by_junction"]))
    rep.check(m["arrived"] == m["inserted"] and m["wrong_destination"] == 0,
              "5. Every inserted vehicle arrived on its route's boundary exit edge",
              f"arrived={m['arrived']}/{m['inserted']}, running={m['running_at_end']}, "
              f"wrong destination={details['wrong_destination']}")
    turns = m["turns_completed"]
    rep.check(all(turns.get(d, 0) > 0 for d in "lsr"),
              "6. Left, straight and right movements completed", str(turns))
    rep.check(m["movements_used"] == len(movements),
              f"6b. All {len(movements)} controlled movements were driven", f"{m['movements_used']}")
    rep.check(m["vehicles_stopped_at_red"] > 0,
              "7a. Vehicles stopped at the stop line on red", f"{m['vehicles_stopped_at_red']}")
    rep.check(m["red_light_entries"] == 0,
              "7b. No vehicle entered an intersection on red", f"{m['red_light_entries']}")
    rep.check(m["vehicles_seeing_yellow"] > 0 and m["vehicles_seeing_green"] > 0,
              "7c. Vehicles were exposed to green and yellow signals")
    if m["yielding_left_turners"] > 0:
        rep.result("PASS", "8. Permissive left turners observed stopped on 'g' while SUMO reported "
                   "a priority foe (getJunctionFoes egoResponse)",
                   f"{m['yielding_left_turners']} vehicles, {m['yield_observations']} observations")
    else:
        rep.result("UNVERIFIED", "8. Permissive left-turn yielding not observed in this run")
    if m["vehicles_waiting_without_reported_foe"]:
        rep.result("UNVERIFIED", "8b. Some vehicles waited on 'g' with no foe reported by "
                   "getJunctionFoes; cause not established automatically (likely yielding to a "
                   "distant approaching foe)",
                   f"{m['vehicles_waiting_without_reported_foe']} vehicles, longest "
                   f"{m['max_wait_without_reported_foe_s']} s; see permissive_waits_without_foe.json")
    rep.check(m["collisions_stats"] == m["collisions_output"] == m["collisions_traci"] == 0,
              "9. No collisions (statistics, collision-output, TraCI)",
              f"{m['collisions_stats']}/{m['collisions_output']}/{m['collisions_traci']}")
    rep.check(m["emergency_braking_stats"] == m["emergency_braking_log"] == 0
              and m["emergency_brake_samples"] == 0,
              "10. No emergency braking (statistics, log warnings, observed decel)",
              f"stats={m['emergency_braking_stats']}, log={m['emergency_braking_log']}, "
              f"samples={m['emergency_brake_samples']}")
    rep.check(m["teleports_stats"] == m["teleports_traci"] == 0, "11. No teleports",
              f"{m['teleports_stats']}/{m['teleports_traci']}")
    rep.check(m["unexpected_removals"] == 0, "12. No unexpected vehicle removals",
              f"removed={details['removed']}, vaporized={details['vaporized']}")
    rep.check(m["tls_missing_steps"] == 0, "13. J1-J4 accessible through TraCI at every step")
    rep.check(m["program_mismatch_steps"] == 0, f"14. Active program stayed {PROGRAM_ID} at every step")

    m2 = runs["run2"][1]
    diffs = sorted(k for k in m if m[k] != m2[k])
    rep.check(not diffs, "15. Second run with seed 42 reproduced every metric and tripinfo exactly",
              ", ".join(f"{k}: {m[k]} vs {m2[k]}" for k in diffs))

    rep.section("Timing safety investigation (3 s yellow, 2 s all-red)")
    if m["clearance_events"]:
        rep.result("CONCERN", "Vehicles still inside a junction when the conflicting group got green",
                   f"{m['clearance_events']} events; see results/smoke_test/run1/clearance_events.json")
    else:
        rep.result("PASS", "No vehicle of the previous group was inside a junction when the "
                   "conflicting group got green")
    if m["min_clearance_margin_s"] is not None and m["min_clearance_margin_s"] < 0:
        rep.result("CONCERN", "A yellow-entering vehicle cleared the junction after all-red ended",
                   f"min margin {m['min_clearance_margin_s']} s")
    elif m["min_clearance_margin_s"] is not None:
        rep.result("PASS", "Yellow-entering vehicles cleared the junction before all-red ended",
                   f"min margin {m['min_clearance_margin_s']} s over {m['yellow_entries']} entries")
    if m["dilemma_zone_vehicles"]:
        rep.result("CONCERN", "Vehicles caught in the dilemma zone at yellow onset (could neither "
                   f"stop at <= {obs['vtype']['decel']} m/s^2 nor reach the stop line within "
                   f"{YELLOW_TIME} s)", f"{m['dilemma_zone_vehicles']}; see yellow_onsets.json")
    else:
        rep.result("PASS", "No approaching vehicle was in the dilemma zone at yellow onset",
                   f"{m['yellow_onset_vehicles']} vehicles examined")
    if m["comfortable_decel_exceeded_at_yellow"]:
        rep.line(f"[INFO] {m['comfortable_decel_exceeded_at_yellow']} approaching vehicles would have "
                 f"needed > {obs['vtype']['decel']} m/s^2 (continuous estimate v^2/2d) to stop; "
                 f"their next entry state: {m['exceeded_outcomes']}; observed max decel "
                 f"{m['max_decel']} m/s^2")
    rep.result("UNVERIFIED", "General adequacy of 3 s yellow / 2 s all-red: one small deterministic "
               "sample, default driver model only")

    rep.section("Summary")
    rep.line(", ".join(f"{k}: {rep.counts[k]}" for k in ("PASS", "FAIL", "UNVERIFIED", "CONCERN")))
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    (RESULTS_DIR / "smoke_test_report.txt").write_text("\n".join(rep.lines) + "\n")
    with open(RESULTS_DIR / "metrics.json", "w") as fh:
        json.dump({"run1": m, "run2": m2}, fh, indent=1, sort_keys=True)
    print(f"\nReport written to {(RESULTS_DIR / 'smoke_test_report.txt').relative_to(PROJECT_ROOT)}")

    if rep.counts["FAIL"]:
        print("SMOKE TEST FAILED")
        return 1
    print("SMOKE TEST PASSED (see UNVERIFIED/CONCERN items)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
