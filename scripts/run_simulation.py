"""Run the traffic-demand scenarios in SUMO and collect metrics (UT-01, Step 3).

For each run the script (re)generates the scenario's route file, starts SUMO
with `config/simulation.sumocfg`, observes the simulation through read-only
TraCI queries (no control commands), and writes all outputs to
`results/scenarios/<scenario>/seed_<seed>[_<run-id>]/`.

Queue definition (provisional, UT-01 only; finalized in UT-02):
    a stopped vehicle has speed < 0.1 m/s and is on a regular incoming lane
    of J1-J4. Each vehicle is counted at most once per 1 s step. Counts are
    vehicles, not queue lengths in meters.

Usage (from the project root):
    python scripts/run_simulation.py --scenario low --seed 42
    python scripts/run_simulation.py --all --seed 42 [--run-id repeat]
"""

import argparse
import csv
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import traceback
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True

PROJECT_ROOT = Path(__file__).resolve().parent.parent
NET_FILE = PROJECT_ROOT / "network" / "urban.net.xml"
TLS_FILE = PROJECT_ROOT / "config" / "traffic_lights.add.xml"
SUMO_CFG = PROJECT_ROOT / "config" / "simulation.sumocfg"
RESULTS_ROOT = PROJECT_ROOT / "results" / "scenarios"

sys.path.insert(0, str(PROJECT_ROOT / "demand"))
import generate_routes as gr  # noqa: E402

if "SUMO_HOME" in os.environ:
    sys.path.append(str(Path(os.environ["SUMO_HOME"]) / "tools"))
import sumolib  # noqa: E402
import traci  # noqa: E402
import traci.constants as tc  # noqa: E402

TLS_IDS = ["J1", "J2", "J3", "J4"]
PROGRAM_ID = "baseline_fixed"
STOPPED_SPEED = 0.1  # m/s
OUTPUT_FILES = ["tripinfo.xml", "summary.xml", "statistics.xml", "collisions.xml", "sumo.log"]
HASHED_OUTPUTS = ["tripinfo.xml", "summary.xml", "statistics.xml", "collisions.xml",
                  "queue_timeseries.csv"]


# ---------------------------------------------------------------------------
# Helpers shared with the validation scripts
# ---------------------------------------------------------------------------
def run_dir_for(scenario, seed, run_id=None):
    name = f"seed_{seed}" + (f"_{run_id}" if run_id else "")
    return RESULTS_ROOT / scenario / name


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def normalized_text(path):
    """Output content with run-specific metadata removed.

    Removed: XML comments (generation timestamp, absolute paths), the
    <performance> element of statistics.xml (wall-clock timing) and the
    per-step wall-clock `duration` attribute of summary.xml.
    """
    text = path.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    if path.name == "statistics.xml":
        text = re.sub(r"\s*<performance\b[^>]*/>", "", text)
    if path.name == "summary.xml":
        text = re.sub(r'\s+duration="[^"]*"', "", text)
    return text


def normalized_hash(path):
    return sha256_bytes(normalized_text(path).encode("utf-8"))


def queue_lanes(net):
    """Regular incoming lanes of J1-J4: {lane id: (junction, approach group)}."""
    lanes = {}
    for j in TLS_IDS:
        for edge in net.getNode(j).getIncoming():
            if edge.getFunction() == "internal":
                continue
            fx, fy = edge.getFromNode().getCoord()
            tx, ty = edge.getToNode().getCoord()
            group = "NS" if abs(ty - fy) > abs(tx - fx) else "EW"
            for lane in edge.getLanes():
                lanes[lane.getID()] = (j, group)
    return dict(sorted(lanes.items()))


def warning_category(line):
    """Collapse IDs and numbers so similar warnings group together."""
    line = re.sub(r"'[^']*'", "'*'", line)
    return re.sub(r"\d+(\.\d+)?", "#", line)


