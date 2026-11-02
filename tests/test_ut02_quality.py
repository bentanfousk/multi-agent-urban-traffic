"""Quality flags and the collision-impact policy (UT-02, Step 6)."""

from conftest import make_row

from traffic_data import features, quality

POLICY = {"scope": "junction", "pre_event_s": 70, "post_event_s": 140}
EVENT = {"event_id": "run#c1", "time_s": 1000, "junction": "J4"}


def raw(t, junction="J4", **kw):
    r = make_row(t, junction=junction, **kw)
    r.update(collision_affected=None, quality_status=None, quality_reason=None)
    return r


def info(**kw):
    base = {"completed": True, "collision_info_available": True, "collisions": [EVENT], "teleports": []}
    base.update(kw)
    return base


def test_severity_order():
    assert quality.worst(["clean", "collision_affected", "teleport_affected"]) == "collision_affected"
    assert quality.worst(["collision_affected", "incomplete_run"]) == "incomplete_run"
    assert quality.worst(["incomplete_run", "invalid"]) == "invalid"


def test_junction_of_internal_lane():
    assert quality.junction_of_lane(":J4_15_0") == "J4"
    assert quality.junction_of_lane("J3_to_J4_0") is None


def test_collision_window_is_inclusive_and_junction_scoped():
    rows = [raw(t) for t in (920, 930, 1000, 1140, 1150)] + [raw(1000, junction="J1")]
    quality.annotate_observations(rows, info(), POLICY)
    flags = [(r["intersection_id"], r["sim_time_s"], r["collision_affected"], r["quality_status"]) for r in rows]
    assert flags == [("J4", 920, "false", "clean"), ("J4", 930, "true", "collision_affected"),
                     ("J4", 1000, "true", "collision_affected"), ("J4", 1140, "true", "collision_affected"),
                     ("J4", 1150, "false", "clean"), ("J1", 1000, "false", "clean")]
    assert "run#c1" in rows[2]["quality_reason"]


def test_network_scope_flags_every_junction():
    rows = [raw(1000, junction="J1")]
    quality.annotate_observations(rows, info(), dict(POLICY, scope="network"))
    assert rows[0]["collision_affected"] == "true"


def test_unavailable_collision_information_is_unknown_not_clean():
    rows = [raw(10)]
    quality.annotate_observations(rows, info(collision_info_available=False, collisions=[]), POLICY)
    assert rows[0]["collision_affected"] == "unknown" and rows[0]["quality_status"] == "collision_unknown"


def test_incomplete_run_and_invalid_measurements():
    rows = [raw(10), raw(20, queue=5, vehicles=2), raw(30, queue=0, vehicles=0, speed=13.89)]
    rows[2]["mean_speed_mps"] = 13.89  # sentinel left on an empty lane
    quality.annotate_observations(rows, info(completed=False, collisions=[]), POLICY)
    assert [r["quality_status"] for r in rows] == ["incomplete_run", "invalid", "invalid"]
    assert "queue_count > vehicle_count" in rows[1]["quality_reason"]
    assert "speed on empty lane" in rows[2]["quality_reason"]


def test_teleports_flag_network_wide():
    rows = [raw(500, junction="J1")]
    tele = {"event_id": "run#t1", "time_s": 520, "junction": None}
    quality.annotate_observations(rows, info(collisions=[], teleports=[tele]), POLICY)
    assert rows[0]["quality_status"] == "teleport_affected" and rows[0]["collision_affected"] == "false"


def test_sample_flags_distinguish_history_and_label():
    # Collision interval [930, 1140] at J4. Anchor 900: label 930 affected, history clean.
    rows = [raw(t) for t in range(700, 1201, 10)]
    quality.annotate_observations(rows, info(), POLICY)
    samples = {s["anchor_time_s"]: s for s in features.build_samples(rows)[0]}
    assert samples[890]["quality_status"] == "clean" and samples[890]["collision_affected"] == "false"
    assert samples[900]["collision_affected"] == "true"
    assert samples[900]["quality_reason"] == "label: collision_affected"
    assert samples[1000]["quality_reason"] == "history: collision_affected; label: collision_affected"
    assert samples[1170]["quality_reason"] == "history: collision_affected"  # 1170-120 = 1050 in window
