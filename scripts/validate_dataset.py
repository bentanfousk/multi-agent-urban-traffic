"""Validate the UT-02 raw and supervised datasets (UT-02, Step 5).

Checks
  A schema        B numerical validity    C timestamps and windows
  D leakage       E scenario coverage     F reproducibility
  G split feasibility, collision traceability and UT-01 baseline integrity
Results are printed and written to data/manifests/validation_report.json.

Usage (from the project root):
    python scripts/validate_dataset.py [--skip-reproduce] [--reproduce-run low_seed42]
"""

import argparse
import json
import math
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from traffic_data import pipeline  # noqa: E402
from traffic_data.datafiles import read_csv, sha256_file, write_json  # noqa: E402
from traffic_data.project import (DATA_DIR, MAPPING_FILE, PROJECT_ROOT, TLS_FILE,  # noqa: E402
                                  load_dataset_config, rel)
from traffic_data.schema import (COLLISION_VALUES, HORIZON_S, LAG_OFFSETS, PREDICTOR_FIELDS,  # noqa: E402
                                 QUALITY_STATUSES, RAW_FIELDS, SCENARIOS, SUPERVISED_FIELDS, TARGET_FIELD)

UT01_COLLISION = {"scenario": "high", "seed": 42, "sumo_time_s": 3546, "junction": "J4",
                  "vehicles": {"high_02049", "high_02180"}, "lane": ":J4_15_0"}
ID_FIELDS = {"run_id", "scenario_id", "seed", "intersection_id", "lane_id", "anchor_time_s", "target_time_s"}
QUALITY_FIELDS = {"collision_affected", "quality_status", "quality_reason"}


class Report:
    def __init__(self):
        self.items = []

    def add(self, status, section, message, detail=""):
        self.items.append({"status": status, "section": section, "message": message, "detail": str(detail)})
        print(f"[{status}] {section}: {message}" + (f" -> {detail}" if detail != "" else ""))

    def check(self, ok, section, message, detail=""):
        self.add("PASS" if ok else "FAIL", section, message, detail)
        return ok

    def counts(self):
        return dict(Counter(i["status"] for i in self.items))


def program_schedule():
    """[(phase index, duration)] of baseline_fixed (identical at J1-J4, offset 0)."""
    logic = next(ET.parse(TLS_FILE).getroot().iter("tlLogic"))
    return [(i, int(float(p.get("duration")))) for i, p in enumerate(logic.iter("phase"))]


def expected_phase(T, schedule):
    """Phase and elapsed at TraCI time T: the state applied during [T-1, T)."""
    cycle = sum(d for _, d in schedule)
    s = (T - 1) % cycle
    for phase, d in schedule:
        if s < d:
            return phase, s + 1
        s -= d
    raise AssertionError("unreachable")