# ---------------------------------------------------------------------------
# Simulation
# ---------------------------------------------------------------------------
def prepare_run_dir(run_dir):
    """Start from an empty directory; keep evidence of a previous failed run."""
    if run_dir.exists():
        meta = run_dir / "run_metadata.json"
        status = json.loads(meta.read_text())["status"] if meta.is_file() else "unknown"
        if status == "success":
            shutil.rmtree(run_dir)
        else:
            n = 1
            while run_dir.with_name(f"{run_dir.name}_failed_{n}").exists():
                n += 1
            run_dir.rename(run_dir.with_name(f"{run_dir.name}_failed_{n}"))
    run_dir.mkdir(parents=True)


def sumo_command(config, seed, route_file, run_dir, port):
    sim = config["simulation"]
    return [
        sumolib.checkBinary("sumo"),
        "-c", str(SUMO_CFG),
        "-r", str(route_file),
        "--seed", str(seed),
        "--begin", str(sim["begin_s"]),
        "--end", str(sim["end_s"]),
        "--step-length", str(sim["step_length_s"]),
        "--tripinfo-output", str(run_dir / "tripinfo.xml"),
        "--summary-output", str(run_dir / "summary.xml"),
        "--statistic-output", str(run_dir / "statistics.xml"),
        "--collision-output", str(run_dir / "collisions.xml"),
        "--log", str(run_dir / "sumo.log"),
        "--remote-port", str(port),
    ]


def simulate(config, cmd, run_dir, lanes, label, meta):
    """Run SUMO and observe it through read-only TraCI.

    Returns the observations; SUMO's exit code is stored in meta["returncode"]
    even when the run fails.
    """
    sim = config["simulation"]
    demand_end = config["demand_begin_s"] + config["demand_period_s"]
    obs = {
        "departed": 0, "arrived": [], "teleports": [], "collisions": [], "emergency_stops": [],
        "tls_missing_steps": 0, "program_mismatch_steps": 0, "halting_mismatch_steps": 0,
        "lane_sum": Counter(), "lane_max": Counter(), "steps": 0, "demand_steps": 0,
    }
    with open(run_dir / "sumo_stdout.txt", "w") as out, open(run_dir / "sumo_stderr.txt", "w") as err, \
            open(run_dir / "queue_timeseries.csv", "w", newline="") as qfile:
        proc = subprocess.Popen(cmd, stdout=out, stderr=err)
        conn = None
        try:
            # proc= makes traci stop retrying as soon as SUMO has exited.
            traci.init(int(cmd[cmd.index("--remote-port") + 1]), label=label, proc=proc)
            conn = traci.getConnection(label)
            obs["sumo_version"] = conn.getVersion()[1]
            obs["tls_ids_at_start"] = sorted(conn.trafficlight.getIDList())
            for j in TLS_IDS:
                conn.trafficlight.subscribe(j, [tc.TL_CURRENT_PROGRAM])
            for lane in lanes:
                conn.lane.subscribe(lane, [tc.LAST_STEP_VEHICLE_HALTING_NUMBER])

            writer = csv.writer(qfile)
            writer.writerow(["time", "total", *TLS_IDS, "NS", "EW"])
            while conn.simulation.getTime() < sim["end_s"]:
                conn.simulationStep()
                t = conn.simulation.getTime() - sim["step_length_s"]  # step just executed
                obs["steps"] += 1

                for vid in conn.simulation.getDepartedIDList():
                    conn.vehicle.subscribe(vid, [tc.VAR_LANE_ID, tc.VAR_SPEED])
                    obs["departed"] += 1
                obs["arrived"].extend(conn.simulation.getArrivedIDList())
                obs["teleports"].extend((t, v) for v in conn.simulation.getStartingTeleportIDList())
                obs["collisions"].extend((t, v) for v in conn.simulation.getCollidingVehiclesIDList())
                obs["emergency_stops"].extend(
                    (t, v) for v in conn.simulation.getEmergencyStoppingVehiclesIDList())

                tls = conn.trafficlight.getAllSubscriptionResults()
                for j in TLS_IDS:
                    if j not in tls:
                        obs["tls_missing_steps"] += 1
                    elif tls[j][tc.TL_CURRENT_PROGRAM] != PROGRAM_ID:
                        obs["program_mismatch_steps"] += 1

                # Stopped vehicles: each vehicle is on one lane, so it is counted once.
                stopped = Counter()
                for r in conn.vehicle.getAllSubscriptionResults().values():
                    if r[tc.VAR_LANE_ID] in lanes and r[tc.VAR_SPEED] < STOPPED_SPEED:
                        stopped[r[tc.VAR_LANE_ID]] += 1
                halting = conn.lane.getAllSubscriptionResults()
                if any(halting[lane][tc.LAST_STEP_VEHICLE_HALTING_NUMBER] != stopped[lane]
                       for lane in lanes):
                    obs["halting_mismatch_steps"] += 1

                in_demand = t < demand_end
                obs["demand_steps"] += in_demand
                per_j, per_g = Counter(), Counter()
                for lane, (j, group) in lanes.items():
                    n = stopped[lane]
                    per_j[j] += n
                    per_g[group] += n
                    if in_demand:
                        obs["lane_sum"][lane] += n
                    obs["lane_max"][lane] = max(obs["lane_max"][lane], n)
                writer.writerow([f"{t:.0f}", sum(per_j.values()), *(per_j[j] for j in TLS_IDS),
                                 per_g["NS"], per_g["EW"]])

            obs["running_at_end"] = conn.vehicle.getIDCount()
            obs["pending_at_end"] = len(conn.simulation.getPendingVehicles())
            obs["end_time"] = conn.simulation.getTime()
            obs["tls_ids_at_end"] = sorted(conn.trafficlight.getIDList())
            obs["programs_at_end"] = {j: conn.trafficlight.getProgram(j) for j in TLS_IDS}
        finally:
            if conn is not None:
                conn.close()
            try:
                proc.wait(timeout=120)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            meta["returncode"] = proc.returncode
    return obs


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------
def mean(values):
    values = list(values)
    return round(sum(values) / len(values), 4) if values else None


