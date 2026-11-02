"""Read-only TraCI collector for lane-level observations (UT-02, Step 2).

Sampling convention
-------------------
SUMO starts at the scenario's begin time (0 s). The collector advances the
simulation in 1 s steps with simulationStep(). After each step it reads
T = traci.simulation.getTime(), the actual TraCI time, and the state at the
end of the step that advanced the clock to T. An observation is recorded
whenever T is a multiple of the sampling interval (10, 20, ..., horizon). The
initial state at T = 0, before any step, is never recorded, so no
observation is duplicated. The signal state reported at T is the one applied
during [T-1, T).

Per step (1 s) the collector also tracks:
- the phase history (for phase_elapsed_s);
- lane vehicle-ID sets (for arrivals_10s);
- collisions, teleports and emergency stops.

No TraCI command changes the simulation.
"""

import json
import subprocess
import xml.etree.ElementTree as ET
from collections import Counter

import sumolib
import traci
import traci.constants as tc

from . import quality
from .project import (MAPPING_FILE, NET_FILE, PROJECT_ROOT, SUMO_CFG, TLS_FILE, rel,
                      ut01_routes, ut01_runner)
from .schema import SAMPLING_INTERVAL_S

TLS_IDS = ut01_runner.TLS_IDS
PROGRAM_ID = ut01_runner.PROGRAM_ID
LANE_VARS = [tc.LAST_STEP_VEHICLE_ID_LIST, tc.LAST_STEP_VEHICLE_NUMBER,
             tc.LAST_STEP_VEHICLE_HALTING_NUMBER, tc.LAST_STEP_MEAN_SPEED]


class CollectionError(Exception):
    """Raised for invalid inputs detected before the simulation starts."""


def load_lane_mapping(net, mapping_file=MAPPING_FILE):
    """[(intersection, lane info)] from the UT-01 mapping, verified against the network."""
    with open(mapping_file, encoding="utf-8") as fh:
        mapping = json.load(fh)
    tls_ids = sorted(t.getID() for t in net.getTrafficLights())
    if sorted(mapping["intersections"]) != TLS_IDS or tls_ids != TLS_IDS:
        raise CollectionError(f"traffic lights in mapping {sorted(mapping['intersections'])} / network "
                              f"{tls_ids} differ from {TLS_IDS}")
    lanes = []
    for j in TLS_IDS:
        node_incoming = {lane.getID() for e in net.getNode(j).getIncoming()
                         if e.getFunction() != "internal" for lane in e.getLanes()}
        entries = mapping["intersections"][j]["incoming_lanes"]
        mapped = {entry["lane"] for entry in entries}
        if mapped != node_incoming:
            raise CollectionError(f"{j}: mapped lanes {sorted(mapped)} != network incoming {sorted(node_incoming)}")
        for entry in sorted(entries, key=lambda e: e["lane"]):
            lanes.append((j, entry))
    return lanes


def _event_junction(net, lane_id):
    """Controlled intersection associated with a collision lane."""
    j = quality.junction_of_lane(lane_id)
    if j:
        return j
    edge = net.getLane(lane_id).getEdge()
    for node in (edge.getToNode(), edge.getFromNode()):
        if node.getID() in TLS_IDS:
            return node.getID()
    return None


def _parse_sumo_outputs(run_dir):
    """Collision events and safety statistics from SUMO's own output files."""
    out = {"collision_output_ok": False, "collision_output_events": [], "statistics": None,
           "log_warnings": [], "log_errors": []}
    try:
        root = ET.parse(run_dir / "collisions.xml").getroot()
        out["collision_output_events"] = [c.attrib for c in root.iter("collision")]
        out["collision_output_ok"] = True
    except (OSError, ET.ParseError) as exc:
        out["collision_output_error"] = f"{type(exc).__name__}: {exc}"
    try:
        stats = ET.parse(run_dir / "statistics.xml").getroot()
        out["statistics"] = {
            "vehicles": {k: int(v) for k, v in stats.find("vehicles").attrib.items()},
            "teleports": {k: int(v) for k, v in stats.find("teleports").attrib.items()},
            "safety": {k: int(v) for k, v in stats.find("safety").attrib.items()},
        }
    except (OSError, ET.ParseError, AttributeError) as exc:
        out["statistics_error"] = f"{type(exc).__name__}: {exc}"
    log = run_dir / "sumo.log"
    if log.is_file():
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
        out["log_warnings"] = [line for line in lines if line.startswith("Warning")]
        out["log_errors"] = [line for line in lines if line.startswith("Error")]
    return out


