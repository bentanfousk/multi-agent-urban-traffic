"""Collect lane-level observations for one scenario run through TraCI (UT-02, Step 2).

Writes
    data/routes/<scenario>_seed<seed>.rou.xml             routes (UT-01 generator)
    data/raw/runs/<run_id>/                                SUMO outputs (evidence)
    data/raw/<run_id>_lane_observations.csv                raw observations
    data/manifests/runs/<run_id>.json                      run manifest

Usage (from the project root):
    python scripts/collect_traci.py --scenario low --seed 42
    python scripts/collect_traci.py --scenario low --seed 42 --end 300 --data-dir <dir>   # smoke test
"""

import argparse
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from traffic_data import pipeline  # noqa: E402
from traffic_data.collector import CollectionError  # noqa: E402
from traffic_data.project import DATA_DIR, load_dataset_config, ut01_routes  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="UT-02 TraCI lane observation collector.")
    parser.add_argument("--scenario", required=True, choices=ut01_routes.SCENARIOS)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--run-id", help="default <scenario>_seed<seed>[_end<end>]")
    parser.add_argument("--data-dir", default=str(DATA_DIR), help="output root (default: data/)")
    parser.add_argument("--end", type=int, help="override the scenario horizon (smoke tests only)")
    parser.add_argument("--overwrite", action="store_true", help="replace an existing run")
    args = parser.parse_args()

    config = load_dataset_config()
    try:
        m = pipeline.run_collection(args.scenario, args.seed, config["collision_policy"],
                                    data_dir=args.data_dir, run_id=args.run_id, end_s=args.end,
                                    overwrite=args.overwrite)
    except (pipeline.OutputExistsError, CollectionError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"{m['run_id']}: {m['completion_status']}, {m['observation_count']}/"
          f"{m['expected_observation_count']} observations, end {m['actual_end_time_s']} s, "
          f"collisions={m['collision_detected']}, teleports={len(m['teleport_events'])}, "
          f"quality={m['quality_status_counts']}")
    if m["error"]:
        print(f"  error: {m['error']}", file=sys.stderr)
    return 0 if m["completion_status"] == "completed" else 1


if __name__ == "__main__":
    sys.exit(main())