def compute_metrics(config, seed, vehicles, route_file, run_dir, obs, lanes, net):
    stats = ET.parse(run_dir / "statistics.xml").getroot()
    st_veh = stats.find("vehicles").attrib
    st_tele = stats.find("teleports").attrib
    st_safe = stats.find("safety").attrib
    trips = [t.attrib for t in ET.parse(run_dir / "tripinfo.xml").getroot().iter("tripinfo")]
    n_collisions = sum(1 for _ in ET.parse(run_dir / "collisions.xml").getroot().iter("collision"))
    log = (run_dir / "sumo.log").read_text(encoding="utf-8", errors="replace").splitlines()
    warnings = [line for line in log if line.startswith("Warning")]
    errors = [line for line in log if line.startswith("Error")]

    demand_end = config["demand_begin_s"] + config["demand_period_s"]
    route_of = {v[1]: v[4] for v in vehicles}
    dirs = {}
    for edge in net.getEdges():
        for conns in edge.getOutgoing().values():
            for c in conns:
                dirs[(edge.getID(), c.getTo().getID())] = c.getDirection()
    movement_counts = Counter(dirs[m] for v in vehicles for m in zip(v[4], v[4][1:]))
    entry_counts = Counter(v[2] for v in vehicles)
    ew = sum(n for node, n in entry_counts.items() if node[0] in "EW")

    inserted, arrived = int(st_veh["inserted"]), len(trips)
    running, waiting = int(st_veh["running"]), int(st_veh["waiting"])
    wrong_exit = sorted(t["id"] for t in trips
                        if t["arrivalLane"].rsplit("_", 1)[0] != route_of[t["id"]][-1])
    vaporized = sorted(t["id"] for t in trips if t.get("vaporized"))

    demand_steps = obs["demand_steps"]
    lane_mean = {lane: round(obs["lane_sum"][lane] / demand_steps, 4) for lane in lanes}
    rows = list(csv.DictReader(open(run_dir / "queue_timeseries.csv")))
    demand_rows = [r for r in rows if float(r["time"]) < demand_end]

    def series_stats(key):
        return {"mean_demand_period": mean(int(r[key]) for r in demand_rows),
                "max_horizon": max(int(r[key]) for r in rows)}

    rate = config["total_rate_veh_per_hour"]
    return {
        "scenario": config["name"],
        "seed": seed,
        "demand": {
            "rate_veh_per_hour": rate,
            "demand_period_s": config["demand_period_s"],
            "expected_vehicles": rate * config["demand_period_s"] / 3600.0,
            "generated_vehicles": len(vehicles),
            "entry_counts": dict(sorted(entry_counts.items())),
            "east_west_entry_share": round(ew / len(vehicles), 4) if vehicles else None,
            "route_movements": dict(sorted(movement_counts.items())),
            "route_file_sha256": sha256_bytes(route_file.read_bytes()),
        },
        "throughput": {
            "loaded": int(st_veh["loaded"]),
            "inserted": inserted,
            "arrived": arrived,
            "running_at_end": running,
            "waiting_for_insertion_at_end": waiting,
            "unexpected_removals": inserted - arrived - running,
            "vaporized": len(vaporized),
            "wrong_exit_edge": len(wrong_exit),
            "arrived_in_demand_period": sum(float(t["arrival"]) < demand_end for t in trips),
            "completed_trips_per_hour_demand_period": round(
                sum(float(t["arrival"]) < demand_end for t in trips) * 3600.0 / config["demand_period_s"], 2),
            "traci_departed": obs["departed"],
            "traci_arrived": len(obs["arrived"]),
        },
        "travel": {
            "mean_duration_s": mean(float(t["duration"]) for t in trips),
            "mean_waiting_time_s": mean(float(t["waitingTime"]) for t in trips),
            "mean_time_loss_s": mean(float(t["timeLoss"]) for t in trips),
            "mean_depart_delay_s": mean(float(t["departDelay"]) for t in trips),
            "mean_speed_m_s": mean(float(t["routeLength"]) / float(t["duration"])
                                   for t in trips if float(t["duration"]) > 0),
            "max_duration_s": max((float(t["duration"]) for t in trips), default=None),
        },
        "queues_stopped_vehicles": {
            "definition": "vehicles with speed < 0.1 m/s on regular incoming lanes of J1-J4, "
                          "counted once per 1 s step; mean over the demand period, max over the horizon",
            "network": series_stats("total"),
            "per_intersection": {j: series_stats(j) for j in TLS_IDS},
            "per_approach_group": {g: series_stats(g) for g in ("NS", "EW")},
            "per_lane_mean_demand_period": lane_mean,
            "per_lane_max_horizon": {lane: obs["lane_max"][lane] for lane in lanes},
            "lanes_measured": list(lanes),
            "halting_number_mismatch_steps": obs["halting_mismatch_steps"],
        },
        "safety": {
            "collisions_statistics": int(st_safe["collisions"]),
            "collisions_output": n_collisions,
            "colliding_vehicles_traci": len(obs["collisions"]),
            "emergency_braking_statistics": int(st_safe["emergencyBraking"]),
            "emergency_braking_log": sum("emergency braking" in w.lower() for w in warnings),
            "emergency_stops_statistics": int(st_safe["emergencyStops"]),
            "teleports_statistics": int(st_tele["total"]),
            "teleports_jam": int(st_tele.get("jam", 0)),
            "teleports_yield": int(st_tele.get("yield", 0)),
            "teleports_wrong_lane": int(st_tele.get("wrongLane", 0)),
            "teleports_traci": len(obs["teleports"]),
            "warnings": len(warnings),
            "errors": len(errors),
            "warning_categories": dict(sorted(Counter(warning_category(w) for w in warnings).items())),
        },
        "signals": {
            "tls_ids_at_start": obs["tls_ids_at_start"],
            "tls_ids_at_end": obs["tls_ids_at_end"],
            "programs_at_end": obs["programs_at_end"],
            "tls_missing_steps": obs["tls_missing_steps"],
            "program_mismatch_steps": obs["program_mismatch_steps"],
        },
        "run": {
            "steps": obs["steps"],
            "end_time_s": obs["end_time"],
            "sumo_version": obs["sumo_version"],
        },
        "normalized_output_sha256": {name: normalized_hash(run_dir / name) for name in HASHED_OUTPUTS},
    }


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
def write_json(path, data):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
        fh.write("\n")


