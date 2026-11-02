"""Column definitions for the UT-02 raw and supervised datasets.

These definitions are the single source of truth for the CSV writers, the
dataset validator and docs/ut02_data_dictionary.md.
"""

SAMPLING_INTERVAL_S = 10
HISTORY_S = 120
HORIZON_S = 30
N_LAGS = HISTORY_S // SAMPLING_INTERVAL_S  # lag_0 .. lag_12 -> 13 samples
LAG_OFFSETS = [k * SAMPLING_INTERVAL_S for k in range(N_LAGS + 1)]

SCENARIOS = ["low", "medium", "high", "asymmetric"]

# Quality statuses ordered from least to most severe.
QUALITY_STATUSES = ["clean", "teleport_affected", "collision_affected", "collision_unknown",
                    "incomplete_run", "invalid"]
COLLISION_VALUES = ["true", "false", "unknown"]

_RUN = "per run"
_SAMPLE = "every 10 s of simulated time"


def _col(name, dtype, unit, source, frequency, nullable, valid, meaning, limitations=""):
    return {"name": name, "dtype": dtype, "unit": unit, "source": source, "frequency": frequency,
            "nullable": nullable, "valid_range": valid, "meaning": meaning, "limitations": limitations}


IDENTIFIER_COLUMNS = [
    _col("run_id", "string", "-", "collector: `<scenario>_seed<seed>`", _RUN, False, "unique per run",
         "Identifier of one SUMO simulation run; the grouping unit for splits."),
    _col("scenario_id", "string", "-", "scenario JSON `name`", _RUN, False, ", ".join(SCENARIOS),
         "Demand scenario of the run."),
    _col("seed", "integer", "-", "collector argument", _RUN, False, ">= 0",
         "Seed used for route generation and for SUMO (`--seed`); both equal by design.",
         "Runs of `medium` and `asymmetric` with the same seed share departure times "
         "(common random numbers)."),
]

LANE_COLUMNS = [
    _col("intersection_id", "string", "-", "config/intersection_lanes.json", "static", False,
         "J1, J2, J3, J4", "Signalized intersection the lane leads into (TraCI TLS ID)."),
    _col("lane_id", "string", "-", "config/intersection_lanes.json", "static", False,
         "16 regular incoming lanes", "SUMO lane ID of the incoming lane (primary observation unit).",
         "Internal `:` lanes and outgoing lanes are never observation units."),
    _col("approach", "string", "-", "config/intersection_lanes.json", "static", False, "N, S, E, W",
         "Side of the intersection the lane arrives from."),
    _col("approach_group", "string", "-", "config/intersection_lanes.json", "static", False, "NS, EW",
         "Signal group serving the lane (NS green in phase 0, EW green in phase 3)."),
]

RAW_COLUMNS = IDENTIFIER_COLUMNS + [
    _col("sim_time_s", "integer", "s", "traci.simulation.getTime() after simulationStep()", _SAMPLE, False,
         "10, 20, ..., horizon", "Simulation time of the observation. The state is the one at the end "
         "of the step that advanced the clock to this time.",
         "Signal state at this time was applied during the step [t-1, t)."),
] + LANE_COLUMNS + [
    _col("queue_count", "integer", "vehicles", "traci.lane.getLastStepHaltingNumber", _SAMPLE, False,
         ">= 0, <= vehicle_count", "Stopped vehicles on the lane: SUMO halting count, speed < 0.1 m/s.",
         "Count of vehicles, not queue length in metres; includes vehicles stopped for any reason."),
    _col("vehicle_count", "integer", "vehicles", "traci.lane.getLastStepVehicleNumber", _SAMPLE, False,
         ">= 0", "Vehicles on the lane at the observation time."),
    _col("mean_speed_mps", "float", "m/s", "traci.lane.getLastStepMeanSpeed", _SAMPLE, True,
         "0 .. ~15.3 when vehicle_count > 0; null when vehicle_count = 0",
         "Mean speed of the vehicles on the lane.",
         "SUMO returns the lane speed limit (13.89) for an empty lane; that sentinel is stored as null, "
         "never as 0 or 13.89. Speeds can exceed the limit by up to ~10% (SUMO speedDev 0.1)."),
    _col("tls_phase_index", "integer", "-", "traci.trafficlight.getPhase", _SAMPLE, False, "0..5",
         "Phase of the intersection's `baseline_fixed` program: 0 NS green, 1 NS yellow, 2 all-red, "
         "3 EW green, 4 EW yellow, 5 all-red."),
    _col("phase_elapsed_s", "integer", "s", "phase-change history tracked every 1 s step "
         "(cross-checked against traci.trafficlight.getSpentDuration)", _SAMPLE, False,
         "1 .. phase duration", "Seconds the current phase has been active at sim_time_s."),
    _col("arrivals_10s", "integer", "vehicles", "lane vehicle-ID sets compared every 1 s step", _SAMPLE,
         False, ">= 0", "Lane entry events in (t-10, t]: vehicle IDs present on the lane at a step but "
         "not at the previous step. Includes vehicles inserted (departing) onto boundary entry lanes.",
         "Teleport re-insertions onto a lane would count as entries; they are flagged via quality_status. "
         "One lane per edge, so lane changes cannot create entries."),
    _col("collision_affected", "string", "-", "quality policy applied to collision events "
         "(SUMO collision-output and TraCI getCollisions)", _SAMPLE, False, ", ".join(COLLISION_VALUES),
         "Whether the observation lies in a configured collision-impact interval of its intersection.",
         "The impact interval is a configurable analysis assumption, not a measured fact."),
    _col("quality_status", "string", "-", "quality policy", _SAMPLE, False, ", ".join(QUALITY_STATUSES),
         "Most severe applicable data-quality status."),
    _col("quality_reason", "string", "-", "quality policy", _SAMPLE, True, "free text",
         "Why the status is not `clean` (e.g. event ID and window); empty when clean."),
]

