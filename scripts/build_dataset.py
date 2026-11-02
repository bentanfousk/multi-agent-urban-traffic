"""Build the supervised 30 s-ahead dataset from collected raw runs (UT-02, Step 3).

Reads data/manifests/runs/*.json and the matching data/raw/<run_id>_lane_observations.csv,
then writes
    data/raw/lane_observations_all.csv
    data/processed/supervised_lane_30s.csv
    data/processed/splits.json
    data/processed/dataset_summary.json
    data/manifests/ut02_runs.json

Usage (from the project root):
    python scripts/build_dataset.py [--data-dir data]
"""

import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from traffic_data import pipeline  # noqa: E402
from traffic_data.project import DATA_DIR, load_dataset_config  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Build the UT-02 supervised dataset.")
    parser.add_argument("--data-dir", default=str(DATA_DIR))
    args = parser.parse_args()
    try:
        summary = pipeline.build_dataset(load_dataset_config(), data_dir=args.data_dir)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({k: summary[k] for k in ("runs", "raw_observations", "supervised_samples",
                                              "discarded_windows", "sample_quality_status",
                                              "runs_per_split_and_scenario")}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
