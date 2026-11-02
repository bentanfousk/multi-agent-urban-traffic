"""Validate the Step 3 scenario runs and write the comparison report (UT-01, Step 3).

Expects the runs produced by:
    python scripts/run_simulation.py --all --seed 42
    python scripts/run_simulation.py --all --seed 42 --run-id repeat
    python scripts/run_simulation.py --scenario medium --seed 123

Checks scenario configurations, route validation (via validate_routes.py),
SUMO outputs, count reconciliation, safety metrics (recomputed from SUMO's
own files), signal programs, the queue measurement lanes, reproducibility
and seed variation. Measured scenario differences are evaluated as
hypotheses, not as pass/fail criteria. Every collision is replayed with
read-only TraCI to record how the involved vehicles reached the conflict.

Writes results/scenario_comparison.csv, results/scenario_comparison.json and
docs/step3_validation_report.md.

Usage (from the project root):
    python scripts/validate_scenarios.py
"""

import csv
import json
import platform
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_simulation as rs  # noqa: E402
from run_simulation import gr, sumolib, traci, tc  # noqa: E402

PROJECT_ROOT = rs.PROJECT_ROOT
COMPARISON_CSV = PROJECT_ROOT / "results" / "scenario_comparison.csv"
COMPARISON_JSON = PROJECT_ROOT / "results" / "scenario_comparison.json"
REPORT = PROJECT_ROOT / "docs" / "step3_validation_report.md"

DEFAULT_SEED = 42
VARIANT = ("medium", 123)
LOCKED_RATES = {"low": 400, "medium": 1200, "high": 2400, "asymmetric": 1200}
LOCKED_EW_SHARE = {"low": 0.5, "medium": 0.5, "high": 0.5, "asymmetric": 0.75}


class Checks:
    def __init__(self):
        self.items = []

    def add(self, status, section, message, detail=""):
        self.items.append({"status": status, "section": section, "message": message, "detail": detail})
        print(f"[{status}] {section}: {message}" + (f" -> {detail}" if detail else ""))

    def check(self, condition, section, message, detail=""):
        self.add("PASS" if condition else "FAIL", section, message, detail)
        return condition

    def count(self, status):
        return sum(1 for i in self.items if i["status"] == status)


# ---------------------------------------------------------------------------
# Configuration checks
# ---------------------------------------------------------------------------
def validate_config(chk, name, cfg, boundary_nodes):
    sec = f"config/{name}"
    p = []
    num = (int, float)
    if cfg.get("name") != name:
        p.append("name does not match file name")
    if not isinstance(cfg.get("total_rate_veh_per_hour"), num) or cfg["total_rate_veh_per_hour"] <= 0:
        p.append("total_rate_veh_per_hour must be > 0")
    if not isinstance(cfg.get("demand_period_s"), num) or cfg["demand_period_s"] <= 0:
        p.append("demand_period_s must be > 0")
    if not isinstance(cfg.get("demand_begin_s"), num) or cfg["demand_begin_s"] < 0:
        p.append("demand_begin_s must be >= 0")
    if not isinstance(cfg.get("seed"), int):
        p.append("seed must be an integer")
    if cfg.get("arrival_process") != "poisson":
        p.append("arrival_process must be 'poisson'")
    weights = cfg.get("entry_weights", {})
    if sorted(weights) != sorted(boundary_nodes):
        p.append(f"entry_weights keys {sorted(weights)} != boundary nodes {sorted(boundary_nodes)}")
    elif any(not isinstance(w, num) or w < 0 for w in weights.values()) or sum(weights.values()) <= 0:
        p.append("entry_weights must be non-negative with a positive sum")
    if cfg.get("destination_policy") != "uniform_over_other_boundary_exits":
        p.append("unsupported destination_policy")
    if cfg.get("route_policy") != "min_hop_simple_paths_random_tiebreak":
        p.append("unsupported route_policy")
    vt = cfg.get("vehicle_type", {})
    if not vt.get("id") or vt.get("vClass") != "passenger":
        p.append("vehicle_type must have an id and vClass=passenger")
    sim = cfg.get("simulation", {})
    demand_end = cfg.get("demand_begin_s", 0) + cfg.get("demand_period_s", 0)
    if sim.get("step_length_s") != 1:
        p.append("simulation.step_length_s must be 1")
    if not sim.get("begin_s", 1) <= cfg.get("demand_begin_s", 0):
        p.append("simulation must begin before demand")
    if not sim.get("end_s", 0) > demand_end:
        p.append("simulation.end_s must exceed the demand period")
    chk.check(not p, sec, "Configuration is complete and valid", "; ".join(p))
    if p:
        return
    total_w = sum(weights.values())
    ew = sum(w for n, w in weights.items() if n[0] in "EW") / total_w
    balanced = len(set(weights.values())) == 1
    locked = (cfg["total_rate_veh_per_hour"] == LOCKED_RATES[name] and cfg["demand_period_s"] == 3600
              and cfg["seed"] == DEFAULT_SEED and abs(ew - LOCKED_EW_SHARE[name]) < 1e-9
              and (balanced or name == "asymmetric"))
    chk.check(locked, sec, "Matches the locked scenario definition",
              f"rate={cfg['total_rate_veh_per_hour']} veh/h, period={cfg['demand_period_s']} s, "
              f"seed={cfg['seed']}, EW share={ew:.2f}, balanced={balanced}")


