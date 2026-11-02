"""Typed, read-only access to the accepted UT-02 dataset (UT-03).

Column types come from the UT-02 schema (src/traffic_data/schema.py), so the
loader never relies on pandas type inference; in particular
`collision_affected` stays a string ("true"/"false"/"unknown").
"""

import json
import sys
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))

from traffic_data import datafiles, schema  # noqa: E402

SUPERVISED_FILE = PROJECT_ROOT / "data" / "processed" / "supervised_lane_30s.csv"
SPLITS_FILE = PROJECT_ROOT / "data" / "processed" / "splits.json"
SUMMARY_FILE = PROJECT_ROOT / "data" / "processed" / "dataset_summary.json"
RAW_DIR = PROJECT_ROOT / "data" / "raw"

TARGET = schema.TARGET_FIELD
SCENARIOS = schema.SCENARIOS
SPLITS = ["train", "validation", "test"]
DEMAND_END_S = 3600
LANE_SPEED_LIMIT_MPS = 13.89
# Checkpoint 2: 95th / 90th percentile of clean training targets (re-verified by
# training_peak_thresholds()).
PEAK_THRESHOLDS = {"primary": 12, "sensitivity": 5}
PEAK_QUANTILES = {"primary": 0.95, "sensitivity": 0.90}


def _dtypes(fields):
    out = {}
    for f in fields:
        if datafiles._is_int(f):
            out[f] = "int64"
        elif datafiles._is_float(f):
            out[f] = "float64"
        else:
            out[f] = "string"
    return out


def load_splits(path=SPLITS_FILE):
    with open(path, encoding="utf-8") as fh:
        manifest = json.load(fh)
    if manifest.get("unit") != "run_id":
        raise ValueError(f"split unit must be run_id, got {manifest.get('unit')!r}")
    return manifest["assignment"]


def load_supervised(path=SUPERVISED_FILE, splits_path=SPLITS_FILE):
    """Supervised samples with explicit dtypes and an added `split` column."""
    header = pd.read_csv(path, nrows=0).columns.tolist()
    if header != schema.SUPERVISED_FIELDS:
        raise ValueError("supervised CSV columns do not match the UT-02 schema")
    df = pd.read_csv(path, dtype=_dtypes(header), keep_default_na=False, na_values={
        c: [""] for c in header if datafiles._is_float(c) or c == "quality_reason"})
    assignment = load_splits(splits_path)
    missing = set(df["run_id"]) - set(assignment)
    if missing:
        raise ValueError(f"runs without a split assignment: {sorted(missing)}")
    df["split"] = pd.Categorical(df["run_id"].map(assignment), categories=SPLITS)
    df["scenario_id"] = pd.Categorical(df["scenario_id"], categories=SCENARIOS)
    return df


def load_raw_run(run_id, raw_dir=RAW_DIR):
    path = raw_dir / f"{run_id}_lane_observations.csv"
    header = pd.read_csv(path, nrows=0).columns.tolist()
    if header != schema.RAW_FIELDS:
        raise ValueError(f"{path.name}: columns do not match the UT-02 raw schema")
    return pd.read_csv(path, dtype=_dtypes(header), keep_default_na=False,
                       na_values={c: [""] for c in ("mean_speed_mps", "quality_reason")})


def training_peak_thresholds(df):
    """Peak thresholds from clean training targets only (never validation/test)."""
    train = df.loc[(df["split"] == "train") & (df["quality_status"] == "clean"), TARGET]
    return {name: float(train.quantile(q)) for name, q in PEAK_QUANTILES.items()}


def lane_has_green(df):
    """Descriptive lane signal status for baseline_fixed: phase 0 serves NS, phase 3 serves EW.

    Valid only for the baseline_fixed program in the UT-02 data; not a deployable feature definition.
    """
    return (((df["tls_phase_index"] == 0) & (df["approach_group"] == "NS"))
            | ((df["tls_phase_index"] == 3) & (df["approach_group"] == "EW")))
