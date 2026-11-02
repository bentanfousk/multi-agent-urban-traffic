"""Append Checkpoint 7 CRISP-DM sections without changing accepted cells."""

from pathlib import Path

import nbformat

ROOT = Path(__file__).resolve().parent.parent
PATH = ROOT / "notebooks" / "UT03_CRISP_DM.ipynb"
TAG = "ut03_checkpoint7_final_test"


def main():
    notebook = nbformat.read(PATH, as_version=4)
    if any(TAG in cell.get("metadata", {}).get("tags", []) for cell in notebook.cells):
        raise SystemExit("Checkpoint 7 section already exists; no cells changed")

    def md(source):
        return nbformat.v4.new_markdown_cell(source, metadata={"tags": [TAG]})

    def code(source):
        return nbformat.v4.new_code_cell(source, metadata={"tags": [TAG]})

    notebook.cells.extend([
        md("""## 6. Frozen official test evaluation (Checkpoint 7)

Protocol v1.0 was verified before scoring, including the model, ordered
42-feature schema, split and UT-02 source hashes. The population conflict was
resolved before scoring: **all valid test observations are primary** and
**clean observations are secondary**. The frozen HGB primary artifact was
not retrained, tuned or replaced. Persistence and cycle lag are reference
predictors; RF primary and HGB no-signal are secondary robustness comparisons.
Four official test runs contribute one independent run per scenario.

The first execution attempt failed before writing any prediction or score
because a sandboxed Random Forest worker pipe was denied. Its marker is
retained separately. One elevated retry completed the official assessment.
The figures below were generated from those saved results; no scoring is
performed by these notebook cells.
"""),
        code("""from IPython.display import Image, display
test_dir = ROOT / "results" / "ut03" / "final_test"
test_run = json.loads((test_dir / "run_manifest.json").read_text(encoding="utf-8"))
test_state = json.loads((test_dir / "execution_state.json").read_text(encoding="utf-8"))
assert test_state["status"] == "completed" and test_run["protocol_version"] == "1.0"
assert test_run["population_primary"] == "all valid official test observations"
pop7 = pd.read_csv(test_dir / "populations.csv")
display(pop7.loc[pop7["population"].isin(["all", "clean"]),
    ["population", "predictor", "n", "mae", "rmse", "bias", "peak12_n",
     "peak12_mae", "peak12_bias", "peak12_recall", "peak5_n", "peak5_mae",
     "peak5_bias", "peak5_recall"]].round(4))
display(pd.read_csv(test_dir / "comparisons.csv").query(
    "population in ['all','clean'] and candidate == 'hgb_primary'").round(4))
"""),
        md("""### 6.1 Generalization by scenario and location

Results in the following tables use identical rows for all predictors.
Pooled and supplementary equal-scenario-weighted metrics are both reported;
the full lane table retains all 16 incoming lanes. The high-demand test run
is harder than the other three and contains the teleport-affected samples.
One run per scenario limits generalization claims.
"""),
        code("""scenario7 = pd.read_csv(test_dir / "all_by_scenario.csv")
display(scenario7.loc[scenario7["predictor"].isin(["persistence", "cycle_lag", "hgb_primary"]),
    ["scenario_id", "predictor", "n", "mae", "rmse", "bias", "peak12_n", "peak12_mae"]].round(4))
display(pd.read_csv(test_dir / "equal_scenario_weighted.csv").round(4))
display(pd.read_csv(test_dir / "all_by_intersection.csv").query("predictor == 'hgb_primary'")
    [["intersection_id", "n", "mae", "rmse", "bias"]].round(4))
display(pd.read_csv(test_dir / "all_by_lane.csv").query("predictor == 'hgb_primary'")
    .nlargest(8, "mae")[["intersection_id", "lane_id", "n", "mae"]].round(4))
display(Image(filename=str(test_dir / "figures" / "actual_vs_predicted.png")))
"""),
        md("""### 6.2 Peaks, saturation and data quality

The thresholds 12, 5 and 38 were frozen before test scoring. The high-demand
run supplies almost all true peaks. HGB improves primary overall and peak
MAE against both references, but its negative peak bias shows underprediction.
At capacity saturation (target >=38), persistence is more accurate than HGB;
this is a substantive limitation, not a reason to change the frozen model.
Teleport-affected rows remain in the primary population and are reported
separately. There are no collision-affected test observations.
"""),
        code("""display(pop7.loc[pop7["population"].isin([
    "peak_ge_12", "peak_ge_5", "saturated_ge_38", "flagged", "collision_affected",
    "teleport_affected"]), ["population", "predictor", "n", "mae", "rmse", "bias",
    "peak12_recall", "peak5_recall"]].round(4))
display(pd.read_csv(test_dir / "peak_subset_metrics.csv").round(4))
display(pd.read_csv(test_dir / "all_by_severity.csv").query("predictor == 'hgb_primary'")
    [["severity", "n", "mae", "rmse", "bias", "underprediction_share"]].round(4))
display(pd.read_csv(test_dir / "all_by_direction.csv").query("predictor == 'hgb_primary'")
    [["queue_direction", "n", "mae", "bias"]].round(4))
display(Image(filename=str(test_dir / "figures" / "severity_errors.png")))
display(Image(filename=str(test_dir / "figures" / "quality_errors.png")))
display(Image(filename=str(test_dir / "figures" / "residual_distribution.png")))
"""),
        md("""### 6.3 Run-aware uncertainty and inference performance

Paired MAE differences compare the same observations. Whole-run bootstrap
intervals use 2,000 fixed-seed resamples and are descriptive only. The
flagged subset comes from one run, so its degenerate interval offers no
independent-run uncertainty estimate. Four-lane latency is warm and
in-process, with feature construction measured separately from inference;
model loading is excluded. The observed host meets the provisional 1 s
budget but does not represent untested UT-04 hardware.
"""),
        code("""display(pd.read_csv(test_dir / "paired_by_run.csv").round(4))
display(pd.read_csv(test_dir / "paired_uncertainty.csv").round(4))
latency7 = json.loads((test_dir / "latency.json").read_text(encoding="utf-8"))
display(pd.DataFrame([{
    "stage": stage, "median_ms": latency7[stage]["median_ms"],
    "p95_ms": latency7[stage]["p95_ms"], "max_ms": latency7[stage]["max_ms"],
    "n": latency7[stage]["n"]} for stage in ("input_construction", "inference")]).round(4))
"""),
        md("""## 7. Deployment Preparation and UT-04 integration

The selected artifact remains `hgb_primary`, in the 42-column feature order
of the frozen manifest. `results/ut03/package/` contains a byte-identical
joblib copy, feature manifest and compatibility metadata. The reusable
`FrozenForecaster` checks hashes/schema on load and uses the accepted
`FeatureBuilder` and `LaneFeatureBuffer`. A future intersection agent supplies
four incoming-lane histories of 13 ten-second samples spanning t-120..t,
current 10 s arrivals, and per-second TLS state observations needed to track
lane-level green status and elapsed state time. No prediction is available
before a complete contiguous history; malformed inputs raise errors. Outputs
are four nonnegative, real-valued queue-count forecasts for t+30 seconds.

Training and testing reflect fixed-time traffic dynamics. Signal timing or
traffic behavior under adaptive control may shift; the no-signal artifact is
an existing comparison, not a validated adaptive fallback. The severe
underprediction at saturated queues and teleport sensitivity are UT-04
integration risks. This checkpoint prepares a prediction interface only; it
does not implement agents, signal control or deployment orchestration.
"""),
        code("""package_meta = json.loads((ROOT / "results/ut03/package/metadata.json").read_text(encoding="utf-8"))
assert package_meta["model_sha256"] == test_run["selected_model_sha256"]
display(pd.DataFrame([{
    "model_id": package_meta["model_id"], "features": package_meta["n_features"],
    "model_format": package_meta["model_format"],
    "artifact_sha256": package_meta["model_sha256"],
    "test_rows": test_run["n_test_rows"]}]))
"""),
    ])
    nbformat.write(notebook, PATH)
    print("Appended Checkpoint 7 cells:", sum(TAG in c.get("metadata", {}).get("tags", []) for c in notebook.cells))


if __name__ == "__main__":
    main()
