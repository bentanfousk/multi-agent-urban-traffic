"""Schema definitions and typed CSV round trips (UT-02, Steps 1 and 5)."""

import json

from traffic_data import datafiles, schema
from traffic_data.project import MAPPING_FILE


def test_raw_schema_contains_required_columns():
    required = ["run_id", "scenario_id", "seed", "sim_time_s", "intersection_id", "lane_id", "queue_count",
                "vehicle_count", "mean_speed_mps", "tls_phase_index", "phase_elapsed_s", "arrivals_10s",
                "collision_affected", "quality_status"]
    assert all(c in schema.RAW_FIELDS for c in required)
    assert len(schema.RAW_FIELDS) == len(set(schema.RAW_FIELDS))


def test_supervised_schema_contains_required_columns():
    required = (["run_id", "scenario_id", "seed", "intersection_id", "lane_id", "anchor_time_s", "target_time_s",
                 "tls_phase_index", "phase_elapsed_s", "arrivals_10s", "target_queue_t_plus_30",
                 "collision_affected", "quality_status"]
                + [f"{f}_lag_{k}" for f in ("queue", "vehicle_count", "mean_speed") for k in range(13)])
    assert all(c in schema.SUPERVISED_FIELDS for c in required)
    assert len(schema.SUPERVISED_FIELDS) == len(set(schema.SUPERVISED_FIELDS))


def test_target_is_not_a_predictor():
    assert schema.TARGET_FIELD not in schema.PREDICTOR_FIELDS
    assert not any(c.startswith("target") for c in schema.PREDICTOR_FIELDS)


def test_every_column_is_documented():
    for col in schema.RAW_COLUMNS + schema.SUPERVISED_COLUMNS:
        assert col["dtype"] and col["unit"] and col["source"] and col["meaning"] and col["valid_range"]


def test_null_round_trips_as_null_not_zero(tmp_path):
    rows = [{"queue_count": 0, "mean_speed_mps": None, "lane_id": "x"},
            {"queue_count": 3, "mean_speed_mps": 4.56789, "lane_id": "y"}]
    path = tmp_path / "t.csv"
    datafiles.write_csv(path, ["queue_count", "mean_speed_mps", "lane_id"], rows)
    _, back = datafiles.read_csv(path)
    assert back[0]["mean_speed_mps"] is None and back[0]["queue_count"] == 0
    assert back[1]["mean_speed_mps"] == 4.5679 and isinstance(back[1]["queue_count"], int)


def test_lane_mapping_has_four_regular_incoming_lanes_per_intersection():
    mapping = json.loads(MAPPING_FILE.read_text(encoding="utf-8"))
    assert sorted(mapping["intersections"]) == ["J1", "J2", "J3", "J4"]
    for m in mapping["intersections"].values():
        lanes = [e["lane"] for e in m["incoming_lanes"]]
        assert len(lanes) == 4 and not any(lane.startswith(":") for lane in lanes)
        assert sorted(e["approach_from"] for e in m["incoming_lanes"]) == ["E", "N", "S", "W"]
