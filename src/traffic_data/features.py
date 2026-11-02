"""Temporal windows and labels for the UT-02 supervised dataset.

For an anchor time t on lane l of run r:
    predictors: queue / vehicle_count / mean_speed at t - 10*k for k = 0..12
                (lag_0 = t ... lag_12 = t - 120), plus phase, phase elapsed
                and arrivals at t
    label:      queue_count at exactly t + 30
Every timestamp is looked up by exact value inside one (run, lane) series;
there is no nearest-neighbour matching and no row-offset arithmetic, so a
missing sample removes every window that needs it.
"""

from collections import Counter

from . import quality
from .schema import HORIZON_S, LAG_OFFSETS, SUPERVISED_FIELDS


def index_series(rows):
    """{(run_id, lane_id): {sim_time_s: row}}; raises on duplicate keys."""
    series = {}
    for row in rows:
        key = (row["run_id"], row["lane_id"])
        by_time = series.setdefault(key, {})
        if row["sim_time_s"] in by_time:
            raise ValueError(f"duplicate observation {key} t={row['sim_time_s']}")
        by_time[row["sim_time_s"]] = row
    return series


def build_samples(rows, horizon_s=HORIZON_S, lag_offsets=LAG_OFFSETS):
    """Return (samples, stats). Samples are sorted by run, intersection, lane, anchor."""
    samples = []
    stats = Counter()
    for (run_id, lane_id), by_time in sorted(index_series(rows).items()):
        for t in sorted(by_time):
            history_times = [t - off for off in lag_offsets]
            label_time = t + horizon_s
            missing_history = [h for h in history_times if h not in by_time]
            if missing_history:
                stats["no_full_history"] += 1
                continue
            if label_time not in by_time:
                stats["no_label"] += 1
                continue
            history = [by_time[h] for h in history_times]
            label = by_time[label_time]
            anchor = history[0]
            affected, status, reason = quality.combine_window(history + [label], t)
            sample = {
                "run_id": run_id, "scenario_id": anchor["scenario_id"], "seed": anchor["seed"],
                "intersection_id": anchor["intersection_id"], "lane_id": lane_id,
                "approach": anchor["approach"], "approach_group": anchor["approach_group"],
                "anchor_time_s": t, "target_time_s": label_time,
            }
            for feature, source in (("queue", "queue_count"), ("vehicle_count", "vehicle_count"),
                                    ("mean_speed", "mean_speed_mps")):
                for k, obs in enumerate(history):
                    sample[f"{feature}_lag_{k}"] = obs[source]
            sample.update({
                "tls_phase_index": anchor["tls_phase_index"], "phase_elapsed_s": anchor["phase_elapsed_s"],
                "arrivals_10s": anchor["arrivals_10s"], "target_queue_t_plus_30": label["queue_count"],
                "collision_affected": affected, "quality_status": status, "quality_reason": reason,
            })
            samples.append(sample)
            stats["samples"] += 1
    samples.sort(key=lambda s: (s["run_id"], s["intersection_id"], s["lane_id"], s["anchor_time_s"]))
    if samples and list(samples[0]) != SUPERVISED_FIELDS:
        raise RuntimeError("supervised sample columns do not match schema.SUPERVISED_FIELDS")
    return samples, dict(stats)