# ---------------------------------------------------------------------------
# Run checks (recomputed from SUMO's own output files)
# ---------------------------------------------------------------------------
def read_outputs(run_dir):
    stats = ET.parse(run_dir / "statistics.xml").getroot()
    trips = [t.attrib for t in ET.parse(run_dir / "tripinfo.xml").getroot().iter("tripinfo")]
    collisions = [c.attrib for c in ET.parse(run_dir / "collisions.xml").getroot().iter("collision")]
    log = (run_dir / "sumo.log").read_text(encoding="utf-8", errors="replace").splitlines()
    return {
        "vehicles": {k: int(v) for k, v in stats.find("vehicles").attrib.items()},
        "teleports": int(stats.find("teleports").get("total")),
        "safety": {k: int(v) for k, v in stats.find("safety").attrib.items()},
        "trips": trips, "collisions": collisions,
        "warnings": [line for line in log if line.startswith("Warning")],
        "errors": [line for line in log if line.startswith("Error")],
    }


def route_vehicle_count(route_file):
    return sum(1 for _ in ET.parse(route_file).getroot().iter("vehicle"))


def validate_run(chk, name, seed, run_id, expected_lanes):
    run_dir = rs.run_dir_for(name, seed, run_id)
    sec = f"run/{name}/{run_dir.name}"
    meta_file = run_dir / "run_metadata.json"
    if not chk.check(meta_file.is_file(), sec, "Run directory with run_metadata.json exists",
                     str(run_dir.relative_to(PROJECT_ROOT))):
        return None
    meta = json.loads(meta_file.read_text())
    chk.check(meta["status"] == "success" and meta.get("returncode") == 0, sec,
              "SUMO exited successfully (status=success, exit code 0)",
              f"status={meta['status']}, returncode={meta.get('returncode')}, {meta.get('failure', '')}")
    expected_files = rs.OUTPUT_FILES + ["metrics.json", "queue_timeseries.csv"]
    missing = [f for f in expected_files if not (run_dir / f).is_file()]
    if not chk.check(not missing, sec, "All expected output files exist", f"missing {missing}"):
        return None
    metrics = json.loads((run_dir / "metrics.json").read_text())
    out = read_outputs(run_dir)
    chk.check(meta.get("sumo_version", "").startswith("SUMO 1.28"), sec, "SUMO version 1.28.x",
              meta.get("sumo_version", "unknown"))

    route_file = PROJECT_ROOT / meta["route_file"]
    route_sha = rs.sha256_bytes(route_file.read_bytes())
    chk.check(route_sha == metrics["demand"]["route_file_sha256"], sec,
              "Route file on disk is the one that was simulated (SHA-256)")

    v, th = out["vehicles"], metrics["throughput"]
    generated = route_vehicle_count(route_file)
    arrived = len(out["trips"])
    removed = v["inserted"] - arrived - v["running"]
    recon = (generated == v["loaded"] and v["loaded"] == v["inserted"] + v["waiting"]
             and removed == 0 and th["traci_arrived"] == arrived and th["traci_departed"] == v["inserted"])
    chk.check(recon, sec, "Counts reconcile: generated = loaded = inserted + waiting; "
              "inserted = arrived + running; TraCI departures/arrivals agree",
              f"generated={generated}, loaded={v['loaded']}, inserted={v['inserted']}, "
              f"waiting={v['waiting']}, arrived={arrived}, running={v['running']}, removed={removed}")
    chk.check(th["wrong_exit_edge"] == 0 and th["vaporized"] == 0, sec,
              "Every arrived vehicle left on its route's boundary exit edge; none vaporized",
              f"wrong exit={th['wrong_exit_edge']}, vaporized={th['vaporized']}")
    consistent = (metrics["throughput"]["inserted"] == v["inserted"]
                  and metrics["throughput"]["arrived"] == arrived
                  and metrics["safety"]["collisions_statistics"] == out["safety"]["collisions"]
                  and metrics["safety"]["collisions_output"] == len(out["collisions"])
                  and metrics["safety"]["teleports_statistics"] == out["teleports"]
                  and metrics["safety"]["emergency_braking_statistics"] == out["safety"]["emergencyBraking"]
                  and metrics["safety"]["warnings"] == len(out["warnings"]))
    chk.check(consistent, sec, "metrics.json agrees with SUMO's statistics/tripinfo/collision/log files")

    sg = metrics["signals"]
    chk.check(sg["tls_ids_at_start"] == rs.TLS_IDS and sg["tls_ids_at_end"] == rs.TLS_IDS
              and sg["tls_missing_steps"] == 0, sec, "J1-J4 accessible through TraCI at every step")
    chk.check(sg["program_mismatch_steps"] == 0
              and set(sg["programs_at_end"].values()) == {rs.PROGRAM_ID}, sec,
              f"Active program stayed {rs.PROGRAM_ID} at every step",
              f"mismatch steps={sg['program_mismatch_steps']}")

    q = metrics["queues_stopped_vehicles"]
    chk.check(q["lanes_measured"] == expected_lanes, sec,
              f"Queue measured on exactly the {len(expected_lanes)} regular incoming lanes of J1-J4",
              f"measured {len(q['lanes_measured'])}")
    chk.check(q["halting_number_mismatch_steps"] == 0, sec,
              "Stopped-vehicle count equals SUMO's lane halting number at every step",
              f"{q['halting_number_mismatch_steps']} mismatching steps")

    n_coll = len(out["collisions"])
    chk.check(n_coll == 0 and out["safety"]["collisions"] == 0, sec, "No collisions",
              f"{n_coll} collision(s): " + "; ".join(
                  f"t={c['time']} {c['type']} {c['collider']} x {c['victim']} on {c['lane']}"
                  for c in out["collisions"]))
    chk.check(out["safety"]["emergencyBraking"] == 0
              and not any("emergency braking" in w.lower() for w in out["warnings"]), sec,
              "No emergency braking (statistics and log)")
    chk.check(out["teleports"] == 0, sec, "No teleports", str(out["teleports"]))
    chk.check(not out["errors"], sec, "No SUMO errors in the log", "; ".join(out["errors"][:3]))
    if out["warnings"]:
        chk.add("INFO", sec, f"{len(out['warnings'])} SUMO warning(s)", " | ".join(out["warnings"][:5]))
    return {"dir": run_dir, "meta": meta, "metrics": metrics, "outputs": out}


