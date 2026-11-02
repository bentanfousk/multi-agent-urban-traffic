"""Lane-level signal state for UT-03 features and UT-04 inference.

Lane signal state
-----------------
A lane's state is read from the traffic-light state string at the lane's own
controlled link indices (config/intersection_lanes.json, `tls_link_indices`):
    green  if any of its links is 'G' or 'g'
    yellow if none is green and any is 'y'
    red    otherwise
Live (UT-04): `traci.trafficlight.getRedYellowGreenState(tls)` read after each
simulationStep(), the same convention as the UT-02 collector.

Elapsed time in the lane state
------------------------------
Live: `LaneSignalTracker` sees the state every 1 s step; when it changes at
TraCI time T, the new state started at T - 1 (it was applied during [T-1, T)),
so elapsed = T - start. Same convention as SUMO's getSpentDuration.

Offline (UT-02 data): the dataset stores the phase index and phase elapsed time
at each sample. The lane-state elapsed time is phase_elapsed_s plus the
programmed durations of the consecutive preceding phases that show the same
lane state. This is exact for the static `baseline_fixed` program, which the
UT-02 validator confirmed at every observation, provided the state's run
started after the simulation began (always true for anchors >= 130 s, since
the longest lane state lasts 37 s).
"""

import json
import xml.etree.ElementTree as ET
from functools import lru_cache

from .data import PROJECT_ROOT

TLS_FILE = PROJECT_ROOT / "config" / "traffic_lights.add.xml"
MAPPING_FILE = PROJECT_ROOT / "config" / "intersection_lanes.json"
PROGRAM_ID = "baseline_fixed"
STATES = ("green", "yellow", "red")


def lane_state(state_string, link_indices):
    chars = [state_string[i] for i in link_indices]
    if any(c in "Gg" for c in chars):
        return "green"
    if any(c in "yY" for c in chars):
        return "yellow"
    return "red"


@lru_cache(maxsize=None)
def load_program(tls_file=TLS_FILE, program_id=PROGRAM_ID):
    """{tls_id: [(duration_s, state_string), ...]} for the given static program."""
    programs = {}
    for logic in ET.parse(tls_file).getroot().iter("tlLogic"):
        if logic.get("programID") != program_id or logic.get("type") != "static":
            continue
        programs[logic.get("id")] = tuple((int(float(p.get("duration"))), p.get("state"))
                                          for p in logic.iter("phase"))
    if not programs:
        raise ValueError(f"no static program {program_id!r} in {tls_file}")
    return programs


@lru_cache(maxsize=None)
def load_lane_links(mapping_file=MAPPING_FILE):
    """{lane_id: (tls_id, link indices)} from the UT-01 intersection-lane mapping."""
    with open(mapping_file, encoding="utf-8") as fh:
        mapping = json.load(fh)
    return {e["lane"]: (j, tuple(e["tls_link_indices"]))
            for j, m in mapping["intersections"].items() for e in m["incoming_lanes"]}


def reconstruct(phase_index, phase_elapsed_s, link_indices, program):
    """(lane state, elapsed seconds in that state) from an observed phase and its elapsed time."""
    if not 0 <= phase_index < len(program):
        raise ValueError(f"phase {phase_index} not in program with {len(program)} phases")
    state = lane_state(program[phase_index][1], link_indices)
    elapsed = phase_elapsed_s
    p = (phase_index - 1) % len(program)
    seen = 0
    while lane_state(program[p][1], link_indices) == state:
        elapsed += program[p][0]
        p = (p - 1) % len(program)
        seen += 1
        if seen >= len(program):
            raise ValueError("lane never changes state in this program; elapsed time is undefined")
    return state, elapsed


class LaneSignalTracker:
    """Live lane-state tracker for one lane (UT-04), updated once per 1 s simulation step."""

    def __init__(self, link_indices, begin_s=0.0, step_length_s=1.0):
        self.link_indices = tuple(link_indices)
        self.step = step_length_s
        self.state = None
        self.start = begin_s
        self.censored = True  # start of the current state not observed yet

    def update(self, traci_time, state_string):
        """Call after every simulationStep() with traci.simulation.getTime() and the TLS state string."""
        s = lane_state(state_string, self.link_indices)
        if self.state is None:
            self.state = s
        elif s != self.state:
            self.state, self.start, self.censored = s, traci_time - self.step, False
        return self.state, traci_time - self.start
