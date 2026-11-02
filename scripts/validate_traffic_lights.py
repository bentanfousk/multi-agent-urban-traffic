"""Validate the baseline fixed-time traffic-light programs (UT-01, Step 2.4).

Checks `config/traffic_lights.add.xml` against the locked timing plan and
against the link indices and right-of-way (foes/response) data of the
generated network `network/urban.net.xml`. Finally loads both files in SUMO
and reads the active signal states back through TraCI (read-only; no
control commands are sent).

Usage (from the project root):
    python scripts/validate_traffic_lights.py
"""

import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from itertools import combinations
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
NET_FILE = PROJECT_ROOT / "network" / "urban.net.xml"
TLS_FILE = PROJECT_ROOT / "config" / "traffic_lights.add.xml"

if "SUMO_HOME" in os.environ:
    sys.path.append(str(Path(os.environ["SUMO_HOME"]) / "tools"))
try:
    import sumolib
    import traci
except ImportError:
    print("ERROR: sumolib/traci not found. Install them or set SUMO_HOME.", file=sys.stderr)
    sys.exit(1)

# ---------------------------------------------------------------------------
# Expected specification
# ---------------------------------------------------------------------------
TLS_IDS = ["J1", "J2", "J3", "J4"]
PROGRAM_ID = "baseline_fixed"
CYCLE_TIME = 70
SMOKE_END = 140  # two cycles

# (role, approach group, duration) in cycle order
EXPECTED_PHASES = [
    ("green", "NS", 30),
    ("yellow", "NS", 3),
    ("all_red", None, 2),
    ("green", "EW", 30),
    ("yellow", "EW", 3),
    ("all_red", None, 2),
]

GREEN = set("Gg")
VALID_CHARS = set("Ggyr")

results = {"pass": 0, "fail": 0}
unverified = []


def check(condition, message, detail=""):
    if condition:
        results["pass"] += 1
        print(f"[PASS] {message}")
    else:
        results["fail"] += 1
        print(f"[FAIL] {message}" + (f" -> {detail}" if detail else ""))
    return condition


def info(message):
    print(f"[INFO] {message}")


def section(title):
    print(f"\n=== {title} ===")


# ---------------------------------------------------------------------------
# Network link data
# ---------------------------------------------------------------------------
def approach_group(conn):
    """Classify the incoming edge as 'NS' or 'EW' from node coordinates."""
    fx, fy = conn.getFrom().getFromNode().getCoord()
    tx, ty = conn.getFrom().getToNode().getCoord()
    return "NS" if abs(ty - fy) > abs(tx - fx) else "EW"


def controlled_links(net, tls_id):
    """Return {tl link index: connection} for every link controlled by tls_id."""
    links = {}
    for edge in net.getNode(tls_id).getIncoming():
        for conns in edge.getOutgoing().values():
            for conn in conns:
                if conn.getTLSID() == tls_id:
                    links[conn.getTLLinkIndex()] = conn
    return links


def describe(links, idx):
    conn = links[idx]
    return f"{idx}:{conn.getFrom().getID()}->{conn.getTo().getID()}({conn.getDirection()})"


# ---------------------------------------------------------------------------
# Additional-file checks
# ---------------------------------------------------------------------------
def load_programs():
    section("Additional file structure")
    root = ET.parse(TLS_FILE).getroot()
    check(root.tag == "additional", "Root element is <additional>", f"found <{root.tag}>")

    logics = root.findall("tlLogic")
    check(len(logics) == 4, "Exactly four tlLogic programs", f"found {len(logics)}")
    ids = sorted(logic.get("id") for logic in logics)
    check(ids == TLS_IDS, "Traffic-light IDs are J1-J4", f"found {ids}")

    programs = {}
    for logic in logics:
        tls_id = logic.get("id")
        check(logic.get("programID") == PROGRAM_ID and logic.get("type") == "static",
              f"{tls_id}: type=static, programID={PROGRAM_ID}",
              f"type={logic.get('type')}, programID={logic.get('programID')}")

        phases = [(float(p.get("duration")), p.get("state")) for p in logic.findall("phase")]
        check(len(phases) == 6, f"{tls_id}: exactly six phases", f"found {len(phases)}")

        durations = [d for d, _ in phases]
        expected = [float(d) for _, _, d in EXPECTED_PHASES]
        check(durations == expected, f"{tls_id}: phase durations are 30/3/2/30/3/2 s",
              f"found {durations}")
        check(sum(durations) == CYCLE_TIME, f"{tls_id}: cycle time is {CYCLE_TIME} s",
              f"found {sum(durations)}")

        bad_chars = sorted({c for _, s in phases for c in s} - VALID_CHARS)
        check(not bad_chars, f"{tls_id}: states use only G, g, y, r", f"found {bad_chars}")
        programs[tls_id] = phases
    return programs


