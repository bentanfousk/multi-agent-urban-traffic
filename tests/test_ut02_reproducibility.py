"""Reproducibility of collected runs and of the built dataset (UT-02, Step 5F)."""

import subprocess
import sys

import pytest

from traffic_data import features, pipeline
from traffic_data.datafiles import read_csv, sha256_file
from traffic_data.project import DATA_DIR, PROJECT_ROOT, load_dataset_config

PATHS = pipeline.layout(DATA_DIR)
RAW = pipeline.raw_path(PATHS, "low_seed42")


@pytest.mark.sumo
@pytest.mark.data
def test_recollecting_a_run_reproduces_the_raw_file_byte_for_byte(tmp_path):
    if not RAW.is_file():
        pytest.skip("dataset not generated")
    m = pipeline.run_collection("low", 42, load_dataset_config()["collision_policy"], data_dir=tmp_path)
    assert m["completion_status"] == "completed"
    assert sha256_file(pipeline.raw_path(pipeline.layout(tmp_path), "low_seed42")) == sha256_file(RAW)


@pytest.mark.data
def test_building_samples_twice_gives_identical_output():
    if not RAW.is_file():
        pytest.skip("dataset not generated")
    _, rows = read_csv(RAW)
    a, _ = features.build_samples(rows)
    b, _ = features.build_samples(list(reversed(rows)))  # input order must not matter
    assert a == b and len(a) == 16 * 405


@pytest.mark.data
def test_dataset_validator_passes_on_generated_data(tmp_path):
    if not (PATHS["processed"] / "supervised_lane_30s.csv").is_file():
        pytest.skip("dataset not generated")
    proc = subprocess.run([sys.executable, str(PROJECT_ROOT / "scripts" / "validate_dataset.py"),
                           "--skip-reproduce", "--report", str(tmp_path / "report.json")],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout[-3000:]
    assert "FAIL: 0" in proc.stdout
