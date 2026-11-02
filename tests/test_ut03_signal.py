"""Lane-level signal reconstruction and offline/live feature equivalence (UT-03 Checkpoint 4)."""

import subprocess

import numpy as np
import pytest

from queue_prediction import data, features, signal

PROGRAM = signal.load_program()["J1"]
NS, EW = (0, 1, 2), (3, 4, 5)  # link indices of an NS and an EW lane at J1


def test_lane_state_from_state_string():
    assert signal.lane_state("GGgrrrGGgrrr", NS) == "green"
    assert signal.lane_state("GGgrrrGGgrrr", EW) == "red"
    assert signal.lane_state("yyyrrryyyrrr", NS) == "yellow"
    assert signal.lane_state("rrrrrrrrrrrr", NS) == "red"
    assert signal.lane_state("rrrGGgrrrGGg", (5,)) == "green"  # permissive 'g' counts as green


def test_program_is_the_verified_baseline():
    assert [d for d, _ in PROGRAM] == [30, 3, 2, 30, 3, 2]
    assert len({str(p) for p in signal.load_program().values()}) == 1  # identical at J1-J4


@pytest.mark.parametrize("phase, elapsed, links, expected", [
    (0, 10, NS, ("green", 10)),     # NS green started with phase 0
    (3, 5, NS, ("red", 7)),         # NS red since all-red 1 (2 s) + 5 s of EW green
    (5, 2, NS, ("red", 37)),        # all-red 1 (2) + EW green (30) + EW yellow (3) + 2
    (5, 2, EW, ("red", 2)),         # EW red starts with all-red 2
    (0, 30, EW, ("red", 32)),       # all-red 2 (2) + 30 s of NS green
    (3, 25, EW, ("green", 25)),
    (1, 2, NS, ("yellow", 2)),      # never sampled at 10 s in UT-02 but defined
])
def test_reconstruction(phase, elapsed, links, expected):
    assert signal.reconstruct(phase, elapsed, links, PROGRAM) == expected


def test_tracker_follows_state_changes():
    tr = signal.LaneSignalTracker(NS)
    assert tr.update(1, "GGgrrrGGgrrr") == ("green", 1) and tr.censored
    for T in range(2, 31):
        tr.update(T, "GGgrrrGGgrrr")
    assert tr.update(31, "yyyrrryyyrrr") == ("yellow", 1) and not tr.censored  # yellow applied during [30, 31)


@pytest.mark.sumo
def test_live_buffers_reproduce_offline_features_exactly():
    """Replay medium seed 42 in SUMO, build features with the live (UT-04) code path and compare
    them with the features built offline from the UT-02 dataset."""
    import sumolib
    import traci

    end = 400
    df = data.load_supervised()
    run = df[df["run_id"] == "medium_seed42"]
    X, _, meta = features.make_xy(run, "primary")
    offline = {(m.lane_id, m.anchor_time_s): X.iloc[i].values for i, m in enumerate(meta.itertuples())}
    raw = data.load_raw_run("medium_seed42")
    expected_state = {(r.lane_id, r.sim_time_s): signal.reconstruct(
        r.tls_phase_index, r.phase_elapsed_s, signal.load_lane_links()[r.lane_id][1], PROGRAM)
        for r in raw[raw["sim_time_s"] <= end].itertuples()}

    links = signal.load_lane_links()
    buffers = {lane: features.LaneFeatureBuffer(lane, idx) for lane, (_, idx) in links.items()}
    cmd = [sumolib.checkBinary("sumo"), "-c", str(data.PROJECT_ROOT / "config" / "simulation.sumocfg"),
           "-r", str(data.PROJECT_ROOT / "data" / "routes" / "medium_seed42.rou.xml"), "--seed", "42",
           "--end", str(end), "--no-step-log", "true"]
    traci.start(cmd, label="ut03_live", stdout=subprocess.DEVNULL)
    conn = traci.getConnection("ut03_live")
    compared, state_checks = 0, 0
    try:
        while conn.simulation.getTime() < end:
            conn.simulationStep()
            T = int(round(conn.simulation.getTime()))
            states = {j: conn.trafficlight.getRedYellowGreenState(j) for j in ("J1", "J2", "J3", "J4")}
            for lane, (tls, _) in links.items():
                b = buffers[lane]
                b.on_step(T, conn.lane.getLastStepVehicleIDs(lane), states[tls])
                if T % 10 == 0:
                    b.on_sample(T, conn.lane.getLastStepHaltingNumber(lane),
                                conn.lane.getLastStepVehicleNumber(lane), conn.lane.getLastStepMeanSpeed(lane))
                    if not b.tracker.censored:
                        assert b.signal == expected_state[(lane, T)], (lane, T, b.signal)
                        state_checks += 1
                    live = b.features()
                    if live is not None and (lane, T) in offline:
                        np.testing.assert_array_equal(live, offline[(lane, T)], err_msg=f"{lane} t={T}")
                        compared += 1
    finally:
        conn.close()
    assert compared == 16 * len(range(130, end + 1, 10))  # every lane, every anchor 130..400
    assert state_checks > 16 * 30