# ---------------------------------------------------------------------------
# Per-intersection safety checks
# ---------------------------------------------------------------------------
def validate_intersection(net, tls_id, phases):
    section(f"{tls_id} signal safety")
    node = net.getNode(tls_id)
    links = controlled_links(net, tls_id)
    n = len(links)

    if not check(sorted(links) == list(range(n)) and n > 0,
                 f"{tls_id}: controlled link indices are contiguous 0..{n - 1}",
                 f"found {sorted(links)}"):
        return
    default_program = net.getTLS(tls_id).getPrograms()["0"]
    default_states = [p.state for p in default_program.getPhases()]
    check(all(len(s) == n for _, s in phases),
          f"{tls_id}: every state string has length {n} (= controlled links)",
          f"lengths {[len(s) for _, s in phases]}")
    check(all(len(s) == n for s in default_states),
          f"{tls_id}: length {n} matches netconvert's default program")
    if any(len(s) != n for _, s in phases) or len(phases) != len(EXPECTED_PHASES):
        return

    group = {idx: approach_group(conn) for idx, conn in links.items()}
    states = [s for _, s in phases]

    # --- Phase roles and approach-group assignment -----------------------
    for i, ((role, grp, _), state) in enumerate(zip(EXPECTED_PHASES, states)):
        if role == "green":
            green = {idx for idx in range(n) if state[idx] in GREEN}
            expected = {idx for idx in range(n) if group[idx] == grp}
            check(green == expected and all(state[idx] == "r" for idx in range(n) if idx not in expected),
                  f"{tls_id} phase {i}: exactly the {grp} links are green, all others red",
                  f"green={sorted(green)}, expected={sorted(expected)}")
        elif role == "yellow":
            prev = states[i - 1]
            yellow = {idx for idx in range(n) if state[idx] == "y"}
            prev_green = {idx for idx in range(n) if prev[idx] in GREEN}
            check(yellow == prev_green and all(state[idx] in "yr" for idx in range(n)),
                  f"{tls_id} phase {i}: yellow exactly on the links green in phase {i - 1}",
                  f"yellow={sorted(yellow)}, previously green={sorted(prev_green)}")
        else:
            check(set(state) == {"r"}, f"{tls_id} phase {i}: all-red contains only 'r'",
                  f"state={state}")

    # --- Conflicts between simultaneously green links --------------------
    junction_idx = {idx: conn.getJunctionIndex() for idx, conn in links.items()}

    def foes(a, b):
        return node.areFoes(junction_idx[a], junction_idx[b])

    def yields(minor, major):
        """True if the junction logic makes `minor` yield to `major`."""
        return node.forbids(links[major], links[minor])

    default_co_green = set()
    for s in default_states:
        active = [idx for idx in range(n) if s[idx] in GREEN]
        default_co_green |= {frozenset(p) for p in combinations(active, 2)}

    for i, state in enumerate(states):
        active = [idx for idx in range(n) if state[idx] in GREEN]
        if not active:
            continue
        both_priority, unresolved, priority_yields, not_in_default = [], [], [], []
        for a, b in combinations(active, 2):
            if frozenset((a, b)) not in default_co_green:
                not_in_default.append(f"{a}/{b}")
            if not foes(a, b):
                continue
            pair = f"{describe(links, a)} x {describe(links, b)}"
            if state[a] == "G" and state[b] == "G":
                both_priority.append(pair)
                continue
            # At least one permissive link must yield to the other.
            resolved = ((state[a] == "g" and yields(a, b)) or (state[b] == "g" and yields(b, a)))
            if not resolved:
                unresolved.append(pair)
        for a in active:
            if state[a] == "G" and any(yields(a, b) for b in active if b != a):
                priority_yields.append(describe(links, a))

        check(not both_priority, f"{tls_id} phase {i}: no conflicting pair of priority greens (G/G)",
              "; ".join(both_priority))
        check(not unresolved,
              f"{tls_id} phase {i}: every conflicting co-green pair is resolved by a 'g' link that yields",
              "; ".join(unresolved))
        check(not priority_yields,
              f"{tls_id} phase {i}: no 'G' link has a right-of-way obligation toward a co-green link",
              "; ".join(priority_yields))
        check(not not_in_default,
              f"{tls_id} phase {i}: co-green links were also co-green in netconvert's default program "
              "(junction response matrix applies)",
              ", ".join(not_in_default))

        permissive = [idx for idx in active if state[idx] == "g"]
        unjustified = [describe(links, idx) for idx in permissive
                       if not any(foes(idx, b) and yields(idx, b) for b in active if b != idx)]
        check(not unjustified, f"{tls_id} phase {i}: every 'g' link has a co-green foe it yields to",
              "; ".join(unjustified))
        lefts = [describe(links, idx) for idx in active
                 if links[idx].getDirection() == "l" and state[idx] != "g"]
        check(not lefts, f"{tls_id} phase {i}: left turns facing opposing traffic are permissive 'g'",
              "; ".join(lefts))
        permitted = ", ".join(describe(links, idx) for idx in permissive)
        info(f"{tls_id} phase {i}: permissive links {permitted}")

    # --- Approach groups never active together ---------------------------
    mixed = [i for i, s in enumerate(states)
             if len({group[idx] for idx in range(n) if s[idx] != "r"}) > 1]
    check(not mixed, f"{tls_id}: NS and EW links are never green/yellow at the same time",
          f"phases {mixed}")

    # --- Transitions (cyclic) ------------------------------------------
    bad = []
    for i, state in enumerate(states):
        nxt = states[(i + 1) % len(states)]
        for idx in range(n):
            a, b = state[idx], nxt[idx]
            if (a in GREEN and b == "r") or (a == "r" and b == "y") or (a == "y" and b in GREEN):
                bad.append(f"phase {i}->{(i + 1) % len(states)} link {idx}: {a}->{b}")
    check(not bad, f"{tls_id}: green ends only via yellow; red never turns yellow; "
          "yellow never returns to green", "; ".join(bad))

    green_phases = [i for i, (role, _, _) in enumerate(EXPECTED_PHASES) if role == "green"]
    missing_clearance = []
    for k, start in enumerate(green_phases):
        end = green_phases[(k + 1) % len(green_phases)]
        between = []
        i = (start + 1) % len(states)
        while i != end:
            between.append(i)
            i = (i + 1) % len(states)
        has_yellow = any("y" in states[i] for i in between)
        has_all_red = any(set(states[i]) == {"r"} and phases[i][0] > 0 for i in between)
        if not (has_yellow and has_all_red):
            missing_clearance.append(f"{start}->{end}")
    check(not missing_clearance,
          f"{tls_id}: every green-to-green change passes through yellow and all-red",
          ", ".join(missing_clearance))

    # --- Service -------------------------------------------------------
    never_green = [describe(links, idx) for idx in range(n)
                   if not any(s[idx] in GREEN for s in states)]
    check(not never_green, f"{tls_id}: every controlled movement receives green in the cycle",
          "; ".join(never_green))

    # --- Clearance-time estimate (informational only) -----------------
    crossing = []
    for idx, conn in links.items():
        via = net.getLane(conn.getViaLaneID())
        crossing.append(((via.getLength() + 5.0) / via.getSpeed(), describe(links, idx),
                         via.getLength(), via.getSpeed()))
    worst = max(crossing)
    info(f"{tls_id}: longest estimated junction clearance {worst[0]:.2f} s for {worst[1]} "
         f"(internal length {worst[2]:.2f} m + 5 m vehicle at {worst[3]:.2f} m/s); "
         f"all-red = {phases[2][0]:.0f} s")