def run_scenario(name, seed=None, run_id=None):
    config = gr.load_scenario(name)
    seed = config["seed"] if seed is None else seed
    run_dir = run_dir_for(name, seed, run_id)
    prepare_run_dir(run_dir)

    started = time.time()
    meta = {
        "scenario": name, "seed": seed, "run_id": run_id, "status": "failed",
        "started_unix": round(started, 3), "python": sys.version.split()[0],
        "platform": platform.platform(), "sumo_home": os.environ.get("SUMO_HOME"),
        "scenario_config": config,
    }
    try:
        route_file, vehicles = gr.generate(name, seed)
        net = sumolib.net.readNet(str(NET_FILE))
        lanes = queue_lanes(net)
        port = sumolib.miscutils.getFreeSocketPort()
        cmd = sumo_command(config, seed, route_file, run_dir, port)
        meta.update({
            "command": cmd,
            "route_file": route_file.relative_to(PROJECT_ROOT).as_posix(),
            "input_sha256": {p.relative_to(PROJECT_ROOT).as_posix(): sha256_bytes(p.read_bytes())
                             for p in (NET_FILE, TLS_FILE, SUMO_CFG, route_file,
                                       gr.SCENARIO_DIR / f"{name}.json")},
        })
        print(f"[{name} seed={seed}{' ' + run_id if run_id else ''}] {len(vehicles)} vehicles, "
              f"running SUMO ...", flush=True)
        obs = simulate(config, cmd, run_dir, lanes, f"{name}_{seed}_{run_id}", meta)
        returncode = meta["returncode"]
        meta["sumo_version"] = obs["sumo_version"]
        missing = [f for f in OUTPUT_FILES if not (run_dir / f).is_file()]
        if missing:
            raise RuntimeError(f"missing SUMO outputs: {missing}")
        metrics = compute_metrics(config, seed, vehicles, route_file, run_dir, obs, lanes, net)
        write_json(run_dir / "metrics.json", metrics)
        ok = returncode == 0 and metrics["safety"]["errors"] == 0
        meta["status"] = "success" if ok else "failed"
        if not ok:
            meta["failure"] = f"returncode={returncode}, SUMO errors={metrics['safety']['errors']}"
    except Exception as exc:  # keep evidence of any failure
        meta["failure"] = f"{type(exc).__name__}: {exc}"
        meta["traceback"] = traceback.format_exc()
        metrics = None
    meta["wall_time_s"] = round(time.time() - started, 2)
    write_json(run_dir / "run_metadata.json", meta)

    if metrics is None or meta["status"] != "success":
        print(f"  FAILED: {meta.get('failure')} (evidence in {run_dir.relative_to(PROJECT_ROOT)})",
              file=sys.stderr)
        return 1
    th, tr, q, sf = (metrics["throughput"], metrics["travel"],
                     metrics["queues_stopped_vehicles"]["network"], metrics["safety"])
    print(f"  inserted={th['inserted']} arrived={th['arrived']} running={th['running_at_end']} "
          f"waiting={th['waiting_for_insertion_at_end']} | duration={tr['mean_duration_s']} s "
          f"wait={tr['mean_waiting_time_s']} s | stopped mean={q['mean_demand_period']} "
          f"max={q['max_horizon']} | collisions={sf['collisions_statistics']} "
          f"teleports={sf['teleports_statistics']} warnings={sf['warnings']} "
          f"({meta['wall_time_s']} s) -> {run_dir.relative_to(PROJECT_ROOT)}")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Run UT-01 demand scenarios in SUMO.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--scenario", choices=gr.SCENARIOS)
    group.add_argument("--all", action="store_true")
    parser.add_argument("--seed", type=int, help="route and SUMO seed (default: scenario JSON)")
    parser.add_argument("--run-id", help="suffix for a separate output directory, e.g. 'repeat'")
    args = parser.parse_args()
    if args.run_id and not re.fullmatch(r"[A-Za-z0-9-]+", args.run_id):
        parser.error("--run-id may contain only letters, digits and '-'")

    names = gr.SCENARIOS if args.all else [args.scenario]
    failures = [n for n in names if run_scenario(n, args.seed, args.run_id) != 0]
    if failures:
        print(f"FAILED scenarios: {failures}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
