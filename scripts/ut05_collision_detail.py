"""UT-05 audit: one row per SUMO collision in scenario 3 (emergency, high demand, all modes) and in the
pedestrian runs (all modes, both levels) -> results/ut05/collisions_detail.csv

For each collision: seed, mode, time, junction, both vehicles (id, vType), the movement each was making
through that junction (from its route + the compiled net's connection table: direction r/s/l and TLS link
index), whether a permissive left turn is involved, the signal phase at that time, and every agent command
(SWITCH / EXTEND / emergency pre-emption) applied at that junction in the previous 15 s (decisions.csv).

Usage:  python scripts/ut05_collision_detail.py
"""

import csv
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
R = PROJECT_ROOT / "results" / "ut05"
NETS = {"base": PROJECT_ROOT / "network" / "urban.net.xml",
        "peds": PROJECT_ROOT / "network" / "ut05_peds" / "urban_peds.net.xml"}
PHASE_NAMES = ["NS_green", "NS_yellow", "all_red_1", "EW_green", "EW_yellow", "all_red_2"]
WINDOW_S = 15
DIR = {"l": "left (permissive)", "s": "straight", "r": "right"}


def connections(net):
    out = {}
    for c in ET.parse(net).getroot().iter("connection"):
        if c.get("tl") and not c.get("from").startswith(":"):
            out[(c.get("from"), c.get("to"))] = (c.get("dir"), int(c.get("linkIndex")))
    return out


def routes(files):
    r = {}
    for f in files:
        for v in ET.parse(f).getroot().iter("vehicle"):
            rt = v.find("route")
            if rt is not None:
                r[v.get("id")] = rt.get("edges").split()
    return r


def movement(vid, junction, route_of, conns):
    if vid.startswith("ped"):
        return "pedestrian", None, None
    edges = route_of.get(vid)
    if not edges:
        return "unknown", None, None
    for a, b in zip(edges, edges[1:]):
        if a.endswith(f"_to_{junction}") and b.startswith(f"{junction}_to_"):
            d, k = conns[(a, b)]
            return f"{a.split('_to_')[0]}->{b.split('_to_')[1]} {DIR[d]}", d, k
    return "not via this junction", None, None


def phase_at(run_dir, t, junction):
    with open(run_dir / "phase_trace.csv", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    idx = next(i for i, r in enumerate(rows) if int(r["sim_time_s"]) == t)
    ph = int(rows[idx][junction])
    k = idx
    while k > 0 and int(rows[k - 1][junction]) == ph:
        k -= 1
    return ph, PHASE_NAMES[ph], t - int(rows[k]["sim_time_s"]) + 1


def actions(run_dir, junction, t):
    out = []
    with open(run_dir / "decisions.csv", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r["agent"] == junction and t - WINDOW_S <= int(r["sim_time_s"]) <= t and r["applied"] in ("SWITCH", "EXTEND"):
                out.append((int(r["sim_time_s"]), r["applied"], r["policy_reason"]))
    return out


def run_dirs():
    for d in sorted((R / "emergency" / "full" / "high").glob("seed_*/*")):
        yield "3 ambulance, high", "high", d, "base"
    for lvl in ("low", "high"):
        for d in sorted((R / "peds" / "full" / lvl).glob("seed_*/*")):
            yield f"4 pedestrians, {lvl}", lvl, d, "peds"


def main():
    import json
    conns = {k: connections(v) for k, v in NETS.items()}
    rows = []
    for scenario, level, d, net in run_dirs():
        f = d / "collisions.xml"
        if not f.is_file():
            continue
        cols = list(ET.parse(f).getroot().iter("collision"))
        if not cols:
            continue
        summ = json.loads((d / "summary.json").read_text(encoding="utf-8"))
        route_of = routes([PROJECT_ROOT / p for p in summ["route_files"]])
        for c in cols:
            t = int(float(c.get("time")))
            lane = c.get("lane")
            j = lane[1:].rsplit("_", 2)[0] if lane.startswith(":") else lane.rsplit("_", 1)[0].split("_to_")[-1]
            cm, cd, ck = movement(c.get("collider"), j, route_of, conns[net])
            vm, vd, vk = movement(c.get("victim"), j, route_of, conns[net])
            ph, name, since = phase_at(d, t, j)
            acts = actions(d, j, t)
            rows.append({
                "scenario": scenario, "level": level, "seed": int(d.parent.name[5:]), "mode": d.name, "time_s": t,
                "junction": j, "lane": lane, "type": c.get("type"),
                "collider": c.get("collider"), "collider_type": c.get("colliderType"), "collider_movement": cm,
                "collider_link": ck, "collider_speed": c.get("colliderSpeed"),
                "victim": c.get("victim"), "victim_type": c.get("victimType"), "victim_movement": vm,
                "victim_link": vk, "victim_speed": c.get("victimSpeed"),
                "permissive_left_involved": "l" in (cd, vd),
                "phase_at_collision": name, "s_into_phase": since,
                "agent_actions_prev_15s": "; ".join(f"{a}@{s} ({why})" for s, a, why in acts),
                "switch_prev_15s": any(a == "SWITCH" for _, a, _ in acts),
                "extend_prev_15s": any(a == "EXTEND" for _, a, _ in acts),
                "emergency_preempt_prev_15s": any(why.startswith("emergency_preempt") for _, _, why in acts),
            })
    if not rows:
        sys.exit("no collisions found")
    out = R / "collisions_detail.csv"
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {out.relative_to(PROJECT_ROOT)} ({len(rows)} collisions)")


if __name__ == "__main__":
    main()