# ---------------------------------------------------------------------------
# SUMO runtime check (read-only TraCI)
# ---------------------------------------------------------------------------
def expected_state_at(phases, t):
    t = t % CYCLE_TIME
    for duration, state in phases:
        if t < duration:
            return state
        t -= duration
    return phases[-1][1]


def validate_in_sumo(net, programs):
    section("SUMO 1.28.0 load and runtime check (read-only TraCI)")
    sumo = sumolib.checkBinary("sumo")
    cmd = [sumo, "-n", str(NET_FILE), "-a", str(TLS_FILE),
           "--begin", "0", "--end", str(SMOKE_END),
           "--no-step-log", "true", "--xml-validation", "always"]

    # SUMO only warns about unsafe programs (e.g. missing yellow), so any
    # warning or error during loading counts as a failure.
    load = subprocess.run(cmd, capture_output=True, text=True)
    messages = [line for line in (load.stdout + load.stderr).splitlines()
                if line.startswith(("Warning", "Error"))]
    check(load.returncode == 0 and not messages,
          "SUMO loads network + additional file (schema-validated) without warnings or errors",
          f"exit={load.returncode}; " + " | ".join(messages[:5]))

    try:
        traci.start(cmd, label="tls_validation")
    except Exception as exc:  # traci raises several exception types on startup failure
        check(False, "SUMO loads network and additional file", str(exc))
        return

    try:
        version = traci.getVersion()[1]
        check(version.startswith("SUMO 1.28"), "Running SUMO 1.28.x", version)
        for tls_id in TLS_IDS:
            check(traci.trafficlight.getProgram(tls_id) == PROGRAM_ID,
                  f"{tls_id}: active program is {PROGRAM_ID}",
                  f"active={traci.trafficlight.getProgram(tls_id)}")
            # Link index -> (incoming lane, outgoing lane) must match sumolib's mapping.
            runtime = {i: (lk[0][0], lk[0][1]) for i, lk in
                       enumerate(traci.trafficlight.getControlledLinks(tls_id)) if lk}
            static = {i: (c.getFromLane().getID(), c.getToLane().getID())
                      for i, c in controlled_links(net, tls_id).items()}
            check(runtime == static, f"{tls_id}: runtime link indices match sumolib mapping")

        # After simulationStep(), getTime() is the start of the next step, so the
        # state read back is the one applied during the step that just ran.
        step_length = traci.simulation.getDeltaT()
        mismatches = []
        steps = 0
        while traci.simulation.getTime() < SMOKE_END:
            traci.simulationStep()
            steps += 1
            t = traci.simulation.getTime() - step_length
            for tls_id in TLS_IDS:
                actual = traci.trafficlight.getRedYellowGreenState(tls_id)
                expected = expected_state_at(programs[tls_id], t)
                if actual != expected:
                    mismatches.append(f"{tls_id}@{t:.0f}s {actual}!={expected}")
        check(not mismatches, f"Signal states over {SMOKE_END} s ({steps} steps) follow the 70 s plan",
              "; ".join(mismatches[:5]))
    finally:
        traci.close()