LAG_FEATURES = ["queue", "vehicle_count", "mean_speed"]


def lag_columns():
    cols = []
    for feature, dtype, unit, source, nullable in [
            ("queue", "integer", "vehicles", "queue_count", False),
            ("vehicle_count", "integer", "vehicles", "vehicle_count", False),
            ("mean_speed", "float", "m/s", "mean_speed_mps", True)]:
        for k, offset in enumerate(LAG_OFFSETS):
            cols.append(_col(f"{feature}_lag_{k}", dtype, unit, f"raw `{source}` at anchor_time_s - {offset}",
                             "per sample", nullable, f"as raw `{source}`",
                             f"{source} observed {offset} s before the anchor."))
    return cols


SUPERVISED_COLUMNS = IDENTIFIER_COLUMNS + LANE_COLUMNS + [
    _col("anchor_time_s", "integer", "s", "raw sim_time_s", "per sample", False,
         f"{HISTORY_S + SAMPLING_INTERVAL_S} .. horizon - {HORIZON_S}",
         "Prediction time t; every predictor is measured at or before t."),
    _col("target_time_s", "integer", "s", "anchor_time_s + 30", "per sample", False, "anchor + 30",
         "Time of the label observation."),
] + lag_columns() + [
    _col("tls_phase_index", "integer", "-", "raw tls_phase_index at anchor", "per sample", False, "0..5",
         "Signal phase at the anchor time."),
    _col("phase_elapsed_s", "integer", "s", "raw phase_elapsed_s at anchor", "per sample", False,
         "1 .. phase duration", "Elapsed time in the current phase at the anchor time."),
    _col("arrivals_10s", "integer", "vehicles", "raw arrivals_10s at anchor", "per sample", False, ">= 0",
         "Lane entries in (t-10, t]."),
    _col("target_queue_t_plus_30", "integer", "vehicles", "raw queue_count at anchor_time_s + 30",
         "per sample", False, ">= 0", "Prediction target: stopped-vehicle count 30 s after the anchor.",
         "Exact timestamp match only; samples without an observed label are not created."),
    _col("collision_affected", "string", "-", "raw collision_affected over [anchor-120, anchor+30]",
         "per sample", False, ", ".join(COLLISION_VALUES),
         "true if any history or label observation is collision-affected; unknown if any is unknown."),
    _col("quality_status", "string", "-", "most severe raw status over [anchor-120, anchor+30]",
         "per sample", False, ", ".join(QUALITY_STATUSES), "Sample-level data-quality status."),
    _col("quality_reason", "string", "-", "quality policy", "per sample", True, "free text",
         "Which part of the window (history and/or label) caused a non-clean status."),
]

RAW_FIELDS = [c["name"] for c in RAW_COLUMNS]
SUPERVISED_FIELDS = [c["name"] for c in SUPERVISED_COLUMNS]
PREDICTOR_FIELDS = ([c["name"] for c in lag_columns()]
                    + ["tls_phase_index", "phase_elapsed_s", "arrivals_10s", "approach", "approach_group"])
TARGET_FIELD = "target_queue_t_plus_30"


def render_markdown(columns):
    lines = ["| Column | Type | Unit | Source | Frequency | Nullable | Valid range | Interpretation | Known limitations |",
             "|---|---|---|---|---|---|---|---|---|"]
    for c in columns:
        lines.append("| `{name}` | {dtype} | {unit} | {source} | {frequency} | {null} | {valid_range} | "
                     "{meaning} | {limitations} |".format(null="yes" if c["nullable"] else "no", **c))
    return "\n".join(lines)