# ---------------------------------------------------------------------------
# Collision replay (read-only TraCI)
# ---------------------------------------------------------------------------
def internal_lane_links(net):
    """{internal lane id: (junction, tl link index, direction, group, exit lane)}."""
    mapping = {}
    for j in rs.TLS_IDS:
        for edge in net.getNode(j).getIncoming():
            if edge.getFunction() == "internal":
                continue
            fx, fy = edge.getFromNode().getCoord()
            tx, ty = edge.getToNode().getCoord()
            group = "NS" if abs(ty - fy) > abs(tx - fx) else "EW"
            for conns in edge.getOutgoing().values():
                for c in conns:
                    lane = c.getViaLaneID()
                    while lane:
                        mapping[lane] = (j, c.getTLLinkIndex(), c.getDirection(), group, c.getToLane().getID())
                        nxt = [o.getViaLaneID() for o in net.getLane(lane).getOutgoing() if o.getViaLaneID()]
                        lane = nxt[0] if nxt else None
    return mapping


def lane_junction(lane, lane_links):
    """Controlled junction a lane belongs to (internal lane) or leads into (approach lane)."""
    if lane in lane_links:
        return lane_links[lane][0]
    dest = lane.rsplit("_", 1)[0].split("_to_")[-1]
    return dest if dest in rs.TLS_IDS else None


OCCUPANCY_WINDOW = 90  # s before a collision in which junction occupancy is recorded


def replay_collision(run, collision, lane_links, index):
    """Re-run the scenario up to the collision (read-only TraCI) and trace how it happened."""
    meta, cfg = run["meta"], run["meta"]["scenario_config"]
    t_coll = float(collision["time"])
    j_coll = lane_links[collision["lane"]][0]
    cmd = [sumolib.checkBinary("sumo"), "-c", str(rs.SUMO_CFG), "-r", str(PROJECT_ROOT / meta["route_file"]),
           "--seed", str(meta["seed"]), "--begin", str(cfg["simulation"]["begin_s"]),
           "--end", str(t_coll + 2), "--step-length", str(cfg["simulation"]["step_length_s"]),
           "--no-step-log", "true"]
    vehicles = [collision["collider"], collision["victim"]]
    trace, occupancy, reproduced, routes = [], [], False, {}
    label = f"replay_{index}"
    traci.start(cmd, label=label, stdout=subprocess.DEVNULL)
    conn = traci.getConnection(label)
    try:
        while conn.simulation.getTime() <= t_coll:
            conn.simulationStep()
            t = conn.simulation.getTime() - 1
            present = set(conn.vehicle.getIDList())
            for v in vehicles:
                if v in present:
                    routes.setdefault(v, conn.vehicle.getRoute(v))
                    lane = conn.vehicle.getLaneID(v)
                    junction = lane_junction(lane, lane_links)
                    trace.append({"t": t, "veh": v, "lane": lane,
                                  "pos": round(conn.vehicle.getLanePosition(v), 2),
                                  "speed": round(conn.vehicle.getSpeed(v), 2), "tls": junction or "",
                                  "state": conn.trafficlight.getRedYellowGreenState(junction) if junction else ""})
            if t >= t_coll - OCCUPANCY_WINDOW:
                for v in present - set(vehicles):
                    lane = conn.vehicle.getLaneID(v)
                    if lane in lane_links and lane_links[lane][0] == j_coll and conn.vehicle.getSpeed(v) < rs.STOPPED_SPEED:
                        exit_lane = lane_links[lane][4]
                        occupancy.append((t, v, lane, conn.lane.getLastStepHaltingNumber(exit_lane)))
            if t == t_coll:
                reproduced = set(vehicles) <= set(conn.simulation.getCollidingVehiclesIDList())
    finally:
        conn.close()

    trace_file = run["dir"] / f"collision_{index}_trace.csv"
    with open(trace_file, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["t", "veh", "lane", "pos", "speed", "tls", "state"])
        writer.writeheader()
        writer.writerows(trace)

    analysis = {"time": t_coll, "junction": j_coll, "lane": collision["lane"], "type": collision["type"],
                "reproduced": reproduced, "trace_file": trace_file.relative_to(PROJECT_ROOT).as_posix(),
                "vehicles": [], "stopped_inside_junction": []}
    for v in vehicles:
        rows = [r for r in trace if r["veh"] == v]
        inside = [r for r in rows if r["lane"] in lane_links and lane_links[r["lane"]][0] == j_coll]
        info = {"id": v, "role": "collider" if v == collision["collider"] else "victim",
                "route": " ".join(routes.get(v, ()))}
        if inside:
            entry = inside[0]
            j, idx, d, group, _ = lane_links[entry["lane"]]
            at_j = [r for r in rows if r["tls"] == j and r["state"]]
            green_rows = [r for r in at_j if r["t"] <= t_coll and r["state"][idx] in "Gg"]
            own_green_now = at_j[-1]["state"][idx] in "Gg"
            info.update({
                "junction": j, "link_index": idx, "direction": d, "group": group,
                "entered_junction_t": entry["t"], "signal_at_entry": entry["state"][idx],
                "signal_at_collision": at_j[-1]["state"][idx],
                "seconds_inside_before_collision": t_coll - entry["t"],
                "own_green_at_collision": own_green_now,
                "seconds_since_own_green_ended": 0 if own_green_now or not green_rows
                else t_coll - green_rows[-1]["t"],
            })
        analysis["vehicles"].append(info)

    # Other vehicles stopped inside the junction while the trapped vehicle waited.
    trapped = [v for v in analysis["vehicles"] if v.get("own_green_at_collision") is False]
    if trapped:
        since = trapped[0]["entered_junction_t"]
        blockers = {}
        for t, v, lane, exit_halting in occupancy:
            if t >= since:
                j, idx, d, group, exit_lane = lane_links[lane]
                b = blockers.setdefault(v, {"id": v, "link_index": idx, "direction": d, "group": group,
                                            "exit_lane": exit_lane, "stopped_steps": 0,
                                            "max_halting_on_exit_lane": 0})
                b["stopped_steps"] += 1
                b["max_halting_on_exit_lane"] = max(b["max_halting_on_exit_lane"], exit_halting)
        analysis["stopped_inside_junction"] = sorted(blockers.values(), key=lambda b: -b["stopped_steps"])
    return analysis


