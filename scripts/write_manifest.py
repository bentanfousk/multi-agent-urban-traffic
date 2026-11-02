"""Write the UT-01 reproducibility manifest to docs/reproducibility_manifest.json.

The manifest records versions, input/output hashes, seeds, timing and safety
settings, and the status of the known high-demand collision. It contains no
timestamps, so it is identical whenever the environment and files are.

Usage (from the project root):
    python scripts/write_manifest.py
"""

import json
import platform
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_simulation as rs  # noqa: E402
from run_simulation import gr, sumolib, traci  # noqa: E402

PROJECT_ROOT = rs.PROJECT_ROOT
MANIFEST = PROJECT_ROOT / "docs" / "reproducibility_manifest.json"


def sha256(path):
    return rs.sha256_bytes(path.read_bytes())


def rel(path):
    return path.relative_to(PROJECT_ROOT).as_posix()


def tool_version(binary):
    out = subprocess.run([sumolib.checkBinary(binary), "--version"], capture_output=True, text=True).stdout
    return out.splitlines()[0].strip() if out else "unknown"


def main():
    net_files = [PROJECT_ROOT / "network" / n for n in
                 ("nodes.nod.xml", "edges.edg.xml", "connections.con.xml", "urban.net.xml")]
    config_files = [rs.TLS_FILE, rs.SUMO_CFG, PROJECT_ROOT / "config" / "intersection_lanes.json"]
    scenario_files = [gr.SCENARIO_DIR / f"{n}.json" for n in gr.SCENARIOS]
    route_files = sorted((PROJECT_ROOT / "routes").glob("*.rou.xml"))

    scenarios = {n: gr.load_scenario(n) for n in gr.SCENARIOS}
    results = {}
    for n in gr.SCENARIOS:
        m = json.loads((rs.run_dir_for(n, 42) / "metrics.json").read_text())
        results[n] = {"run_dir": rel(rs.run_dir_for(n, 42)),
                      "normalized_output_sha256": m["normalized_output_sha256"],
                      "generated": m["demand"]["generated_vehicles"],
                      "arrived": m["throughput"]["arrived"],
                      "collisions": m["safety"]["collisions_statistics"]}

    high = rs.run_dir_for("high", 42)
    collisions = [c.attrib for c in ET.parse(high / "collisions.xml").getroot().iter("collision")]
    trace = high / "collision_1_trace.csv"

    manifest = {
        "project": "Intelligent Multi-Agent Urban Traffic Management",
        "phase": "UT-01 SUMO Environment (Master Plan v1.0)",
        "environment": {
            "python": platform.python_version(),
            "sumo": tool_version("sumo"),
            "netconvert": tool_version("netconvert"),
            "os": f"{platform.system()} {platform.release()}",
        },
        "python_dependencies": {
            "third_party": {
                "sumolib": {"source": "SUMO 1.28.0 tools directory (SUMO_HOME/tools)",
                            "module_path": Path(sumolib.__file__).parent.as_posix()},
                "traci": {"source": "SUMO 1.28.0 tools directory (SUMO_HOME/tools)",
                          "module_path": Path(traci.__file__).parent.as_posix()},
            },
            "standard_library_only_otherwise": True,
        },
        "file_sha256": {
            "network": {rel(p): sha256(p) for p in net_files},
            "network_note": "urban.net.xml contains a netconvert timestamp comment; a rebuild changes only "
                            "that comment (verified). Normalized hash below excludes XML comments.",
            "network_normalized_sha256": {"network/urban.net.xml": rs.normalized_hash(net_files[3])},
            "config": {rel(p): sha256(p) for p in config_files},
            "scenarios": {rel(p): sha256(p) for p in scenario_files},
            "routes": {rel(p): sha256(p) for p in route_files},
        },
        "seeds": {"primary": 42, "seed_variation_test": {"scenario": "medium", "seed": 123},
                  "smoke_test": 42,
                  "rule": "the same seed drives route generation (Python random.Random) and SUMO --seed"},
        "timing": {"demand_begin_s": 0, "demand_period_s": scenarios["low"]["demand_period_s"],
                   "simulation_begin_s": scenarios["low"]["simulation"]["begin_s"],
                   "simulation_horizon_s": scenarios["low"]["simulation"]["end_s"],
                   "step_length_s": scenarios["low"]["simulation"]["step_length_s"]},
        "scenarios": {n: {"total_rate_veh_per_hour": c["total_rate_veh_per_hour"],
                          "entry_weights": c["entry_weights"], "seed": c["seed"]} for n, c in scenarios.items()},
        "signals": {"file": rel(rs.TLS_FILE), "program_id": rs.PROGRAM_ID, "type": "static", "cycle_s": 70,
                    "phases_s": {"NS_green": 30, "NS_yellow": 3, "all_red": 2,
                                 "EW_green": 30, "EW_yellow": 3, "all_red_2": 2}},
        "safety_settings": {
            "collision.action": "warn", "collision.check-junctions": True,
            "collision.check-junctions.mingap": "0 (SUMO default)",
            "collision.mingap-factor": "-1 (SUMO default: car-following model value)",
            "emergencydecel.warning-threshold": "1 (SUMO default)",
            "time-to-teleport": "300 (SUMO default)",
            "ignore-junction-blocker": "-1 (SUMO default)",
            "vehicle_type": "SUMO passenger defaults (Krauss, sigma 0.5), departLane=best, departSpeed=max",
        },
        "queue_measurement": {
            "definition": "stopped vehicle = speed < 0.1 m/s on a regular incoming lane of J1-J4; "
                          "unit vehicles; provisional, to be confirmed in UT-02",
            "lane_mapping": "config/intersection_lanes.json",
        },
        "scenario_results_seed_42": results,
        "known_collision": {
            "status": "OPEN - accepted documented limitation, not a safe outcome",
            "scenario": "high", "seed": 42, "reproducible": True,
            "events": [{k: c[k] for k in ("time", "type", "lane", "collider", "victim")} for c in collisions],
            "junction": "J4",
            "root_cause": "UNVERIFIED (vehicle remained in J4 beyond its permissive green and clearance "
                          "interval; exit-lane spill-back ruled out)",
            "trace_file": rel(trace), "trace_sha256": sha256(trace) if trace.is_file() else None,
            "validator_failures": "scripts/validate_scenarios.py: 2 FAIL (high seed_42 and seed_42_repeat)",
        },
    }
    MANIFEST.parent.mkdir(exist_ok=True)
    MANIFEST.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(f"Wrote {rel(MANIFEST)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
