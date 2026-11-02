"""Collector timestamps, phase tracking and clean shutdown with a real SUMO run (UT-02, Step 2)."""

import json
import shutil
from pathlib import Path

import pytest
import sumolib
import traci

from traffic_data import collector, pipeline
from traffic_data.project import MAPPING_FILE, NET_FILE, load_dataset_config
from validate_dataset import expected_phase, program_schedule

pytestmark = pytest.mark.sumo
END = 150


@pytest.fixture(scope="module")
def short_run(tmp_path_factory):
    binary = sumolib.checkBinary("sumo")
    if not (Path(binary).is_file() or shutil.which(binary)):
        pytest.skip("SUMO executable not available")
    data_dir = tmp_path_factory.mktemp("collect")
    manifest = pipeline.run_collection("medium", 42, load_dataset_config()["collision_policy"],
                                       data_dir=data_dir, end_s=END)
    _, rows = pipeline.read_csv(pipeline.raw_path(pipeline.layout(data_dir), manifest["run_id"]))
    return manifest, rows


def test_run_completes_and_closes_cleanly(short_run):
    manifest, _ = short_run
    assert manifest["completion_status"] == "completed" and manifest["returncode"] == 0
    assert manifest["actual_end_time_s"] == END and manifest["steps_executed"] == END
    with pytest.raises(traci.exceptions.TraCIException):
        traci.getConnection(manifest["run_id"])  # connection was closed and removed


def test_timestamps_are_exact_multiples_without_duplicates(short_run):
    _, rows = short_run
    times = sorted({r["sim_time_s"] for r in rows})
    assert times == list(range(10, END + 1, 10))
    assert len(rows) == 16 * len(times)
    assert len({(r["lane_id"], r["sim_time_s"]) for r in rows}) == len(rows)


def test_phase_and_elapsed_follow_the_signal_program(short_run):
    _, rows = short_run
    schedule = program_schedule()
    assert all((r["tls_phase_index"], r["phase_elapsed_s"]) == expected_phase(r["sim_time_s"], schedule)
               for r in rows)


def test_counts_and_speed_semantics(short_run):
    _, rows = short_run
    assert all(0 <= r["queue_count"] <= r["vehicle_count"] for r in rows)
    assert all((r["mean_speed_mps"] is None) == (r["vehicle_count"] == 0) for r in rows)
    assert sum(r["arrivals_10s"] for r in rows) > 0


def test_missing_route_file_is_reported(tmp_path):
    with pytest.raises(collector.CollectionError, match="route file"):
        collector.collect_run("low", 42, tmp_path / "missing.rou.xml", tmp_path / "run", "x",
                              load_dataset_config()["collision_policy"])


def test_invalid_lane_mapping_is_rejected(tmp_path):
    mapping = json.loads(MAPPING_FILE.read_text(encoding="utf-8"))
    mapping["intersections"]["J1"]["incoming_lanes"][0]["lane"] = "J1_to_J2_0"  # an outgoing lane
    bad = tmp_path / "mapping.json"
    bad.write_text(json.dumps(mapping), encoding="utf-8")
    with pytest.raises(collector.CollectionError, match="J1"):
        collector.load_lane_mapping(sumolib.net.readNet(str(NET_FILE)), bad)


def test_existing_output_is_not_overwritten(tmp_path):
    paths = pipeline.layout(tmp_path)
    paths["run_manifests"].mkdir(parents=True)
    (paths["run_manifests"] / "low_seed42.json").write_text("{}")
    with pytest.raises(pipeline.OutputExistsError):
        pipeline.run_collection("low", 42, load_dataset_config()["collision_policy"], data_dir=tmp_path)