def collect_run(scenario, seed, route_file, run_dir, run_id, collision_policy,
                end_s=None, sampling_interval=SAMPLING_INTERVAL_S):
    """Run one simulation and return (raw rows, run manifest)."""
    config = ut01_routes.load_scenario(scenario)
    if end_s is not None:
        config = dict(config, simulation=dict(config["simulation"], end_s=end_s))
    sim = config["simulation"]
    begin, end, step = sim["begin_s"], sim["end_s"], sim["step_length_s"]
    if step != 1:
        raise CollectionError(f"step length must be 1 s, got {step}")
    if not route_file.is_file():
        raise CollectionError(f"route file not found: {route_file}")

    net = sumolib.net.readNet(str(NET_FILE))
    lanes = load_lane_mapping(net)
    lane_ids = [entry["lane"] for _, entry in lanes]
    run_dir.mkdir(parents=True, exist_ok=True)
    sumo_binary = sumolib.checkBinary("sumo")  # honours SUMO_HOME; returns 'sumo' for PATH lookup
    port = sumolib.miscutils.getFreeSocketPort()
    cmd = ut01_runner.sumo_command(config, seed, route_file, run_dir, port)

    manifest = {
        "run_id": run_id, "scenario_id": scenario, "seed": seed, "route_seed": seed, "sumo_seed": seed,
        "simulation_config": rel(SUMO_CFG), "route_file": rel(route_file),
        "sumo_command_args": [rel(a) if (PROJECT_ROOT.as_posix() in str(a).replace("\\", "/")) else a
                              for a in cmd[1:]],
        "simulation_start_s": begin, "expected_end_time_s": end, "step_length_s": step,
        "sampling_interval_s": sampling_interval, "collision_policy": collision_policy,
        "input_file_hashes": {rel(p): ut01_runner.sha256_bytes(p.read_bytes())
                              for p in (NET_FILE, TLS_FILE, SUMO_CFG, MAPPING_FILE, route_file,
                                        ut01_routes.SCENARIO_DIR / f"{scenario}.json")},
    }
    rows, collisions, teleports = [], [], []
    seen_collisions = set()
    stats = Counter()
    error = None
    T = begin
    with open(run_dir / "sumo_stdout.txt", "w") as out, open(run_dir / "sumo_stderr.txt", "w") as err:
        try:
            proc = subprocess.Popen(cmd, stdout=out, stderr=err)
        except OSError as exc:
            raise CollectionError(f"cannot start SUMO ({sumo_binary}): {exc}") from exc
        conn = None
        try:
            traci.init(port, label=run_id, proc=proc)
            conn = traci.getConnection(run_id)
            api_version, sumo_version = conn.getVersion()
            manifest.update({"sumo_version": sumo_version, "traci_api_version": api_version,
                             "traci_module": "traci bundled with SUMO (no separate package version); "
                                             f"path {traci.__file__}"})
            found_tls = sorted(conn.trafficlight.getIDList())
            if found_tls != TLS_IDS:
                raise CollectionError(f"TraCI traffic lights {found_tls} != {TLS_IDS}")
            for j in TLS_IDS:
                controlled = set(conn.trafficlight.getControlledLanes(j))
                mapped = {entry["lane"] for jj, entry in lanes if jj == j}
                if controlled != mapped:
                    raise CollectionError(f"{j}: TraCI controlled lanes {sorted(controlled)} != mapping")
                conn.trafficlight.subscribe(j, [tc.TL_CURRENT_PHASE, tc.TL_CURRENT_PROGRAM])
            for lane in lane_ids:
                conn.lane.subscribe(lane, LANE_VARS)

            phase = {j: conn.trafficlight.getPhase(j) for j in TLS_IDS}
            phase_start = {j: begin for j in TLS_IDS}
            prev_ids = {lane: set(conn.lane.getLastStepVehicleIDs(lane)) for lane in lane_ids}
            entries = Counter()
            spent_mismatch = Counter()
            steps = 0
            while T < end:
                conn.simulationStep()
                steps += 1
                T = conn.simulation.getTime()
                if abs(T - (begin + steps * step)) > 1e-9:
                    raise RuntimeError(f"unexpected simulation time {T} after {steps} steps")
                t_int = int(round(T))

                tls = conn.trafficlight.getAllSubscriptionResults()
                program_ok = {}
                for j in TLS_IDS:
                    p = tls[j][tc.TL_CURRENT_PHASE]
                    if p != phase[j]:
                        phase[j], phase_start[j] = p, T - step
                    program_ok[j] = tls[j][tc.TL_CURRENT_PROGRAM] == PROGRAM_ID
                    if abs(conn.trafficlight.getSpentDuration(j) - (T - phase_start[j])) > 1e-6:
                        spent_mismatch[j] += 1

                lane_res = conn.lane.getAllSubscriptionResults()
                current_ids = {}
                for lane in lane_ids:
                    ids = set(lane_res[lane][tc.LAST_STEP_VEHICLE_ID_LIST])
                    entries[lane] += len(ids - prev_ids[lane])
                    prev_ids[lane] = current_ids[lane] = ids

                for vid in conn.simulation.getStartingTeleportIDList():
                    teleports.append({"event_id": f"{run_id}#t{len(teleports) + 1}", "time_s": t_int,
                                      "vehicle": vid, "kind": "teleport_start", "junction": None})
                for vid in conn.simulation.getEndingTeleportIDList():
                    lane = next((ln for ln, ids in current_ids.items() if vid in ids), None)
                    teleports.append({"event_id": f"{run_id}#t{len(teleports) + 1}", "time_s": t_int,
                                      "vehicle": vid, "kind": "teleport_end", "lane": lane, "junction": None})
                for c in conn.simulation.getCollisions():
                    key = (c.collider, c.victim, c.lane)
                    if key not in seen_collisions:
                        seen_collisions.add(key)
                        collisions.append({
                            "event_id": f"{run_id}#c{len(collisions) + 1}", "time_s": t_int,
                            "sumo_step_time_s": t_int - step, "lane": c.lane,
                            "junction": _event_junction(net, c.lane), "collider": c.collider,
                            "victim": c.victim, "type": c.type,
                        })
                stats["emergency_stopping_vehicle_steps"] += len(
                    conn.simulation.getEmergencyStoppingVehiclesIDList())

                if t_int % sampling_interval == 0:
                    for j, entry in lanes:
                        lane = entry["lane"]
                        r = lane_res[lane]
                        n = r[tc.LAST_STEP_VEHICLE_NUMBER]
                        issues = []
                        if len(current_ids[lane]) != n:
                            issues.append("vehicle ID list length != vehicle count")
                        if not program_ok[j]:
                            issues.append(f"active program is not {PROGRAM_ID}")
                        if abs(conn.trafficlight.getSpentDuration(j) - (T - phase_start[j])) > 1e-6:
                            issues.append("phase history disagrees with getSpentDuration")
                        rows.append({
                            "run_id": run_id, "scenario_id": scenario, "seed": seed, "sim_time_s": t_int,
                            "intersection_id": j, "lane_id": lane, "approach": entry["approach_from"],
                            "approach_group": entry["group"],
                            "queue_count": r[tc.LAST_STEP_VEHICLE_HALTING_NUMBER], "vehicle_count": n,
                            # SUMO reports the lane speed limit for an empty lane: store null instead.
                            "mean_speed_mps": round(r[tc.LAST_STEP_MEAN_SPEED], 4) if n > 0 else None,
                            "tls_phase_index": phase[j], "phase_elapsed_s": int(round(T - phase_start[j])),
                            "arrivals_10s": entries[lane],
                            "collision_affected": None, "quality_status": None, "quality_reason": None,
                            "_issues": issues,
                        })
                    entries.clear()
            manifest["steps_executed"] = steps
            manifest["phase_spent_duration_mismatch_steps"] = dict(spent_mismatch)
        except (traci.exceptions.TraCIException, traci.exceptions.FatalTraCIError, ConnectionError,
                RuntimeError) as exc:
            error = f"{type(exc).__name__}: {exc}"
        finally:
            if conn is not None:
                try:
                    conn.close()
                except (traci.exceptions.FatalTraCIError, ConnectionError, OSError) as exc:
                    error = error or f"close failed: {exc}"
            try:
                proc.wait(timeout=120)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    manifest["returncode"] = proc.returncode
    manifest["actual_end_time_s"] = T

    sumo_out = _parse_sumo_outputs(run_dir)
    completed = (error is None and T >= end and proc.returncode == 0 and not sumo_out["log_errors"])
    # Cross-check TraCI collision observations against SUMO's collision output.
    output_keys = sorted((c["collider"], c["victim"], c["lane"]) for c in sumo_out["collision_output_events"])
    traci_keys = sorted((c["collider"], c["victim"], c["lane"]) for c in collisions)
    consistent = sumo_out["collision_output_ok"] and output_keys == traci_keys
    collision_info = consistent and completed
    for c in collisions:
        c["source"] = "TraCI getCollisions + SUMO collision-output" if consistent else "TraCI getCollisions"

    run_info = {"completed": completed, "collision_info_available": collision_info,
                "collisions": collisions, "teleports": teleports}
    quality.annotate_observations(rows, run_info, collision_policy)
    rows.sort(key=lambda r: (r["sim_time_s"], r["intersection_id"], r["lane_id"]))

    expected_obs = len(lane_ids) * int((end - begin) // sampling_interval)
    manifest.update({
        "completion_status": "completed" if completed else ("incomplete" if rows else "failed"),
        "error": error,
        "observation_count": len(rows), "expected_observation_count": expected_obs,
        "collision_detected": (len(collisions) > 0) if collision_info else None,
        "collision_information": "verified (TraCI and collision-output agree)" if collision_info else
                                 "UNAVAILABLE or inconsistent - treat as unknown, not collision-free",
        "collision_events": collisions,
        "collision_output_events": sumo_out["collision_output_events"],
        "teleport_events": teleports,
        "sumo_statistics": sumo_out["statistics"],
        "emergency_stopping_vehicle_steps": stats["emergency_stopping_vehicle_steps"],
        "sumo_warnings": sumo_out["log_warnings"], "sumo_errors": sumo_out["log_errors"],
        "quality_status_counts": dict(sorted(Counter(r["quality_status"] for r in rows).items())),
    })
    return rows, manifest

