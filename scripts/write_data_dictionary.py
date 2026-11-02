"""Write docs/ut02_data_dictionary.md from src/traffic_data/schema.py (UT-02, Step 1).

Usage (from the project root):
    python scripts/write_data_dictionary.py
"""

import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from traffic_data import schema  # noqa: E402
from traffic_data.project import PROJECT_ROOT  # noqa: E402

OUT = PROJECT_ROOT / "docs" / "ut02_data_dictionary.md"

INTRO = f"""# UT-02 Data Dictionary

Generated from `src/traffic_data/schema.py` by `scripts/write_data_dictionary.py`.

## Observation unit and files

| Dataset | One record = | File |
|---|---|---|
| Raw lane observations | simulation run × intersection × incoming lane × simulation timestamp | `data/raw/<run_id>_lane_observations.csv`, combined in `data/raw/lane_observations_all.csv` |
| Supervised samples | simulation run × intersection × incoming lane × anchor time *t* | `data/processed/supervised_lane_30s.csv` |

Only the 16 regular incoming lanes listed in `config/intersection_lanes.json` (4 per intersection
J1–J4) are observation units. Outgoing lanes and SUMO internal (`:`) lanes are never prediction targets.

## Measurement conventions

- **Sampling convention.** The collector advances SUMO in 1 s steps. After each `simulationStep()` it reads
  the actual TraCI time `T = traci.simulation.getTime()`. An observation is stored when `T` is a multiple of
  {schema.SAMPLING_INTERVAL_S} s: T = 10, 20, …, 4200 for the 4200 s horizon, i.e. 420 per lane.
  - The initial state at T = 0 (before any step) is not stored.
  - Vehicle quantities describe the state at T.
  - The signal phase reported at T is the one applied during [T − 1, T). In SUMO, the phase that starts
    at program time 30 s is first reported at T = 31.
- **Queue (prediction target).** `queue_count` = `traci.lane.getLastStepHaltingNumber(lane)`: the number of
  vehicles on the lane with speed < 0.1 m/s (SUMO's halting threshold).
  - It is a **count of stopped vehicles, not a queue length in metres**.
  - It counts every halted vehicle on the lane, whether it is waiting at the signal, blocked or yielding.
  - UT-01 verified that it equals a direct per-vehicle speed check (speed < 0.1 m/s) at every step.
- **Mean speed.** SUMO returns the lane speed limit (13.89 m/s) for an empty lane. The collector stores
  **null** whenever `vehicle_count = 0`; it never writes 0 or 13.89 for an empty lane.
- **Arrivals.** `arrivals_10s` counts lane entry events in (T − 10, T].
  - At every 1 s step, the lane's vehicle-ID set is compared with the previous step; each new ID is one entry.
  - Entries include vehicles inserted directly onto boundary entry lanes.
  - Lane changes cannot create entries (one lane per edge).
  - A vehicle needs far more than 1 s to traverse a 285 m lane, so no entry is missed between steps.
  - This is not the change in occupancy (`vehicle_count`).
  - Teleport re-insertions would count as entries; teleports are flagged by `quality_status`. None
    occurred in the generated runs.
- **Phase elapsed.** `phase_elapsed_s` comes from the phase-change history tracked at every 1 s step from
  T = 0, not from `T mod 70`. It is cross-checked against `traci.trafficlight.getSpentDuration` at every step.
- **Missing values.** Empty CSV cells are nulls and are never converted to 0. In the supervised data only the
  `mean_speed_lag_k` columns can be null (empty lane at that time). Windows with a missing timestamp or
  missing label are not created at all; nearest-timestamp matching is never used.
- **Quality statuses** (least to most severe): {", ".join(f"`{s}`" for s in schema.QUALITY_STATUSES)}.
  - A sample takes the most severe status of its 13 history observations and its label observation.
  - The collision-impact interval is a configurable analysis assumption (`config/ut02_dataset.json`);
    see `docs/ut02_known_limitations.md`.

## Raw lane observations

"""

SUPERVISED_INTRO = f"""

## Supervised samples (30 s-ahead)

History convention: `lag_0` = *t*, `lag_k` = *t* − 10·k s, `lag_12` = *t* − 120 s (13 samples covering
120 s inclusive). Target: `target_queue_t_plus_30` = `queue_count` at exactly *t* + {schema.HORIZON_S} s.
With samples at 10 … 4200 s, valid anchors are 130 … 4170 s, i.e. 405 anchors per lane and run.
Predictors (the `PREDICTOR_FIELDS` in the schema) are the lag columns plus `tls_phase_index`,
`phase_elapsed_s`, `arrivals_10s`, `approach` and `approach_group`; all are known at the anchor time.

"""


def main():
    lag_names = {c["name"] for c in schema.lag_columns()}
    non_lag = [c for c in schema.SUPERVISED_COLUMNS if c["name"] not in lag_names]
    lag_rows = []
    for feature, source, dtype, nullable in (("queue", "queue_count", "integer", False),
                                             ("vehicle_count", "vehicle_count", "integer", False),
                                             ("mean_speed", "mean_speed_mps", "float", True)):
        unit = "m/s" if feature == "mean_speed" else "vehicles"
        lag_rows.append({"name": f"{feature}_lag_0 … {feature}_lag_12", "dtype": dtype, "unit": unit,
                         "source": f"raw `{source}` at anchor_time_s − 10·k (exact match)", "frequency": "per sample",
                         "nullable": nullable, "valid_range": f"as raw `{source}`",
                         "meaning": f"`{source}` observed 10·k s before the anchor (k = 0 … 12).",
                         "limitations": "null only when the lane was empty" if nullable else ""})
    idx = next(i for i, c in enumerate(non_lag) if c["name"] == "tls_phase_index")
    supervised = non_lag[:idx] + lag_rows + non_lag[idx:]
    text = INTRO + schema.render_markdown(schema.RAW_COLUMNS) + SUPERVISED_INTRO + \
        schema.render_markdown(supervised) + "\n"
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"Wrote {OUT.relative_to(PROJECT_ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
