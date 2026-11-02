"""Data-quality policy for UT-02 observations and supervised samples.

Collision-impact policy (analysis assumption, configurable)
-----------------------------------------------------------
A collision event has a time (TraCI time at which it was first observed) and
a junction (taken from the collision lane). With scope "junction", every raw
observation of that junction's incoming lanes with
    event_time - pre_event_s <= sim_time_s <= event_time + post_event_s
is collision-affected. With scope "network" all lanes are affected. The
interval widths are assumptions, not measured facts; the event itself is
taken from SUMO's collision output and TraCI.

Teleports (none observed in UT-01) are handled the same way with network
scope, because the collector does not track the teleporting vehicle's lane.
"""

from .schema import QUALITY_STATUSES

SEVERITY = {s: i for i, s in enumerate(QUALITY_STATUSES)}


def worst(statuses):
    return max(statuses, key=SEVERITY.__getitem__)


def junction_of_lane(lane_id):
    """Junction ID of an internal lane (':J4_15_0' -> 'J4'); None for other lanes."""
    if lane_id.startswith(":"):
        return lane_id[1:].rsplit("_", 2)[0]
    return None


def impact_intervals(events, policy, kind):
    """[(event_id, junction or None, start, end)] for events of one kind."""
    pre, post = policy["pre_event_s"], policy["post_event_s"]
    out = []
    for e in events:
        junction = e.get("junction") if policy["scope"] == "junction" else None
        out.append((e["event_id"], junction, e["time_s"] - pre, e["time_s"] + post, kind))
    return out


def measurement_issues(row):
    """Reasons a raw observation is internally inconsistent (empty list if valid)."""
    issues = []
    q, n, v = row["queue_count"], row["vehicle_count"], row["mean_speed_mps"]
    if q is None or n is None:
        issues.append("missing count")
        return issues
    if q < 0 or n < 0:
        issues.append("negative count")
    if q > n:
        issues.append("queue_count > vehicle_count")
    if n > 0 and v is None:
        issues.append("missing speed on occupied lane")
    if n == 0 and v is not None:
        issues.append("speed on empty lane")
    if v is not None and not (v == v and 0 <= v < 1e3):  # NaN or out of physical range
        issues.append("invalid speed")
    if row["tls_phase_index"] is None or not 0 <= row["tls_phase_index"] <= 5:
        issues.append("invalid phase")
    if row["phase_elapsed_s"] is None or row["phase_elapsed_s"] < 1:
        issues.append("invalid phase_elapsed_s")
    if row["arrivals_10s"] is None or row["arrivals_10s"] < 0:
        issues.append("invalid arrivals_10s")
    return issues


def annotate_observations(rows, run_info, collision_policy):
    """Set collision_affected / quality_status / quality_reason on raw rows in place.

    run_info: {"completed": bool, "collision_info_available": bool,
               "collisions": [event], "teleports": [event]}
    """
    intervals = []
    if run_info["collision_info_available"]:
        intervals += impact_intervals(run_info["collisions"], collision_policy, "collision")
    intervals += impact_intervals(run_info["teleports"], dict(collision_policy, scope="network"), "teleport")

    for row in rows:
        statuses, reasons = ["clean"], []
        issues = row.pop("_issues", []) + measurement_issues(row)
        if issues:
            statuses.append("invalid")
            reasons.append("invalid: " + "; ".join(issues))
        if not run_info["completed"]:
            statuses.append("incomplete_run")
            reasons.append("run did not reach its planned horizon")
        if not run_info["collision_info_available"]:
            statuses.append("collision_unknown")
            reasons.append("collision information unavailable for this run")
            row["collision_affected"] = "unknown"
        else:
            row["collision_affected"] = "false"
        for event_id, junction, start, end, kind in intervals:
            if (junction is None or junction == row["intersection_id"]) and start <= row["sim_time_s"] <= end:
                if kind == "collision":
                    row["collision_affected"] = "true"
                    statuses.append("collision_affected")
                else:
                    statuses.append("teleport_affected")
                reasons.append(f"{kind} {event_id} impact window [{start}, {end}] s")
        row["quality_status"] = worst(statuses)
        row["quality_reason"] = "; ".join(reasons)
    return rows


def combine_window(observations, anchor_time):
    """Sample-level (collision_affected, quality_status, quality_reason) from window observations."""
    statuses = [o["quality_status"] for o in observations]
    collision = [o["collision_affected"] for o in observations]
    if "unknown" in collision:
        affected = "unknown"
    elif "true" in collision:
        affected = "true"
    else:
        affected = "false"
    parts = []
    hist = [o for o in observations if o["sim_time_s"] <= anchor_time]
    label = [o for o in observations if o["sim_time_s"] > anchor_time]
    for name, group in (("history", hist), ("label", label)):
        bad = sorted({o["quality_status"] for o in group if o["quality_status"] != "clean"},
                     key=SEVERITY.__getitem__)
        if bad:
            parts.append(f"{name}: {', '.join(bad)}")
    return affected, worst(statuses), "; ".join(parts)
