"""UT-05 result aggregation (reads only files produced by UT-05 runs)."""

import csv
import json
import statistics
import xml.etree.ElementTree as ET
from pathlib import Path

AMB_TYPE = "ambulance"
EVENT_TAIL_S = 60     # the event window extends 60 s after the ambulance leaves (holds disturb the next cycle)


def _write(path, rows):
    if not rows:
        return
    keys = list(rows[0])
    for r in rows[1:]:
        keys += [k for k in r if k not in keys]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, keys)
        w.writeheader()
        w.writerows(rows)


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 4) if xs else None


def _pct(xs, q):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 3)


def trips(run_dir):
    root = ET.parse(Path(run_dir) / "tripinfo.xml").getroot()
    return [t.attrib for t in root.iter("tripinfo")]


def ambulance_rows(run_dir):
    return [{"vehicle": t["id"], "depart": float(t["depart"]), "arrival": float(t["arrival"]),
             "travel_time_s": float(t["duration"]), "stops": int(t["waitingCount"]),
             "time_stopped_s": float(t["waitingTime"]), "time_loss_s": float(t["timeLoss"]),
             "depart_delay_s": float(t["departDelay"])}
            for t in trips(run_dir) if t.get("vType") == AMB_TYPE]


def event_epochs(run_dir, windows):
    """Agent-epoch rows of decisions.csv inside any ambulance window."""
    out = []
    with open(Path(run_dir) / "decisions.csv", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            t = int(r["sim_time_s"])
            if any(a <= t <= b for a, b in windows):
                out.append(r)
    return out


def emergency_run_row(run_dir, scenario, seed, mode):
    s = json.loads((Path(run_dir) / "summary.json").read_text(encoding="utf-8"))
    amb = ambulance_rows(run_dir)
    others = [t for t in trips(run_dir) if t.get("vType") != AMB_TYPE]
    windows = [(a["depart"], a["arrival"] + EVENT_TAIL_S) for a in amb]
    ev = event_epochs(run_dir, windows)
    fb = [r for r in ev if r["fallback_reason"].startswith("forecast_")]
    unsupported = [r for r in ev if r["forecast_status"] == "UNSUPPORTED_SIGNAL_STATE"]
    return {
        "scenario": scenario, "seed": seed, "mode": mode,
        "amb_completed": len(amb), "amb_travel_time_s": _mean([a["travel_time_s"] for a in amb]),
        "amb_stops": _mean([a["stops"] for a in amb]), "amb_time_stopped_s": _mean([a["time_stopped_s"] for a in amb]),
        "amb_time_loss_s": _mean([a["time_loss_s"] for a in amb]),
        "amb_depart_delay_s": _mean([a["depart_delay_s"] for a in amb]),
        "others_trips": len(others),
        "others_mean_time_loss_s": _mean([float(t["timeLoss"]) for t in others]),
        "others_mean_waiting_s": _mean([float(t["waitingTime"]) for t in others]),
        "emergency_holds": s.get("emergency_extensions_sent"),
        "switches_applied": s.get("switches_applied"),
        "event_agent_epochs": len(ev),
        "event_forecast_fallback_pct": round(100 * len(fb) / len(ev), 2) if ev else None,
        "event_unsupported_pct": round(100 * len(unsupported) / len(ev), 2) if ev else None,
        "run_forecast_valid_pct_after_warmup": s.get("forecast_valid_pct_after_warmup"),
        "teleports": s.get("teleports"), "collisions": s.get("collisions"),
        "emergency_stops": s.get("emergency_stops"),
        "vetoes": json.dumps(s.get("supervisor_vetoes", {}), sort_keys=True),
        "verification_failures": len(s.get("supervisor_verification_failures", [])),
        "route_sha256": s.get("route_sha256"), "wall_clock_s": s.get("wall_clock_s"),
    }


def aggregate(rows, keys, by=("scenario", "mode"), metrics=None):
    groups = {}
    for r in rows:
        groups.setdefault(tuple(r[k] for k in by), []).append(r)
    out = []
    for key, grp in groups.items():
        row = dict(zip(by, key), n_seeds=len(grp))
        for m in metrics or keys:
            vals = [r[m] for r in grp if isinstance(r.get(m), (int, float))]
            row[f"{m}_mean"] = round(statistics.mean(vals), 3) if vals else None
            row[f"{m}_min"] = min(vals) if vals else None
            row[f"{m}_max"] = max(vals) if vals else None
        out.append(row)
    return out


def paired(rows, baseline, metrics, by=("scenario",)):
    out = []
    for r in rows:
        if r["mode"] == baseline:
            continue
        b = next((x for x in rows if x["mode"] == baseline and x["seed"] == r["seed"]
                  and all(x[k] == r[k] for k in by)), None)
        if b is None:
            continue
        out.append({**{k: r[k] for k in by}, "seed": r["seed"], "mode": r["mode"], "baseline": baseline,
                    **{f"delta_{m}": (round(r[m] - b[m], 3) if r[m] is not None and b[m] is not None else None)
                       for m in metrics}})
    return out


EMERGENCY_METRICS = ["amb_travel_time_s", "amb_stops", "amb_time_stopped_s", "amb_time_loss_s",
                     "others_mean_time_loss_s", "others_mean_waiting_s", "emergency_holds", "switches_applied",
                     "event_forecast_fallback_pct", "event_unsupported_pct", "teleports", "collisions"]


def summarise_emergency(root, scenarios, seeds, modes, routes, failures):
    root = Path(root)
    rows, amb_rows = [], []
    for scenario in scenarios:
        for seed in seeds:
            for mode in modes:
                d = root / scenario / f"seed_{seed}" / mode
                f = d / "summary.json"
                if not f.is_file() or not json.loads(f.read_text(encoding="utf-8")).get("completed"):
                    continue
                rows.append(emergency_run_row(d, scenario, seed, mode))
                amb_rows += [{"scenario": scenario, "seed": seed, "mode": mode, **a} for a in ambulance_rows(d)]
    for (scenario, seed) in {(r["scenario"], r["seed"]) for r in rows}:
        hashes = {r["route_sha256"] for r in rows if r["scenario"] == scenario and r["seed"] == seed}
        if len(hashes) != 1:
            raise RuntimeError(f"{scenario} seed {seed}: modes ran on different route files")
    _write(root / "runs.csv", rows)
    _write(root / "ambulances.csv", amb_rows)
    _write(root / "by_scenario_mode.csv", aggregate(rows, EMERGENCY_METRICS, metrics=EMERGENCY_METRICS))
    _write(root / "paired_vs_cooperative.csv", paired(rows, "cooperative", EMERGENCY_METRICS))
    (root / "experiment_manifest.json").write_text(json.dumps({
        "scenarios": scenarios, "seeds": seeds, "modes": modes, "routes": routes, "completed_runs": len(rows),
        "failures": failures, "event_window": f"[ambulance depart, arrival + {EVENT_TAIL_S} s], all 4 agents"},
        indent=2), encoding="utf-8")
    return rows


# ---------------------------------------------------------------------------- pedestrians
def persons(run_dir):
    root = ET.parse(Path(run_dir) / "tripinfo.xml").getroot()
    return [p.attrib for p in root.iter("personinfo")]


def ped_run_row(run_dir, level, seed, variant):
    run_dir = Path(run_dir)
    s = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
    ps = persons(run_dir)
    pw = [float(p["waitingTime"]) for p in ps]
    pl = [float(p["timeLoss"]) for p in ps]
    stats = ET.parse(run_dir / "statistics.xml").getroot()
    safety = stats.find("safety").attrib
    vt = trips(run_dir)
    return {
        "ped_level": level, "seed": seed, "mode": variant,
        "persons_completed": len(ps), "persons_loaded": int(stats.find("persons").get("loaded")),
        "ped_wait_mean_s": _mean(pw), "ped_wait_p95_s": _pct(pw, 0.95), "ped_wait_max_s": max(pw) if pw else None,
        "ped_time_loss_mean_s": _mean(pl), "ped_time_loss_p95_s": _pct(pl, 0.95),
        "veh_trips": len(vt), "veh_wait_mean_s": _mean([float(t["waitingTime"]) for t in vt]),
        "veh_time_loss_mean_s": _mean([float(t["timeLoss"]) for t in vt]),
        "switches_applied": s.get("switches_applied"),
        "ped_on_crossing_vetoes": s.get("supervisor_vetoes", {}).get("ped_on_crossing", 0),
        "ped_min_green_vetoes": s.get("supervisor_vetoes", {}).get("ped_min_green", 0),
        "cuts_with_peds_on_crossing": s.get("cuts_with_peds_on_crossing"),
        "collisions": int(safety.get("collisions", 0)), "emergency_stops": int(safety.get("emergencyStops", 0)),
        "emergency_braking": int(safety.get("emergencyBraking", 0)), "teleports": s.get("teleports"),
        "forecast_valid_pct_after_warmup": s.get("forecast_valid_pct_after_warmup"),
        "vetoes": json.dumps(s.get("supervisor_vetoes", {}), sort_keys=True),
        "route_sha256": s.get("route_sha256"), "wall_clock_s": s.get("wall_clock_s"),
    }


PED_METRICS = ["ped_wait_mean_s", "ped_wait_p95_s", "ped_wait_max_s", "ped_time_loss_mean_s", "veh_wait_mean_s",
               "veh_time_loss_mean_s", "switches_applied", "ped_on_crossing_vetoes", "ped_min_green_vetoes",
               "cuts_with_peds_on_crossing", "collisions", "emergency_stops", "emergency_braking", "teleports",
               "forecast_valid_pct_after_warmup", "persons_completed"]


def summarise_peds(root, levels, seeds, variants, manifest, failures):
    root = Path(root)
    rows = []
    for level in levels:
        for seed in seeds:
            for v in variants:
                d = root / level / f"seed_{seed}" / v
                f = d / "summary.json"
                if f.is_file() and json.loads(f.read_text(encoding="utf-8")).get("completed"):
                    rows.append(ped_run_row(d, level, seed, v))
    for key in {(r["ped_level"], r["seed"]) for r in rows}:
        if len({r["route_sha256"] for r in rows if (r["ped_level"], r["seed"]) == key}) != 1:
            raise RuntimeError(f"{key}: variants ran on different route files")
    _write(root / "runs.csv", rows)
    _write(root / "by_level_mode.csv", aggregate(rows, PED_METRICS, by=("ped_level", "mode"), metrics=PED_METRICS))
    _write(root / "paired_vs_cooperative.csv", paired(rows, "cooperative", PED_METRICS, by=("ped_level",)))
    (root / "experiment_manifest.json").write_text(json.dumps({
        "levels": levels, "seeds": seeds, "variants": variants, "routes": manifest, "completed_runs": len(rows),
        "failures": failures}, indent=2), encoding="utf-8")
    return rows
