"""TraCI observation gathering (read-only), used only by the SimulationCoordinator.

The same TraCI variables as the accepted UT-02 collector (src/traffic_data/collector.py)
and the UT-03 live-equivalence test are read once per 1 s step through subscriptions.
"""

from dataclasses import dataclass

import traci.constants as tc

LANE_VARS = [tc.LAST_STEP_VEHICLE_ID_LIST, tc.LAST_STEP_VEHICLE_NUMBER,
             tc.LAST_STEP_VEHICLE_HALTING_NUMBER, tc.LAST_STEP_MEAN_SPEED]
TLS_VARS = [tc.TL_CURRENT_PHASE, tc.TL_CURRENT_PROGRAM, tc.TL_RED_YELLOW_GREEN_STATE,
            tc.TL_SPENT_DURATION, tc.TL_NEXT_SWITCH]


@dataclass(frozen=True)
class LaneReading:
    vehicle_ids: tuple
    vehicles: int
    halting: int
    mean_speed: float


@dataclass(frozen=True)
class TlsReading:
    phase: int
    program: str
    state: str
    spent_s: float
    next_switch_s: float


@dataclass(frozen=True)
class StepSnapshot:
    time_s: int
    lanes: dict          # lane_id -> LaneReading
    tls: dict            # tls_id -> TlsReading
    collisions: tuple    # (lane, collider, victim)
    teleports_started: tuple
    emergency_stops: int


class TraciPerception:
    def __init__(self, conn, topology):
        self.conn = conn
        self.tls_ids = sorted(topology)
        self.lane_ids = sorted(lane.lane_id for inter in topology.values() for lane in inter.lanes)

    def verify_and_subscribe(self, topology):
        found = sorted(self.conn.trafficlight.getIDList())
        if found != self.tls_ids:
            raise RuntimeError(f"TraCI traffic lights {found} != topology {self.tls_ids}")
        for j in self.tls_ids:
            controlled = set(self.conn.trafficlight.getControlledLanes(j))
            mapped = {lane.lane_id for lane in topology[j].lanes}
            if controlled != mapped:
                raise RuntimeError(f"{j}: TraCI controlled lanes {sorted(controlled)} != mapping")
            self.conn.trafficlight.subscribe(j, TLS_VARS)
        for lane in self.lane_ids:
            self.conn.lane.subscribe(lane, LANE_VARS)

    def read(self):
        t = int(round(self.conn.simulation.getTime()))
        lanes_raw = self.conn.lane.getAllSubscriptionResults()
        tls_raw = self.conn.trafficlight.getAllSubscriptionResults()
        lanes = {lane: LaneReading(tuple(r[tc.LAST_STEP_VEHICLE_ID_LIST]), r[tc.LAST_STEP_VEHICLE_NUMBER],
                                   r[tc.LAST_STEP_VEHICLE_HALTING_NUMBER], r[tc.LAST_STEP_MEAN_SPEED])
                 for lane, r in ((lane, lanes_raw[lane]) for lane in self.lane_ids)}
        tls = {j: TlsReading(r[tc.TL_CURRENT_PHASE], r[tc.TL_CURRENT_PROGRAM], r[tc.TL_RED_YELLOW_GREEN_STATE],
                             r[tc.TL_SPENT_DURATION], r[tc.TL_NEXT_SWITCH])
               for j, r in ((j, tls_raw[j]) for j in self.tls_ids)}
        collisions = tuple((c.lane, c.collider, c.victim) for c in self.conn.simulation.getCollisions())
        return StepSnapshot(t, lanes, tls, collisions, tuple(self.conn.simulation.getStartingTeleportIDList()),
                            len(self.conn.simulation.getEmergencyStoppingVehiclesIDList()))