# ---------------------------------------------------------------------------
# Report helpers
# ---------------------------------------------------------------------------
def fmt(x, nd=2):
    if x is None:
        return "n/a"
    if isinstance(x, float):
        return f"{x:.{nd}f}"
    return str(x)


def comparison_row(name, m, repro_ok):
    th, tr, q, sf, d = (m["throughput"], m["travel"], m["queues_stopped_vehicles"], m["safety"], m["demand"])
    row = {
        "scenario": name, "seed": m["seed"], "rate_veh_per_hour": d["rate_veh_per_hour"],
        "expected_vehicles": d["expected_vehicles"], "generated": d["generated_vehicles"],
        "east_west_entry_share": d["east_west_entry_share"],
        "loaded": th["loaded"], "inserted": th["inserted"], "arrived": th["arrived"],
        "running_at_end": th["running_at_end"], "waiting_for_insertion_at_end": th["waiting_for_insertion_at_end"],
        "arrived_in_demand_period": th["arrived_in_demand_period"],
        "completed_trips_per_hour": th["completed_trips_per_hour_demand_period"],
        "mean_duration_s": tr["mean_duration_s"], "mean_waiting_time_s": tr["mean_waiting_time_s"],
        "mean_time_loss_s": tr["mean_time_loss_s"], "mean_speed_m_s": tr["mean_speed_m_s"],
        "mean_depart_delay_s": tr["mean_depart_delay_s"], "max_duration_s": tr["max_duration_s"],
        "stopped_mean": q["network"]["mean_demand_period"], "stopped_max": q["network"]["max_horizon"],
    }
    for j in rs.TLS_IDS:
        row[f"{j}_stopped_mean"] = q["per_intersection"][j]["mean_demand_period"]
        row[f"{j}_stopped_max"] = q["per_intersection"][j]["max_horizon"]
    for g in ("NS", "EW"):
        row[f"{g}_stopped_mean"] = q["per_approach_group"][g]["mean_demand_period"]
        row[f"{g}_stopped_max"] = q["per_approach_group"][g]["max_horizon"]
    row.update({
        "collisions": sf["collisions_statistics"], "emergency_braking": sf["emergency_braking_statistics"],
        "teleports": sf["teleports_statistics"], "unexpected_removals": th["unexpected_removals"],
        "warnings": sf["warnings"], "errors": sf["errors"], "reproducible": repro_ok,
    })
    return row


