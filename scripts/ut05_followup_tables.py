"""UT-05 follow-up tables (new files only; existing results are read, never rewritten).

- results/ut05/safety_by_run.csv            collisions, emergency braking/stops, teleports per run
                                             (scenario 2 = emergency medium, 3 = emergency high, 4 = pedestrians)
- results/ut05/emergency/full/holds_by_run.csv   ambulances per run next to green-hold (EXTEND) counts

Both are extracted from raw SUMO XML / per-run CSV now, so the notebook keeps working once the
raw XML is git-ignored.

Usage:  python scripts/ut05_followup_tables.py
"""

import csv
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
R = PROJECT_ROOT / "results" / "ut05"


def write(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {path.relative_to(PROJECT_ROOT)} ({len(rows)} rows)")


def safety(run_dir):
    st = ET.parse(run_dir / "statistics.xml").getroot()
    s, tp = st.find("safety").attrib, st.find("teleports").attrib
    return {"collisions": int(s["collisions"]), "emergency_braking": int(s.get("emergencyBraking", 0)),
            "emergency_stops": int(s["emergencyStops"]), "teleports": int(tp["total"]),
            "teleports_jam": int(tp.get("jam", 0)), "teleports_yield": int(tp.get("yield", 0)),
            "teleports_wrong_lane": int(tp.get("wrongLane", 0))}


def main():
    rows = []
    for scen, label in (("medium", "2 ambulance, medium"), ("high", "3 ambulance, high")):
        for d in sorted((R / "emergency" / "full" / scen).glob("seed_*/*")):
            if (d / "statistics.xml").is_file():
                rows.append({"scenario": label, "level": scen, "seed": int(d.parent.name[5:]), "mode": d.name,
                             **safety(d)})
    for lvl in ("low", "high"):
        for d in sorted((R / "peds" / "full" / lvl).glob("seed_*/*")):
            if (d / "statistics.xml").is_file():
                rows.append({"scenario": f"4 pedestrians, {lvl}", "level": lvl, "seed": int(d.parent.name[5:]),
                             "mode": d.name, **safety(d)})
    if not rows:
        sys.exit("no runs found")
    write(R / "safety_by_run.csv", rows)

    holds = []
    for scen in ("medium", "high"):
        for d in sorted((R / "emergency" / "full" / scen).glob("seed_*/*")):
            f = d / "summary.json"
            if not f.is_file():
                continue
            s = json.loads(f.read_text(encoding="utf-8"))
            trips = ET.parse(d / "tripinfo.xml").getroot()
            amb_done = sum(1 for t in trips.iter("tripinfo") if t.get("vType") == "ambulance")
            with open(d / "emergency_events.csv", encoding="utf-8") as fh:
                ev = list(csv.DictReader(fh))
            amb_seen = len({e["vehicle"] for e in ev})
            amb_held = len({e["vehicle"] for e in ev if e["applied"] == "EXTEND"})
            ext = s.get("emergency_extensions_sent") or 0
            holds.append({"scenario": scen, "seed": int(d.parent.name[5:]), "mode": d.name,
                          "ambulances_scheduled": 8, "ambulances_completed": amb_done,
                          "ambulances_seen_by_agents": amb_seen if d.name == "priority" else None,
                          "ambulances_with_a_hold": amb_held, "green_holds": ext,
                          "holds_per_ambulance": round(ext / amb_done, 2) if amb_done else None,
                          "max_emergency_green_vetoes": s.get("supervisor_vetoes", {}).get("max_emergency_green", 0)})
    write(R / "emergency" / "full" / "holds_by_run.csv", holds)


if __name__ == "__main__":
    main()
