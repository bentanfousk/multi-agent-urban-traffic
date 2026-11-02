import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.dont_write_bytecode = True
for p in (ROOT / "src", ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


def make_row(t, run_id="r1", lane="N1_to_J1_0", junction="J1", queue=None, vehicles=None, speed=None,
             phase=0, elapsed=5, arrivals=0, status="clean", collision="false"):
    """Synthetic raw observation. Defaults make queue/vehicle values encode the timestamp."""
    queue = t // 10 if queue is None else queue
    vehicles = queue + 1 if vehicles is None else vehicles
    return {
        "run_id": run_id, "scenario_id": "low", "seed": 1, "sim_time_s": t, "intersection_id": junction,
        "lane_id": lane, "approach": "N", "approach_group": "NS", "queue_count": queue,
        "vehicle_count": vehicles, "mean_speed_mps": speed if speed is not None else t / 100,
        "tls_phase_index": phase, "phase_elapsed_s": elapsed, "arrivals_10s": arrivals,
        "collision_affected": collision, "quality_status": status, "quality_reason": "",
    }


@pytest.fixture
def series():
    """One lane sampled at 10, 20, ..., 500 s; queue_count = t / 10."""
    return [make_row(t) for t in range(10, 501, 10)]
