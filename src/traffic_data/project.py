"""Project paths and access to the reused UT-01 modules."""

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
NET_FILE = PROJECT_ROOT / "network" / "urban.net.xml"
TLS_FILE = PROJECT_ROOT / "config" / "traffic_lights.add.xml"
SUMO_CFG = PROJECT_ROOT / "config" / "simulation.sumocfg"
MAPPING_FILE = PROJECT_ROOT / "config" / "intersection_lanes.json"
DATASET_CONFIG = PROJECT_ROOT / "config" / "ut02_dataset.json"
DATA_DIR = PROJECT_ROOT / "data"

sys.dont_write_bytecode = True
for p in (PROJECT_ROOT / "scripts", PROJECT_ROOT / "demand"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import run_simulation as ut01_runner  # noqa: E402  (UT-01 scenario runner: SUMO command, hashing)
import generate_routes as ut01_routes  # noqa: E402  (UT-01 deterministic route generator)


def load_dataset_config(path=DATASET_CONFIG):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def rel(path):
    """Project-relative POSIX path for manifests."""
    try:
        return Path(path).resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return Path(path).as_posix()