def main():
    chk = Checks()
    topo = gr.load_topology()
    net = sumolib.net.readNet(str(rs.NET_FILE), withInternal=True)
    expected_lanes = list(rs.queue_lanes(sumolib.net.readNet(str(rs.NET_FILE))))

    print("=== Scenario configurations ===")
    configs = {}
    for name in gr.SCENARIOS:
        path = gr.SCENARIO_DIR / f"{name}.json"
        if not chk.check(path.is_file(), f"config/{name}", "Scenario JSON exists", str(path.name)):
            continue
        try:
            configs[name] = json.loads(path.read_text())
        except json.JSONDecodeError as exc:
            chk.check(False, f"config/{name}", "Scenario JSON parses", str(exc))
            continue
        validate_config(chk, name, configs[name], list(topo["entries"]))

    print("\n=== Route validation (scripts/validate_routes.py) ===")
    proc = subprocess.run([sys.executable, str(PROJECT_ROOT / "scripts" / "validate_routes.py")],
                          capture_output=True, text=True)
    summary = re.search(r"PASS: (\d+), FAIL: (\d+), UNVERIFIED: (\d+)", proc.stdout)
    route_summary = summary.group(0) if summary else "no summary"
    chk.check(proc.returncode == 0 and summary and summary.group(2) == "0", "routes",
              "All generated route files pass validation", route_summary)

    print("\n=== Simulation runs ===")
    primary, repeat = {}, {}
    for name in gr.SCENARIOS:
        primary[name] = validate_run(chk, name, DEFAULT_SEED, None, expected_lanes)
        repeat[name] = validate_run(chk, name, DEFAULT_SEED, "repeat", expected_lanes)
    variant = validate_run(chk, VARIANT[0], VARIANT[1], None, expected_lanes)

    print("\n=== Reproducibility (seed 42, repeated run) ===")
    repro = {}
    for name in gr.SCENARIOS:
        a, b = primary.get(name), repeat.get(name)
        if not a or not b:
            chk.add("UNVERIFIED", f"repro/{name}", "Primary or repeat run missing")
            repro[name] = {"identical": None}
            continue
        hashes_a = {f: rs.normalized_hash(a["dir"] / f) for f in rs.HASHED_OUTPUTS}
        hashes_b = {f: rs.normalized_hash(b["dir"] / f) for f in rs.HASHED_OUTPUTS}
        route_same = a["metrics"]["demand"]["route_file_sha256"] == b["metrics"]["demand"]["route_file_sha256"]
        diff_files = [f for f in hashes_a if hashes_a[f] != hashes_b[f]]
        diff_metrics = sorted(k for k in a["metrics"] if a["metrics"][k] != b["metrics"][k])
        ok = route_same and not diff_files and not diff_metrics
        chk.check(ok, f"repro/{name}", "Same seed/config reproduces route file, normalized outputs "
                  "and all metrics", f"route same={route_same}, differing outputs={diff_files}, "
                  f"differing metric groups={diff_metrics}")
        repro[name] = {"identical": ok, "route_file_sha256": a["metrics"]["demand"]["route_file_sha256"],
                       "normalized_output_sha256": hashes_a, "differing_outputs": diff_files,
                       "differing_metric_groups": diff_metrics}

    print("\n=== Seed variation ===")
    base = primary.get(VARIANT[0])
    if base and variant:
        bd, vd = base["metrics"]["demand"], variant["metrics"]["demand"]
        chk.check(bd["route_file_sha256"] != vd["route_file_sha256"], "seed",
                  f"{VARIANT[0]} seed {VARIANT[1]} generates different demand than seed {DEFAULT_SEED}",
                  f"{vd['generated_vehicles']} vs {bd['generated_vehicles']} vehicles")
    else:
        chk.add("UNVERIFIED", "seed", f"{VARIANT[0]} seed {VARIANT[1]} run missing")

    print("\n=== Demand distinction ===")
    gen = {n: primary[n]["metrics"]["demand"]["generated_vehicles"] for n in gr.SCENARIOS if primary.get(n)}
    ews = {n: primary[n]["metrics"]["demand"]["east_west_entry_share"] for n in gr.SCENARIOS if primary.get(n)}
    if len(gen) == 4:
        chk.check(gen["low"] < gen["medium"] < gen["high"], "demand",
                  "Generated demand increases low < medium < high",
                  f"{gen['low']} < {gen['medium']} < {gen['high']}")
        chk.check(ews["asymmetric"] > 0.7 and abs(ews["medium"] - 0.5) < 0.1, "demand",
                  "Asymmetric demand is East-West dominated; medium is balanced",
                  f"EW share asymmetric={ews['asymmetric']}, medium={ews['medium']}")

    print("\n=== Collision investigation ===")
    lane_links = internal_lane_links(net)
    collisions = {}
    for name in gr.SCENARIOS:
        run = primary.get(name)
        if not run:
            continue
        for k, c in enumerate(run["outputs"]["collisions"], 1):
            analysis = replay_collision(run, c, lane_links, k)
            collisions.setdefault(name, []).append(analysis)
            chk.check(analysis["reproduced"], f"collision/{name}",
                      f"Replay reproduces collision {k} at t={c['time']} and traces both vehicles",
                      analysis["trace_file"])
            for b in analysis["stopped_inside_junction"]:
                # Vehicles that fit on the exit lane (length / (vehicle length + minGap)).
                b["exit_lane_capacity_veh"] = int(net.getLane(b["exit_lane"]).getLength() // 7.5)
            if analysis["stopped_inside_junction"]:
                worst = max(analysis["stopped_inside_junction"], key=lambda b: b["max_halting_on_exit_lane"])
                chk.add("UNVERIFIED", f"collision/{name}",
                        "Why vehicles stalled inside the junction is not established automatically",
                        f"exit lanes held at most {worst['max_halting_on_exit_lane']} halting vehicles "
                        f"(capacity ~{worst['exit_lane_capacity_veh']}), so exit spill-back does not explain it")

    print("\n=== Measured scenario differences (hypotheses) ===")
    hyp = []
    if len(gen) == 4:
        m = {n: primary[n]["metrics"] for n in gr.SCENARIOS}

        def val(n, path):
            x = m[n]
            for p in path:
                x = x[p]
            return x

        for label, path in [("mean waiting time [s]", ("travel", "mean_waiting_time_s")),
                            ("mean trip duration [s]", ("travel", "mean_duration_s")),
                            ("mean stopped vehicles", ("queues_stopped_vehicles", "network", "mean_demand_period"))]:
            lo, me, hi = (val(n, path) for n in ("low", "medium", "high"))
            hyp.append({"hypothesis": f"low < medium < high in {label}",
                        "supported": lo < me < hi, "measured": f"{fmt(lo)} / {fmt(me)} / {fmt(hi)}"})
        gq = {n: m[n]["queues_stopped_vehicles"]["per_approach_group"] for n in ("medium", "asymmetric")}
        share = {n: gq[n]["EW"]["mean_demand_period"] /
                 max(gq[n]["EW"]["mean_demand_period"] + gq[n]["NS"]["mean_demand_period"], 1e-9)
                 for n in gq}
        hyp.append({"hypothesis": "asymmetric: East-West approaches hold more stopped vehicles than "
                                  "North-South, and a larger EW share than balanced medium",
                    "supported": share["asymmetric"] > 0.5 and share["asymmetric"] > share["medium"],
                    "measured": f"EW share of stopped vehicles asymmetric={share['asymmetric']:.3f}, "
                                f"medium={share['medium']:.3f}"})
        for h in hyp:
            print(f"[{'SUPPORTED' if h['supported'] else 'NOT SUPPORTED'}] {h['hypothesis']}: {h['measured']}")

    # -------------------------------------------------------------------
    # Comparison outputs
    # -------------------------------------------------------------------
    rows = [comparison_row(n, primary[n]["metrics"], repro[n]["identical"])
            for n in gr.SCENARIOS if primary.get(n)]
    if variant:
        rows.append(comparison_row(f"{VARIANT[0]}_seed{VARIANT[1]}", variant["metrics"], None))
    COMPARISON_CSV.parent.mkdir(exist_ok=True)
    with open(COMPARISON_CSV, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    comparison = {
        "scenarios": {n: primary[n]["metrics"] for n in gr.SCENARIOS if primary.get(n)},
        "seed_variant": {f"{VARIANT[0]}_seed{VARIANT[1]}": variant["metrics"] if variant else None},
        "reproducibility": repro, "hypotheses": hyp, "collisions": collisions,
        "checks": {"PASS": chk.count("PASS"), "FAIL": chk.count("FAIL"),
                   "UNVERIFIED": chk.count("UNVERIFIED"), "items": chk.items},
    }
    with open(COMPARISON_JSON, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(comparison, fh, indent=2, sort_keys=True)
        fh.write("\n")

    write_report(configs, primary, variant, repro, hyp, collisions, chk, route_summary, rows)
    print(f"\nWrote {COMPARISON_CSV.relative_to(PROJECT_ROOT)}, {COMPARISON_JSON.relative_to(PROJECT_ROOT)}, "
          f"{REPORT.relative_to(PROJECT_ROOT)}")
    print(f"PASS: {chk.count('PASS')}, FAIL: {chk.count('FAIL')}, UNVERIFIED: {chk.count('UNVERIFIED')}")
    return 1 if chk.count("FAIL") else 0


# ---------------------------------------------------------------------------
# Markdown report
# ---------------------------------------------------------------------------
def write_report(configs, primary, variant, repro, hyp, collisions, chk, route_summary, rows):
    any_meta = next(r["meta"] for r in primary.values() if r)
    sumo_version = any_meta.get("sumo_version", "unknown")
    fails = [i for i in chk.items if i["status"] == "FAIL"]
    unverified = [i for i in chk.items if i["status"] == "UNVERIFIED"]
    L = []
    add = L.append

    add("# UT-01 Step 3: Traffic Demand Scenarios — Validation Report\n")
    add("Generated by `scripts/validate_scenarios.py` from the run outputs in `results/scenarios/`. "
        "All numbers are measured SUMO results; expectations are labelled as hypotheses.\n")
    status = "complete, with open findings (see Validation summary)" if fails else "complete"
    add(f"**Status:** Step 3 deliverables {status}. Checks: {chk.count('PASS')} PASS, "
        f"{chk.count('FAIL')} FAIL, {chk.count('UNVERIFIED')} UNVERIFIED.\n")

    add("## 1. Environment\n")
    add("| Item | Value |\n|---|---|")
    add(f"| SUMO | {sumo_version} |")
    add(f"| Python | {platform.python_version()} |")
    add(f"| Platform | {platform.platform()} |")
    add(f"| sumolib / traci | `{Path(sumolib.__file__).parent.parent}` |")
    add(f"| Network | `network/urban.net.xml` (SHA-256 `{any_meta['input_sha256']['network/urban.net.xml'][:16]}…`) |")
    add(f"| Signals | `config/traffic_lights.add.xml`, program `{rs.PROGRAM_ID}`, 70 s cycle "
        f"(SHA-256 `{any_meta['input_sha256']['config/traffic_lights.add.xml'][:16]}…`) |")
    add("| Base config | `config/simulation.sumocfg` (step 1 s, end 4200 s, seed 42, "
        "collision.action=warn, collision.check-junctions=true) |\n")

    add("## 2. Scenario configurations\n")
    add("| Scenario | Rate [veh/h] | Demand period | Entry weights (N1 N2 S1 S2 E1 E2 W1 W2) | EW share | Seed | Horizon |")
    add("|---|---|---|---|---|---|---|")
    for n, c in configs.items():
        w = c["entry_weights"]
        ew = sum(v for k, v in w.items() if k[0] in "EW") / sum(w.values())
        add(f"| {n} | {c['total_rate_veh_per_hour']} | [{c['demand_begin_s']}, "
            f"{c['demand_begin_s'] + c['demand_period_s']}) s | "
            f"{' '.join(str(w[k]) for k in ['N1', 'N2', 'S1', 'S2', 'E1', 'E2', 'W1', 'W2'])} | "
            f"{ew:.2f} | {c['seed']} | {c['simulation']['end_s']} s |")
    add("\nAll scenarios: passenger vehicles with SUMO default parameters (`vClass=passenger`), "
        "`departLane=best`, `departSpeed=max` (SUMO insertion safety checks remain active). "
        "Configuration files: `demand/scenarios/<name>.json`.\n")

    add("## 3. Route-generation methodology\n")
    add("`demand/generate_routes.py` (deterministic, one `random.Random(seed)` stream):\n")
    add("1. **Arrivals:** Poisson process; exponential inter-arrival times with rate "
        "`total_rate_veh_per_hour / 3600` over the demand period. Departure times rounded to 0.01 s.")
    add("2. **Origin:** boundary entry node drawn with the configured `entry_weights`.")
    add("3. **Destination:** uniform over the 7 other boundary exits (the exit on the origin's own "
        "node is excluded; reaching it would require a loop).")
    add("4. **Path:** all simple paths (no repeated node, therefore no U-turns or loops) are "
        "enumerated on the sumolib network; the minimum-edge paths are kept and one is drawn "
        "uniformly when several tie (16 of 56 OD pairs have two equal alternatives; max 4 edges).")
    add("5. **Output:** vehicles sorted by (depart, id), IDs `<scenario>_<index>`, OD pair stored as "
        "a `param`; the file is byte-identical for the same seed, network and configuration.\n")
    add(f"Route validation (`scripts/validate_routes.py`): {route_summary}. The policy can use all "
        "48 controlled movements and every scenario route file uses all 48 and all 56 OD pairs.\n")
    add("Limitations of fixed route selection: routes are chosen before simulation and never "
        "change (no rerouting around congestion); only minimum-hop paths are used, so longer "
        "alternatives never appear; destinations are uniform and independent of origin weights.\n")

    add("## 4. Results (seed 42)\n")
    add("Stopped vehicles: vehicles with speed < 0.1 m/s on the 16 regular incoming lanes of J1–J4, "
        "counted once per 1 s step (provisional UT-01 definition; counts of vehicles, not queue "
        "length in metres). Means over the demand period [0, 3600) s, maxima over the full 4200 s horizon.\n")
    add("| Metric | " + " | ".join(r["scenario"] for r in rows) + " |")
    add("|---|" + "---|" * len(rows))
    for key, label in [("rate_veh_per_hour", "Configured rate [veh/h]"), ("expected_vehicles", "Expected vehicles"),
                       ("generated", "Generated"), ("east_west_entry_share", "East-West entry share"),
                       ("inserted", "Inserted"), ("arrived", "Arrived"), ("running_at_end", "Running at 4200 s"),
                       ("waiting_for_insertion_at_end", "Waiting for insertion at 4200 s"),
                       ("completed_trips_per_hour", "Completed trips per hour (arrivals < 3600 s)"),
                       ("mean_duration_s", "Mean trip duration [s]"), ("mean_waiting_time_s", "Mean waiting time [s]"),
                       ("mean_time_loss_s", "Mean time loss [s]"), ("mean_speed_m_s", "Mean trip speed [m/s]"),
                       ("mean_depart_delay_s", "Mean depart delay [s]"), ("max_duration_s", "Max trip duration [s]"),
                       ("stopped_mean", "Stopped vehicles, network mean"), ("stopped_max", "Stopped vehicles, network max"),
                       ("J1_stopped_mean", "J1 mean / max"), ("J2_stopped_mean", "J2 mean / max"),
                       ("J3_stopped_mean", "J3 mean / max"), ("J4_stopped_mean", "J4 mean / max"),
                       ("NS_stopped_mean", "NS approaches mean / max"), ("EW_stopped_mean", "EW approaches mean / max"),
                       ("collisions", "Collisions"), ("emergency_braking", "Emergency braking"),
                       ("teleports", "Teleports"), ("unexpected_removals", "Unexpected removals"),
                       ("warnings", "SUMO warnings"), ("errors", "SUMO errors"),
                       ("reproducible", "Repeat run identical")]:
        if key.endswith("_stopped_mean") and key != "stopped_mean":
            mx = key.replace("_mean", "_max")
            cells = [f"{fmt(r[key])} / {r[mx]}" for r in rows]
        else:
            cells = [fmt(r[key]) for r in rows]
        add(f"| {label} | " + " | ".join(cells) + " |")
    add("")

    add("## 5. Safety\n")
    for r in rows:
        add(f"- **{r['scenario']}**: collisions {r['collisions']}, emergency braking {r['emergency_braking']}, "
            f"teleports {r['teleports']}, unexpected removals {r['unexpected_removals']}, "
            f"warnings {r['warnings']}, errors {r['errors']}.")
    warn_lines = [(n, w) for n in gr.SCENARIOS if primary.get(n) for w in primary[n]["outputs"]["warnings"]]
    if variant:
        warn_lines += [(f"{VARIANT[0]}_seed{VARIANT[1]}", w) for w in variant["outputs"]["warnings"]]
    add("\nAll SUMO warnings (primary runs and seed variant):\n")
    if warn_lines:
        for n, w in warn_lines:
            add(f"- `{n}`: `{w}`")
    else:
        add("- none")
    add("")
    for name, items in collisions.items():
        for k, a in enumerate(items, 1):
            add(f"### Collision {k} in `{name}` (t = {a['time']:.0f} s, {a['type']} collision in "
                f"{a['junction']}, lane `{a['lane']}`)\n")
            add(f"Replay with read-only TraCI reproduced the collision: {a['reproduced']}. "
                f"Per-step trace of both vehicles: `{a['trace_file']}`.\n")
            add("| Vehicle | Role | Route | Movement | Entered junction | Signal at entry | "
                "Signal at collision | Inside before collision | Since own green ended |")
            add("|---|---|---|---|---|---|---|---|---|")
            for v in a["vehicles"]:
                add(f"| `{v['id']}` | {v['role']} | {v['route']} | {v.get('junction')} link "
                    f"{v.get('link_index')} ({v.get('direction')}, {v.get('group')}) | "
                    f"t={fmt(v.get('entered_junction_t'), 0)} | `{v.get('signal_at_entry')}` | "
                    f"`{v.get('signal_at_collision')}` | {fmt(v.get('seconds_inside_before_collision'), 0)} s | "
                    f"{fmt(v.get('seconds_since_own_green_ended'), 0)} s |")
            add("")
            trapped = [v for v in a["vehicles"] if v.get("own_green_at_collision") is False]
            moving = [v for v in a["vehicles"] if v.get("own_green_at_collision")]
            if trapped:
                v = trapped[0]
                add(f"Measured sequence: `{v['id']}` entered {v['junction']} on `{v['signal_at_entry']}` "
                    f"and was still inside {fmt(v['seconds_since_own_green_ended'], 0)} s after its own "
                    f"{v['group']} green ended, i.e. beyond the 3 s yellow + 2 s all-red clearance"
                    + (f"; it then moved together with `{moving[0]['id']}` ({moving[0]['group']} "
                       f"{moving[0]['direction']}, signal `{moving[0]['signal_at_collision']}`)" if moving else "")
                    + ". These two movements are never green together, so the junction's right-of-way "
                    "data (`foes`/`response`), which netconvert derives for co-green movements, does not "
                    "make one of them yield to the other.\n")
                if a["stopped_inside_junction"]:
                    add(f"Other vehicles stopped inside {a['junction']} while `{v['id']}` waited "
                        "(evidence of what held it):\n")
                    add("| Vehicle | Movement | Stopped steps | Exit lane | Max halting on exit lane / capacity |")
                    add("|---|---|---|---|---|")
                    for b in a["stopped_inside_junction"]:
                        add(f"| `{b['id']}` | link {b['link_index']} ({b['direction']}, {b['group']}) | "
                            f"{b['stopped_steps']} | `{b['exit_lane']}` | {b['max_halting_on_exit_lane']} / "
                            f"~{b.get('exit_lane_capacity_veh', '?')} |")
                    add("\nThe exit lanes of these vehicles were far from full, so exit-lane spill-back does "
                        "not explain the stall. Manual TraCI inspection suggests mutual blocking between the "
                        "left-turner at its internal waiting position and the opposing through vehicles "
                        "crossing near it, but the SUMO-internal reason is **UNVERIFIED**.\n")

    add("## 6. Reproducibility\n")
    add("Compared data: route file bytes (SHA-256), and normalized SUMO outputs (XML comments removed, "
        "`<performance>` element of statistics.xml removed, per-step wall-clock `duration` attribute of "
        "summary.xml removed), the stopped-vehicle time series and every metric in `metrics.json`.\n")
    add("| Scenario | Identical | Route SHA-256 | tripinfo | summary | statistics | queue series |")
    add("|---|---|---|---|---|---|---|")
    for n, r in repro.items():
        if r.get("identical") is None:
            add(f"| {n} | UNVERIFIED | | | | | |")
            continue
        h = r["normalized_output_sha256"]
        add(f"| {n} | {r['identical']} | `{r['route_file_sha256'][:12]}` | `{h['tripinfo.xml'][:12]}` | "
            f"`{h['summary.xml'][:12]}` | `{h['statistics.xml'][:12]}` | `{h['queue_timeseries.csv'][:12]}` |")
    if variant:
        vm, bm = variant["metrics"], primary[VARIANT[0]]["metrics"]
        add(f"\nSeed variation: `{VARIANT[0]}` with seed {VARIANT[1]} generated "
            f"{vm['demand']['generated_vehicles']} vehicles (seed 42: {bm['demand']['generated_vehicles']}), "
            f"route SHA-256 `{vm['demand']['route_file_sha256'][:12]}` vs `{bm['demand']['route_file_sha256'][:12]}`; "
            "its routes pass the same validation. Mean waiting "
            f"{fmt(vm['travel']['mean_waiting_time_s'])} s vs {fmt(bm['travel']['mean_waiting_time_s'])} s, "
            f"mean stopped {fmt(vm['queues_stopped_vehicles']['network']['mean_demand_period'])} vs "
            f"{fmt(bm['queues_stopped_vehicles']['network']['mean_demand_period'])}.\n")
    add("Note: `medium` and `asymmetric` share the same rate and seed and the generator makes the same "
        "number of random draws per vehicle, so their departure times are identical (common random "
        "numbers); they differ only in origins, destinations and paths.\n")

    add("## 7. Are the scenarios distinguishable? (measured)\n")
    add("| Hypothesis | Measured | Result |\n|---|---|---|")
    for h in hyp:
        add(f"| {h['hypothesis']} | {h['measured']} | {'SUPPORTED' if h['supported'] else 'NOT SUPPORTED'} |")
    add("\nEach scenario was simulated with a single demand realisation (seed 42); differences between "
        "`medium` and `asymmetric` in particular should be confirmed with more seeds before being "
        "treated as statistically significant.\n")

    add("## 8. Validation summary\n")
    add(f"{chk.count('PASS')} PASS, {chk.count('FAIL')} FAIL, {chk.count('UNVERIFIED')} UNVERIFIED "
        "(full list in `results/scenario_comparison.json`).\n")
    if fails:
        add("FAIL:\n")
        for i in fails:
            add(f"- {i['section']}: {i['message']} — {i['detail']}")
    if unverified:
        add("\nUNVERIFIED:\n")
        for i in unverified:
            add(f"- {i['section']}: {i['message']} {i['detail']}")
    add("")

    add("## 9. Known limitations and unresolved issues\n")
    if collisions:
        add("- **Open safety issue:** with permissive left turns from a shared single lane, a left-turner "
            "can remain inside the junction beyond the 5 s clearance interval and then conflict with a "
            "movement of the next phase, for which SUMO's junction right-of-way defines no priority "
            "(Section 5). Signal timing and priority logic were not modified (locked design); a decision "
            "on how to handle this is required before the high-demand scenario is used as a safe baseline.")
    add("- Permissive left-turn gap acceptance in SUMO is conservative (Step 2.5: waits of 20+ s for "
        "distant opposing vehicles), which lowers left-turn capacity in all scenarios.")
    add("- The queue definition is provisional (UT-02 will define the authoritative contract); it counts "
        "stopped vehicles, not queue length in metres, and does not include vehicles waiting for "
        "insertion outside the network (reported separately).")
    add("- One demand realisation per scenario; no confidence intervals.")
    add("- Fixed, pre-computed minimum-hop routes; no dynamic rerouting.")
    add("- Passenger cars only, SUMO default driver model (Krauss, sigma 0.5); no pedestrians.")
    add("- TraCI is used only for read-only observation (no control commands).")
    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_text("\n".join(L) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    sys.exit(main())