def main():
    parser = argparse.ArgumentParser(description="Validate the UT-02 datasets.")
    parser.add_argument("--data-dir", default=str(DATA_DIR))
    parser.add_argument("--reproduce-run", default="low_seed42", help="run re-collected for the repeat test")
    parser.add_argument("--skip-reproduce", action="store_true")
    parser.add_argument("--report", help="JSON report path (default data/manifests/validation_report.json)")
    args = parser.parse_args()
    rep = Report()
    cfg = load_dataset_config()
    paths = pipeline.layout(args.data_dir)
    report_file = Path(args.report) if args.report else paths["manifests"] / "validation_report.json"
    mapping = json.loads(MAPPING_FILE.read_text(encoding="utf-8"))
    lane_info = {e["lane"]: (j, e["approach_from"], e["group"])
                 for j, m in mapping["intersections"].items() for e in m["incoming_lanes"]}
    schedule = program_schedule()

    # ------------------------------------------------------------------ files
    manifests = pipeline.load_run_manifests(paths)
    raw_all = paths["raw"] / "lane_observations_all.csv"
    sup_file = paths["processed"] / "supervised_lane_30s.csv"
    splits_file = paths["processed"] / "splits.json"
    for f in (raw_all, sup_file, splits_file):
        if not rep.check(f.is_file(), "files", f"{rel(f)} exists"):
            write_json(report_file, {"checks": rep.items})
            return 1
    rep.check(len(manifests) > 0, "files", "Run manifests exist", len(manifests))
    missing_raw = [r for r in manifests if not pipeline.raw_path(paths, r).is_file()]
    rep.check(not missing_raw, "files", "Every run manifest has its raw CSV", missing_raw)
    hash_bad = [r for r, m in manifests.items()
                if sha256_file(pipeline.raw_path(paths, r)) != m["output_file_hashes"][m["raw_file"]]]
    rep.check(not hash_bad, "files", "Raw CSV hashes match their run manifests", hash_bad)

    # ------------------------------------------------------------------ A schema
    try:
        raw_header, raw = read_csv(raw_all)
        sup_header, sup = read_csv(sup_file)
        typed_ok = True
    except ValueError as exc:
        typed_ok = False
        raw, sup, raw_header, sup_header = [], [], [], []
        rep.check(False, "A schema", "Columns parse with their declared types", exc)
    if typed_ok:
        rep.check(True, "A schema", "All values parse with their declared types (int/float/str)")
    rep.check(raw_header == RAW_FIELDS, "A schema", "Raw columns match schema", f"{len(raw_header)} columns")
    rep.check(sup_header == SUPERVISED_FIELDS, "A schema", "Supervised columns match schema",
              f"{len(sup_header)} columns")
    per_run_rows = sum(len(read_csv(pipeline.raw_path(paths, r))[1]) for r in manifests)
    rep.check(per_run_rows == len(raw), "A schema", "Combined raw file equals the sum of per-run files",
              f"{len(raw)} rows")
    for name, rows in (("raw", raw), ("supervised", sup)):
        ids = [f for f in ("run_id", "scenario_id", "seed", "intersection_id", "lane_id") if f in RAW_FIELDS]
        nulls = sum(1 for r in rows for f in ids if r[f] is None)
        rep.check(nulls == 0, "A schema", f"{name}: identifiers are non-null", f"{nulls} nulls")
        bad_lane = sum(1 for r in rows if r["lane_id"] not in lane_info
                       or lane_info[r["lane_id"]][0] != r["intersection_id"]
                       or lane_info[r["lane_id"]][1:] != (r["approach"], r["approach_group"]))
        rep.check(bad_lane == 0, "A schema", f"{name}: lane IDs, intersections and approaches match "
                  "config/intersection_lanes.json", f"{bad_lane} mismatches")
        rep.check(all(r["scenario_id"] in SCENARIOS for r in rows), "A schema", f"{name}: scenario IDs recognized")
        rep.check(all(r["quality_status"] in QUALITY_STATUSES and r["collision_affected"] in COLLISION_VALUES
                      for r in rows), "A schema", f"{name}: quality/collision values are from the allowed sets")
    lanes_seen = {r["lane_id"] for r in raw}
    rep.check(lanes_seen == set(lane_info), "A schema", "Exactly the 16 mapped incoming lanes are observed",
              len(lanes_seen))

    # ------------------------------------------------------------------ B numerical
    valid = [r for r in raw if r["quality_status"] != "invalid"]
    rep.check(all(isinstance(r["queue_count"], int) and r["queue_count"] >= 0 for r in raw), "B numeric",
              "queue_count is an integer >= 0")
    rep.check(all(isinstance(r["vehicle_count"], int) and r["vehicle_count"] >= 0 for r in raw), "B numeric",
              "vehicle_count is an integer >= 0")
    rep.check(all(r["queue_count"] <= r["vehicle_count"] for r in valid), "B numeric",
              "queue_count <= vehicle_count for valid observations")
    rep.check(all((r["mean_speed_mps"] is None) == (r["vehicle_count"] == 0) for r in raw), "B numeric",
              "mean speed is null exactly when the lane is empty (SUMO sentinel removed)")
    speeds = [r["mean_speed_mps"] for r in raw if r["mean_speed_mps"] is not None]
    rep.check(all(math.isfinite(v) and 0 <= v <= 20 for v in speeds), "B numeric",
              "mean speeds are finite and within [0, 20] m/s", f"max {max(speeds, default=None)}")
    sentinel = sum(1 for r in raw if r["vehicle_count"] == 0 and r["mean_speed_mps"] == 13.89)
    rep.check(sentinel == 0, "B numeric", "No empty-lane 13.89 m/s sentinel stored", sentinel)
    rep.check(all(r["arrivals_10s"] >= 0 for r in raw), "B numeric", "arrivals_10s >= 0")
    phase_bad = [(r["run_id"], r["intersection_id"], r["sim_time_s"]) for r in raw
                 if (r["tls_phase_index"], r["phase_elapsed_s"]) != expected_phase(r["sim_time_s"], schedule)]
    rep.check(not phase_bad, "B numeric", "Phase index and elapsed time agree with the baseline_fixed "
              "schedule at every observation", f"{len(phase_bad)} mismatches {phase_bad[:3]}")
    invalid = sum(1 for r in raw if r["quality_status"] == "invalid")
    rep.add("INFO", "B numeric", "Raw observations flagged invalid", invalid)

    # ------------------------------------------------------------------ C timestamps
    rep.check(all(r["sim_time_s"] % cfg["sampling_interval_s"] == 0 for r in raw), "C timestamps",
              "All raw timestamps are multiples of 10 s")
    keys = Counter((r["run_id"], r["lane_id"], r["sim_time_s"]) for r in raw)
    rep.check(max(keys.values(), default=0) == 1, "C timestamps", "No duplicate run/lane/timestamp keys")
    series = defaultdict(dict)
    for r in raw:
        series[(r["run_id"], r["lane_id"])][r["sim_time_s"]] = r
    incomplete_series = []
    for (run_id, lane), by_t in series.items():
        m = manifests[run_id]
        expected_t = set(range(m["simulation_start_s"] + cfg["sampling_interval_s"],
                               int(m["expected_end_time_s"]) + 1, cfg["sampling_interval_s"]))
        if m["completion_status"] == "completed" and set(by_t) != expected_t:
            incomplete_series.append((run_id, lane))
    rep.check(not incomplete_series, "C timestamps", "Completed runs have every 10 s sample from 10 s to the "
              "horizon on every lane", incomplete_series[:3])
    rep.check(all(s["target_time_s"] - s["anchor_time_s"] == HORIZON_S for s in sup), "C timestamps",
              "target_time_s - anchor_time_s == 30 for every sample")
    lag_bad = label_bad = anchor_bad = 0
    for s in sup:
        by_t = series[(s["run_id"], s["lane_id"])]
        t = s["anchor_time_s"]
        for k, off in enumerate(LAG_OFFSETS):
            o = by_t.get(t - off)
            if (o is None or o["queue_count"] != s[f"queue_lag_{k}"]
                    or o["vehicle_count"] != s[f"vehicle_count_lag_{k}"]
                    or o["mean_speed_mps"] != s[f"mean_speed_lag_{k}"]):
                lag_bad += 1
        lab = by_t.get(t + HORIZON_S)
        if lab is None or lab["queue_count"] != s[TARGET_FIELD]:
            label_bad += 1
        a = by_t[t]
        if (a["tls_phase_index"], a["phase_elapsed_s"], a["arrivals_10s"]) != \
                (s["tls_phase_index"], s["phase_elapsed_s"], s["arrivals_10s"]):
            anchor_bad += 1
    rep.check(lag_bad == 0, "C timestamps", "Every lag k equals the raw value at exactly anchor - 10k "
              "(k = 0..12) in the same run and lane", f"{lag_bad} mismatches")
    rep.check(label_bad == 0, "C timestamps", "Every label equals the raw queue at exactly anchor + 30",
              f"{label_bad} mismatches")
    rep.check(anchor_bad == 0, "C timestamps", "Phase, phase elapsed and arrivals come from the anchor row")
    per_lane = Counter((s["run_id"], s["lane_id"]) for s in sup)
    bad_counts = {}
    for (run_id, lane), n in per_lane.items():
        m = manifests[run_id]
        end = int(m["expected_end_time_s"])
        expected = (end - HORIZON_S - (cfg["sampling_interval_s"] + LAG_OFFSETS[-1])) // cfg["sampling_interval_s"] + 1
        if m["completion_status"] == "completed" and n != expected:
            bad_counts[(run_id, lane)] = n
    anchors = sorted({s["anchor_time_s"] for s in sup})
    rep.check(not bad_counts, "C timestamps", "Completed runs have the full anchor range on every lane",
              f"anchors {anchors[0] if anchors else None}..{anchors[-1] if anchors else None}, "
              f"{len(anchors)} per lane")

    # ------------------------------------------------------------------ D leakage
    predictors = [c for c in SUPERVISED_FIELDS if c not in ID_FIELDS | QUALITY_FIELDS | {TARGET_FIELD}]
    rep.check(sorted(predictors) == sorted(PREDICTOR_FIELDS), "D leakage",
              "Predictor columns are exactly the lag features plus anchor-time features",
              f"{len(predictors)} predictors")
    rep.check(not any("future" in c or "target" in c or "t_plus" in c for c in predictors), "D leakage",
              "No predictor column refers to a future quantity")
    rep.check(lag_bad == 0 and anchor_bad == 0, "D leakage",
              "All predictor values were measured at or before the anchor (verified against raw data above)")
    splits = json.loads(splits_file.read_text(encoding="utf-8"))["assignment"]
    rep.check(set(splits) == set(manifests), "D leakage", "Every run has exactly one split assignment")
    rep.check({s["run_id"] for s in sup} <= set(splits) and "unassigned" not in splits.values(),
              "D leakage", "Every sample's run is assigned to train, validation or test")
    sample_split = Counter((s["run_id"], splits[s["run_id"]]) for s in sup)
    rep.check(len({r for r, _ in sample_split}) == len(sample_split), "D leakage",
              "Split groups are complete runs (no run_id in two splits)")

    # ------------------------------------------------------------------ E coverage
    runs_by_scen = defaultdict(list)
    for r, m in manifests.items():
        runs_by_scen[m["scenario_id"]].append(m["seed"])
    for scen in cfg["scenarios"]:
        rep.check(sorted(runs_by_scen[scen]) == sorted(cfg["seeds"]), "E coverage",
                  f"{scen}: one run per planned seed", sorted(runs_by_scen[scen]))
    rep.check(len(set(manifests)) == len(cfg["scenarios"]) * len(cfg["seeds"]), "E coverage",
              "Run IDs are unique and the plan is complete", len(manifests))
    status = Counter(m["completion_status"] for m in manifests.values())
    rep.check(status == Counter({"completed": len(manifests)}), "E coverage",
              "All runs completed (none silently treated as complete)", dict(status))
    rep.add("INFO", "E coverage", "Supervised samples per scenario",
            dict(sorted(Counter(s["scenario_id"] for s in sup).items())))
    rep.add("INFO", "E coverage", "Supervised samples per intersection",
            dict(sorted(Counter(s["intersection_id"] for s in sup).items())))
    per_lane_total = Counter(s["lane_id"] for s in sup)
    rep.check(len(set(per_lane_total.values())) == 1, "E coverage", "Every lane has the same sample count",
              f"{len(per_lane_total)} lanes x {next(iter(per_lane_total.values()), 0)}")

    # ------------------------------------------------------------------ F reproducibility
    for r, m in manifests.items():
        if m["seed"] == 42:
            ut01 = PROJECT_ROOT / "routes" / f"{m['scenario_id']}.rou.xml"
            rep.check(sha256_file(PROJECT_ROOT / m["route_file"]) == sha256_file(ut01), "F reproducibility",
                      f"{r}: route file identical to UT-01 {rel(ut01)}")
    if args.skip_reproduce:
        rep.add("UNVERIFIED", "F reproducibility", "Repeat run skipped (--skip-reproduce)")
    else:
        m = manifests[args.reproduce_run]
        with tempfile.TemporaryDirectory() as tmp:
            again = pipeline.run_collection(m["scenario_id"], m["seed"], cfg["collision_policy"], data_dir=tmp,
                                            run_id=args.reproduce_run)
            a = pipeline.raw_path(paths, args.reproduce_run)
            b = pipeline.raw_path(pipeline.layout(tmp), args.reproduce_run)
            rep.check(again["completion_status"] == "completed" and sha256_file(a) == sha256_file(b),
                      "F reproducibility", f"Re-collecting {args.reproduce_run} reproduces the raw CSV byte for byte",
                      sha256_file(b)[:16])
            norm_a = {k: v for k, v in m["output_file_hashes"].items() if "normalized" in k}
            norm_b = {k.replace(rel(Path(tmp)), "data"): v for k, v in again["output_file_hashes"].items()
                      if "normalized" in k}
            rep.check(sorted(norm_a.values()) == sorted(norm_b.values()), "F reproducibility",
                      "Normalized SUMO outputs (tripinfo, summary, statistics, collisions) are identical")

    # ------------------------------------------------------------------ G splits
    split_runs = defaultdict(Counter)
    split_samples = Counter()
    for r, sp in splits.items():
        split_runs[sp][manifests[r]["scenario_id"]] += 1
    for s in sup:
        split_samples[splits[s["run_id"]]] += 1
    for sp in ("train", "validation", "test"):
        rep.check(all(split_runs[sp][sc] >= 1 for sc in cfg["scenarios"]), "G splits",
                  f"{sp}: every scenario represented", dict(split_runs[sp]))
    rep.add("INFO", "G splits", "Samples per split", dict(split_samples))
    rep.add("UNVERIFIED", "G splits", "Statistical reliability of the split",
            f"only {len(cfg['seeds'])} independent runs per scenario; validation and test contain one run "
            "per scenario each")

    # ------------------------------------------------------------------ collisions
    collisions = [(r, e) for r, m in manifests.items() for e in m["collision_events"]]
    rep.check(all(m["collision_information"].startswith("verified") for m in manifests.values()),
              "collision", "Collision information verified (TraCI = collision-output) for every run",
              [r for r, m in manifests.items() if not m["collision_information"].startswith("verified")])
    known = [e for r, e in collisions if r == "high_seed42"]
    match = any(e["sumo_step_time_s"] == UT01_COLLISION["sumo_time_s"] and e["junction"] == UT01_COLLISION["junction"]
                and {e["collider"], e["victim"]} == UT01_COLLISION["vehicles"] and e["lane"] == UT01_COLLISION["lane"]
                for e in known)
    rep.check(match, "collision", "UT-01 collision (high, seed 42, t=3546 s, J4, high_02049/high_02180) "
              "is reproduced in high_seed42", known)
    rep.add("INFO", "collision", "Collision events across all runs",
            [(r, e["sumo_step_time_s"], e["junction"], e["collider"], e["victim"]) for r, e in collisions])
    event_ids = {e["event_id"] for _, e in collisions}
    flagged = [r for r in raw if r["collision_affected"] == "true"]
    untraced = [r for r in flagged if not any(eid in r["quality_reason"] for eid in event_ids)]
    rep.check(not untraced, "collision", "Every collision-affected observation names its source event",
              f"{len(flagged)} flagged, {len(untraced)} untraced")
    no_coll_runs = {r for r, m in manifests.items() if m["collision_detected"] is False}
    rep.check(all(r["collision_affected"] == "false" for r in raw if r["run_id"] in no_coll_runs),
              "collision", "Runs verified collision-free contain no collision-affected observations")
    unknown_runs = {r for r, m in manifests.items() if m["collision_detected"] is None}
    rep.check(all(r["run_id"] in unknown_runs for r in raw if r["collision_affected"] == "unknown")
              and all(r["collision_affected"] == "unknown" for r in raw if r["run_id"] in unknown_runs),
              "collision", "'unknown' collision status occurs exactly in runs without collision information",
              sorted(unknown_runs))

    # ------------------------------------------------------------------ UT-01 baseline
    ut01 = json.loads((PROJECT_ROOT / "docs" / "reproducibility_manifest.json").read_text(encoding="utf-8"))
    recorded = {**ut01["file_sha256"]["network"], **ut01["file_sha256"]["config"],
                **ut01["file_sha256"]["scenarios"], **ut01["file_sha256"]["routes"]}
    changed = [p for p, h in recorded.items() if sha256_file(PROJECT_ROOT / p) != h]
    rep.check(not changed, "UT-01", "UT-01 network, signal, config, scenario and route files are unchanged "
              "(hashes from docs/reproducibility_manifest.json)", changed or f"{len(recorded)} files")

    counts = rep.counts()
    print(f"\nPASS: {counts.get('PASS', 0)}, FAIL: {counts.get('FAIL', 0)}, "
          f"UNVERIFIED: {counts.get('UNVERIFIED', 0)}, INFO: {counts.get('INFO', 0)}")
    write_json(report_file, {"counts": counts, "checks": rep.items})
    return 1 if counts.get("FAIL") else 0


if __name__ == "__main__":
    sys.exit(main())
