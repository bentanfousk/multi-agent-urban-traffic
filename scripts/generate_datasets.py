"""Collect every scenario x seed run of the UT-02 plan and build the dataset (UT-02, Step 4).

The plan (scenarios, seeds, collision policy, split) is read from
config/ut02_dataset.json. Existing runs are kept unless --overwrite is given.

Usage (from the project root):
    python scripts/generate_datasets.py [--overwrite]
"""

import argparse
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from traffic_data import pipeline  # noqa: E402
from traffic_data.project import DATA_DIR, load_dataset_config  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Generate all UT-02 runs and the dataset.")
    parser.add_argument("--data-dir", default=str(DATA_DIR))
    parser.add_argument("--overwrite", action="store_true", help="re-collect runs that already exist")
    args = parser.parse_args()
    config = load_dataset_config()
    paths = pipeline.layout(args.data_dir)

    failures = []
    for scenario in config["scenarios"]:
        for seed in config["seeds"]:
            run_id = f"{scenario}_seed{seed}"
            if (paths["run_manifests"] / f"{run_id}.json").exists() and not args.overwrite:
                print(f"{run_id}: exists, kept")
                continue
            m = pipeline.run_collection(scenario, seed, config["collision_policy"], data_dir=args.data_dir,
                                        run_id=run_id, overwrite=args.overwrite)
            print(f"{run_id}: {m['completion_status']}, {m['observation_count']} observations, "
                  f"collisions={m['collision_detected']}, teleports={len(m['teleport_events'])}, "
                  f"quality={m['quality_status_counts']}", flush=True)
            if m["completion_status"] != "completed":
                failures.append(run_id)

    summary = pipeline.build_dataset(config, data_dir=args.data_dir)
    print(f"dataset: {summary['runs']} runs, {summary['raw_observations']} raw observations, "
          f"{summary['supervised_samples']} supervised samples")
    if failures:
        print(f"INCOMPLETE runs: {failures}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
