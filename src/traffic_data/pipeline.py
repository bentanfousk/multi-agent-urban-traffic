"""UT-02 pipeline operations shared by the command-line scripts."""

import json
from collections import Counter, defaultdict
from pathlib import Path

from . import features
from .collector import collect_run
from .datafiles import read_csv, sha256_file, write_csv, write_json
from .project import DATA_DIR, rel, ut01_routes, ut01_runner
from .schema import QUALITY_STATUSES, RAW_FIELDS, SUPERVISED_FIELDS


class OutputExistsError(Exception):
    pass


def layout(data_dir=DATA_DIR):
    data_dir = Path(data_dir)
    return {
        "routes": data_dir / "routes",
        "raw": data_dir / "raw",
        "runs": data_dir / "raw" / "runs",
        "processed": data_dir / "processed",
        "manifests": data_dir / "manifests",
        "run_manifests": data_dir / "manifests" / "runs",
    }


def raw_path(paths, run_id):
    return paths["raw"] / f"{run_id}_lane_observations.csv"


def route_path(paths, scenario, seed):
    return paths["routes"] / f"{scenario}_seed{seed}.rou.xml"


def run_collection(scenario, seed, collision_policy, data_dir=DATA_DIR, run_id=None, end_s=None,
                   overwrite=False):
    """Generate routes, collect one run and write its raw CSV and manifest. Returns the manifest."""
    paths = layout(data_dir)
    run_id = run_id or f"{scenario}_seed{seed}" + (f"_end{end_s}" if end_s is not None else "")
    raw_file = raw_path(paths, run_id)
    manifest_file = paths["run_manifests"] / f"{run_id}.json"
    if not overwrite and (raw_file.exists() or manifest_file.exists()):
        raise OutputExistsError(f"{rel(raw_file)} or {rel(manifest_file)} exists; use --overwrite")

    route_file = route_path(paths, scenario, seed)
    route_file.parent.mkdir(parents=True, exist_ok=True)  # UT-01 generator creates one level only
    ut01_routes.generate(scenario, seed, route_file)
    rows, manifest = collect_run(scenario, seed, route_file, paths["runs"] / run_id, run_id,
                                 collision_policy, end_s=end_s)
    write_csv(raw_file, RAW_FIELDS, rows)
    manifest["raw_file"] = rel(raw_file)
    manifest["output_file_hashes"] = {rel(raw_file): sha256_file(raw_file)}
    for name in ("tripinfo.xml", "summary.xml", "statistics.xml", "collisions.xml"):
        f = paths["runs"] / run_id / name
        if f.is_file():
            # SUMO outputs without timestamps/wall-clock fields (UT-01 normalization).
            manifest["output_file_hashes"][rel(f) + " (normalized)"] = ut01_runner.normalized_hash(f)
    write_json(manifest_file, manifest)
    return manifest


def load_run_manifests(paths):
    manifests = {}
    for f in sorted(paths["run_manifests"].glob("*.json")):
        manifests[f.stem] = json.loads(f.read_text(encoding="utf-8"))
    return manifests


def assign_splits(run_manifests, split_config):
    """Run-level split by seed (scenario-stratified). Runs with an unlisted seed are unassigned."""
    by_seed = {}
    for name in ("train", "validation", "test"):
        for seed in split_config[f"{name}_seeds"]:
            if seed in by_seed:
                raise ValueError(f"seed {seed} is assigned to two splits")
            by_seed[seed] = name
    return {run_id: by_seed.get(m["seed"], "unassigned") for run_id, m in sorted(run_manifests.items())}


def build_dataset(dataset_config, data_dir=DATA_DIR, run_ids=None):
    """Combine raw run files, build supervised samples, splits and summary. Returns the summary."""
    paths = layout(data_dir)
    manifests = load_run_manifests(paths)
    if run_ids is not None:
        manifests = {r: m for r, m in manifests.items() if r in run_ids}
    if not manifests:
        raise ValueError(f"no run manifests in {rel(paths['run_manifests'])}")

    raw_rows = []
    for run_id, m in sorted(manifests.items()):
        header, rows = read_csv(raw_path(paths, run_id))
        if header != RAW_FIELDS:
            raise ValueError(f"{run_id}: raw header does not match schema")
        raw_rows.extend(rows)
    raw_rows.sort(key=lambda r: (r["run_id"], r["sim_time_s"], r["intersection_id"], r["lane_id"]))
    samples, build_stats = features.build_samples(raw_rows, horizon_s=dataset_config["horizon_s"])

    raw_all = paths["raw"] / "lane_observations_all.csv"
    supervised = paths["processed"] / "supervised_lane_30s.csv"
    write_csv(raw_all, RAW_FIELDS, raw_rows)
    write_csv(supervised, SUPERVISED_FIELDS, samples)
    splits = assign_splits(manifests, dataset_config["split"])
    write_json(paths["processed"] / "splits.json", {
        "unit": "run_id", "strategy": dataset_config["split"]["strategy"], "assignment": splits})

    per_run = Counter(s["run_id"] for s in samples)
    per_split_scenario = defaultdict(Counter)
    for run_id, split in splits.items():
        per_split_scenario[split][manifests[run_id]["scenario_id"]] += 1
    summary = {
        "runs": len(manifests),
        "scenarios": sorted({m["scenario_id"] for m in manifests.values()}),
        "seeds": sorted({m["seed"] for m in manifests.values()}),
        "raw_observations": len(raw_rows),
        "supervised_samples": len(samples),
        "discarded_windows": {k: v for k, v in build_stats.items() if k != "samples"},
        "samples_per_run": dict(sorted(per_run.items())),
        "samples_per_scenario": dict(sorted(Counter(s["scenario_id"] for s in samples).items())),
        "raw_quality_status": {s: sum(r["quality_status"] == s for r in raw_rows) for s in QUALITY_STATUSES},
        "sample_quality_status": {s: sum(x["quality_status"] == s for x in samples) for s in QUALITY_STATUSES},
        "sample_collision_affected": dict(sorted(Counter(s["collision_affected"] for s in samples).items())),
        "runs_per_split_and_scenario": {k: dict(sorted(v.items())) for k, v in sorted(per_split_scenario.items())},
        "files": {rel(f): sha256_file(f) for f in (raw_all, supervised, paths["processed"] / "splits.json")},
    }
    write_json(paths["processed"] / "dataset_summary.json", summary)
    write_json(paths["manifests"] / "ut02_runs.json", {"runs": manifests})
    return summary
