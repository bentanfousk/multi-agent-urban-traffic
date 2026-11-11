"""RL v2 evaluation tables (reads results/ut05/rl_v2/eval/ only). Writes eval_runs.csv, verdicts.csv, behaviour.csv."""

import csv
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pandas as pd

from .report import verdict
from .rl_v2 import RLV2

DEMANDS = ["low", "medium", "high", "asymmetric"]
METRICS = ["veh_wait_mean_s", "veh_time_loss_mean_s", "veh_wait_p95_s", "insertion_delay_mean_s",
           "amb_total_time_s", "amb_stops", "ped_wait_mean_s", "ped_wait_p95_s", "worst_lane_mean_queue_veh",
           "collisions"]


def _p(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def run_row(d, demand, seed, mode):
    s = json.loads((d / "summary.json").read_text(encoding="utf-8"))
    root = ET.parse(d / "tripinfo.xml").getroot()
    veh = [t.attrib for t in root.iter("tripinfo") if t.get("vType") != "ambulance"]
    amb = [t.attrib for t in root.iter("tripinfo") if t.get("vType") == "ambulance"]
    per = [p.attrib for p in root.iter("personinfo")]
    q = pd.read_csv(d / "queue_samples.csv").drop(columns=["sim_time_s", "total"])
    dec = pd.read_csv(d / "decisions.csv")
    green = dec[dec["green_group"].notna()]
    vw = [float(t["waitingTime"]) for t in veh]
    pw = [float(p["waitingTime"]) for p in per]
    v = s.get("supervisor_vetoes", {})
    return {
        "demand": demand, "seed": seed, "mode": mode,
        "veh_trips": len(veh), "veh_wait_mean_s": sum(vw) / len(vw), "veh_wait_p95_s": _p(vw, 0.95),
        "veh_time_loss_mean_s": sum(float(t["timeLoss"]) for t in veh) / len(veh),
        "insertion_delay_mean_s": sum(float(t["departDelay"]) for t in veh) / len(veh),
        "vehicles_waiting_insertion_at_end": s.get("vehicles_waiting_insertion_at_end"),
        "amb_completed": len(amb),
        "amb_total_time_s": (sum(float(t["departDelay"]) + float(t["duration"]) for t in amb) / len(amb)) if amb else None,
        "amb_stops": (sum(int(t["waitingCount"]) for t in amb) / len(amb)) if amb else None,
        "ped_completed": len(per), "ped_wait_mean_s": sum(pw) / len(pw) if pw else None, "ped_wait_p95_s": _p(pw, 0.95),
        "worst_lane_mean_queue_veh": float(q.mean().max()),
        "collisions": s.get("collisions"), "teleports": s.get("teleports"),
        "green_epochs": len(green),
        "switch_rate": (green["applied"] == "SWITCH").sum() / len(green) if len(green) else None,
        "extend_applied": int((dec["applied"] == "EXTEND").sum()),
        "switch_requested": int((dec["requested"] == "SWITCH").sum()),
        "extend_requested": int((dec["requested"] == "EXTEND").sum()),
        "vetoes_total": sum(v.values()), "vetoes": json.dumps(v, sort_keys=True),
        "route_sha256": s.get("route_sha256"),
    }


def analyse():
    root = RLV2 / "eval"
    rows = []
    for d in sorted(root.glob("*/seed_*/*")):
        if (d / "summary.json").is_file() and json.loads((d / "summary.json").read_text())["completed"]:
            rows.append(run_row(d, d.parent.parent.name, int(d.parent.name[5:]), d.name))
    df = pd.DataFrame(rows)
    for (dem, seed), g in df.groupby(["demand", "seed"]):
        if g["route_sha256"].nunique() != 1:
            raise RuntimeError(f"{dem} seed {seed}: modes ran on different files")
    df.to_csv(RLV2 / "eval_runs.csv", index=False)
    v = []
    for base in ["full_rules", "cooperative", "always_switch", "fixed"]:
        for m in METRICS:
            v += [dict(x, comparison="main") for x in verdict(df, m, "rl", base, ["demand"])]
    for abl in ["rl_no_forecast", "rl_no_messages"]:
        for m in METRICS:
            v += [dict(x, comparison="ablation vs rl (full budget)") for x in verdict(df, m, abl, "rl", ["demand"])]
    eq = [m for m in df["mode"].unique() if m.startswith("rl_at")]
    for lab in eq:
        sub = df[df["seed"].isin([50, 51, 52])]
        for abl in ["rl_no_forecast", "rl_no_messages"]:
            for m in METRICS:
                v += [dict(x, comparison=f"ablation vs {lab} (equal training, seeds 50-52)")
                      for x in verdict(sub, m, abl, lab, ["demand"])]
    V = pd.DataFrame(v)
    V.to_csv(RLV2 / "verdicts.csv", index=False)
    beh = df.groupby(["mode", "demand"])[["switch_rate", "extend_applied", "extend_requested", "switch_requested",
                                          "vetoes_total"]].mean().round(3).reset_index()
    beh.to_csv(RLV2 / "behaviour.csv", index=False)
    print(f"{len(df)} evaluation runs analysed; verdict rows {len(V)}")
    return df, V, beh