def main():
    for path in (NET_FILE, TLS_FILE):
        if not path.is_file():
            print(f"ERROR: missing {path.relative_to(PROJECT_ROOT)}.", file=sys.stderr)
            return 1

    programs = load_programs()
    net = sumolib.net.readNet(str(NET_FILE), withInternal=True, withPrograms=True, withFoes=True)
    for tls_id in TLS_IDS:
        if tls_id in programs:
            validate_intersection(net, tls_id, programs[tls_id])
    validate_in_sumo(net, programs)

    unverified.extend([
        "Vehicle behaviour: that SUMO vehicles actually yield on 'g' links and accept gaps "
        "safely (no vehicles were simulated).",
        "Collision-freedom under traffic: requires a demand scenario and SUMO collision output.",
        "Adequacy of 3 s yellow / 2 s all-red for real vehicle dynamics (only the static "
        "clearance estimate above was computed).",
        "Left-turn performance: permissive lefts in a shared single lane may block straight "
        "traffic behind them under heavy opposing flow (capacity issue, not tested).",
        "Pedestrians and signal coordination (offset=0 everywhere) are out of scope.",
    ])
    section("Not verified automatically (require vehicles / later milestones)")
    for item in unverified:
        print(f"[UNVERIFIED] {item}")

    section("Summary")
    print(f"Checks passed: {results['pass']}, failed: {results['fail']}, "
          f"unverified items: {len(unverified)}")
    if results["fail"]:
        print("\nVALIDATION FAILED")
        return 1
    print("\nVALIDATION PASSED (static and signal-timing checks; see UNVERIFIED items)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
