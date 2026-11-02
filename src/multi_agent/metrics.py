"""Experiment data collection and run summaries.

Definitions (denominators stated explicitly in summary.json):
- trip metrics come from SUMO tripinfo, i.e. vehicles that COMPLETED their trip
  before the end time; vehicles still running or never inserted are reported separately;
- lane queue = SUMO halting count (speed < 0.1 m/s) on the 16 incoming lanes,
  sampled every 10 s (the UT-02 definition);
- agent-epoch = one agent at one 10 s decision instant.
"""

import csv
import xml.etree.ElementTree as ET
from collections import Counter

from .prediction import DISABLED, VALID

DECISION_FIELDS = ["sim_time_s", "agent", "phase", "green_group", "green_elapsed_s", "queue_NS", "queue_EW",
                   "vehicles_NS", "vehicles_EW", "predicted_NS", "predicted_EW", "forecast_status", "requested",
                   "policy_reason", "used_forecast", "fallback_reason", "served_score", "waiting_score",
                   "messages_used", "approved", "veto", "applied"]
WARMUP_S = 130   # first time a 13-sample (120 s) history can exist


def _r(x, nd=4):
    return None if x is None else round(float(x), nd)


class MetricsCollector:
    def __init__(self, run_dir, lane_ids):
        self.run_dir = run_dir
        self.lane_ids = lane_ids
        self.decision_file = open(run_dir / "decisions.csv", "w", newline="", encoding="utf-8")
        self.decisions = csv.DictWriter(self.decision_file, DECISION_FIELDS)
        self.decisions.writeheader()
        self.queue_file = open(run_dir / "queue_samples.csv", "w", newline="", encoding="utf-8")
        self.queues = csv.writer(self.queue_file)
        self.queues.writerow(["sim_time_s", *lane_ids, "total"])
        self.lane_sum = Counter()
        self.lane_max = 0
        self.n_samples = 0
        self.total_sum = 0
        self.counts = Counter()
        self.status = Counter()
        self.status_after_warmup = Counter()
        self.transitions = Counter()
        self.incidents = []

    def sample(self, t, lanes):
        halting = [lanes[lane].halting for lane in self.lane_ids]
        self.queues.writerow([t, *halting, sum(halting)])
        for lane, q in zip(self.lane_ids, halting):
            self.lane_sum[lane] += q
        self.lane_max = max(self.lane_max, max(halting))
        self.total_sum += sum(halting)
        self.n_samples += 1

    def decision(self, d, verdict, applied):
        row = {"sim_time_s": d.sim_time_s, "agent": d.agent, "phase": d.phase, "green_group": d.green_group,
               "green_elapsed_s": d.green_elapsed_s, "queue_NS": d.queue["NS"], "queue_EW": d.queue["EW"],
               "vehicles_NS": d.vehicles["NS"], "vehicles_EW": d.vehicles["EW"],
               "predicted_NS": d.predicted["NS"] if d.predicted else None,
               "predicted_EW": d.predicted["EW"] if d.predicted else None,
               "forecast_status": d.forecast_status, "requested": d.requested, "policy_reason": d.policy_reason,
               "used_forecast": int(d.used_forecast), "fallback_reason": d.fallback_reason,
               "served_score": _r(d.served_score), "waiting_score": _r(d.waiting_score),
               "messages_used": d.messages_used, "approved": verdict.approved, "veto": verdict.veto,
               "applied": applied}
        self.decisions.writerow(row)
        c = self.counts
        c["agent_epochs"] += 1
        c[f"requested_{d.requested}"] += 1
        c[f"applied_{applied}"] += 1
        c["used_forecast"] += d.used_forecast
        c["fallback"] += bool(d.fallback_reason)
        c["messages_used_epochs"] += d.messages_used > 0
        self.status[d.forecast_status] += 1
        if d.sim_time_s >= WARMUP_S:
            c["agent_epochs_after_warmup"] += 1
            c["fallback_after_warmup"] += bool(d.fallback_reason)
            self.status_after_warmup[d.forecast_status] += 1

    def transition(self, cause):
        self.transitions[cause] += 1

    def incident(self, kind, t, detail):
        self.incidents.append({"kind": kind, "time_s": t, "detail": detail})

    def close(self):
        self.decision_file.close()
        self.queue_file.close()

    # ---------------------------------------------------------------- summary
    def summary(self, mode, extra):
        run_dir = self.run_dir
        trips = [t.attrib for t in ET.parse(run_dir / "tripinfo.xml").getroot().iter("tripinfo")]
        stats = ET.parse(run_dir / "statistics.xml").getroot()
        vehicles = {k: int(v) for k, v in stats.find("vehicles").attrib.items()}
        teleports = {k: int(v) for k, v in stats.find("teleports").attrib.items()}
        safety = {k: int(v) for k, v in stats.find("safety").attrib.items()}
        collisions = sum(1 for _ in ET.parse(run_dir / "collisions.xml").getroot().iter("collision"))
        n = len(trips)
        c = self.counts
        epochs, warm = c["agent_epochs"], c["agent_epochs_after_warmup"]
        forecast_run = mode in ("predictive", "cooperative") or self.status.get(DISABLED, 0) < epochs

        def pct(num, den):
            return round(100.0 * num / den, 2) if den else None

        return {
            "mode": mode, **extra,
            "trips_completed": n,
            "vehicles_loaded": vehicles["loaded"], "vehicles_inserted": vehicles["inserted"],
            "vehicles_running_at_end": vehicles["running"], "vehicles_waiting_insertion_at_end": vehicles["waiting"],
            "mean_waiting_time_s": _r(sum(float(t["waitingTime"]) for t in trips) / n) if n else None,
            "mean_time_loss_s": _r(sum(float(t["timeLoss"]) for t in trips) / n) if n else None,
            "total_time_loss_s": _r(sum(float(t["timeLoss"]) for t in trips), 1),
            "mean_travel_time_s": _r(sum(float(t["duration"]) for t in trips) / n) if n else None,
            "mean_lane_queue_veh": _r(sum(self.lane_sum.values()) / (self.n_samples * len(self.lane_ids))),
            "max_lane_queue_veh": self.lane_max,
            "mean_network_queue_veh": _r(self.total_sum / self.n_samples),
            "queue_samples": self.n_samples,
            "teleports": teleports["total"], "teleports_by_reason": teleports,
            "collisions": collisions, "emergency_stops": safety["emergencyStops"],
            "agent_epochs": epochs, "agent_epochs_after_warmup": warm,
            "switch_requests": c["requested_SWITCH"], "switches_applied": c["applied_SWITCH"],
            "green_terminations": dict(self.transitions),
            "forecast_computed": forecast_run,
            "forecast_valid_pct": pct(self.status.get(VALID, 0), epochs) if forecast_run else None,
            "forecast_valid_pct_after_warmup": pct(self.status_after_warmup.get(VALID, 0), warm)
            if forecast_run else None,
            "forecast_status_counts": dict(self.status),
            "decisions_using_forecast_pct": pct(c["used_forecast"], epochs),
            "reactive_fallback_pct": pct(c["fallback"], epochs) if mode in ("predictive", "cooperative") else None,
            "reactive_fallback_pct_after_warmup": pct(c["fallback_after_warmup"], warm)
            if mode in ("predictive", "cooperative") else None,
            "epochs_with_neighbor_messages_pct": pct(c["messages_used_epochs"], epochs)
            if mode == "cooperative" else None,
            "incidents": self.incidents,
            "definitions": {
                "trip metrics": "completed trips only (tripinfo); denominator trips_completed",
                "mean_lane_queue_veh": "mean halting count over 16 incoming lanes x all 10 s samples",
                "max_lane_queue_veh": "maximum halting count on any incoming lane at any 10 s sample",
                "forecast_valid_pct": "agent-epochs with status VALID / all agent-epochs",
                "forecast_valid_pct_after_warmup": "same, restricted to t >= 130 s (first possible forecast)",
                "reactive_fallback_pct": "agent-epochs decided without a usable forecast (or, cooperative, "
                                         "without neighbour messages) / all agent-epochs",
                "switches_applied": "approved SWITCH requests sent to SUMO as setPhase(yellow)",
                "green_terminations": "observed green->yellow transitions, by cause (AGENT or PROGRAM timeout)",
            },
        }
