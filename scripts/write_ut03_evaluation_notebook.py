"""Append Checkpoint 6 validation analysis without editing accepted cells."""

from pathlib import Path

import nbformat

ROOT = Path(__file__).resolve().parent.parent
PATH = ROOT / "notebooks" / "UT03_CRISP_DM.ipynb"
TAG = "ut03_checkpoint6_evaluation"


def main():
    notebook = nbformat.read(PATH, as_version=4)
    if any(TAG in cell.get("metadata", {}).get("tags", []) for cell in notebook.cells):
        raise SystemExit("Checkpoint 6 section already exists; no cells changed")

    def md(source):
        return nbformat.v4.new_markdown_cell(source, metadata={"tags": [TAG]})

    def code(source):
        return nbformat.v4.new_code_cell(source, metadata={"tags": [TAG]})

    notebook.cells.extend([
        md("""## 5. Validation evaluation, interpretation and robustness (Checkpoint 6)

The analysis reuses the four saved model artifacts and row-aligned predictions.
`scripts/ut03_evaluation.py` verifies model hashes and schemas, reconstructs
the official validation rows from their own raw runs, and checks temporal and
prediction alignment. It does not retrain or access the official test runs.
Reusable metrics, grouping, paired uncertainty, and importance code live in
`src/queue_prediction/evaluation.py`; figure code lives in
`evaluation_figures.py`. The tables below all have population counts.
"""),
        code("""from IPython.display import Image, display
evaluation_dir = ROOT / "results" / "ut03" / "evaluation"
analysis_manifest = json.loads((evaluation_dir / "analysis_manifest.json").read_text(encoding="utf-8"))
assert analysis_manifest["test_scored"] is False
assert analysis_manifest["n_validation"] == 25920
overall6 = pd.read_csv(evaluation_dir / "overall.csv")
display(overall6[["predictor", "n", "mae", "rmse", "bias", "abs_q50", "abs_q95", "abs_q99", "abs_max"]].round(4))
"""),
        md("""### 5.1 Errors and difficult traffic

Bias is prediction minus future queue. The queue-direction labels use the
future target only after prediction for retrospective evaluation. Signal-state
groups also remain evaluation metadata; the model receives only the accepted
two numeric signal features. Severity bands are fixed before viewing test
data. The highest queue band with data is 30–37; target >=38 is not evaluable
on validation. The figures show signed residuals and the worst HGB episode.
"""),
        code("""for name, cols in [
    ("by_scenario.csv", ["scenario_id", "predictor", "n", "mae", "rmse", "bias"]),
    ("by_severity.csv", ["severity", "predictor", "n", "mae", "rmse", "bias"]),
    ("by_direction.csv", ["queue_direction", "predictor", "n", "mae", "bias"]),
    ("by_signal_state.csv", ["signal_state", "predictor", "n", "mae", "bias"]),
    ("by_signal_elapsed.csv", ["signal_elapsed_bin", "predictor", "n", "mae", "bias"]),
]:
    display(pd.read_csv(evaluation_dir / name)[cols].round(4))
for name in ("actual_vs_predicted.png", "residual_distribution.png", "difficult_case.png"):
    display(Image(filename=str(evaluation_dir / "figures" / name)))
"""),
        md("""### 5.2 Congestion peaks, post-demand and locations

Peak thresholds 12 and 5 are training-derived and unchanged. Peak recall
means the prediction crosses the same threshold among actual peaks. The
validation sample contains only one high-demand run; all target >=12 rows are
in it. HGB has lower high-demand/peak error than RF but systematically
underpredicts high queues. In low, medium and asymmetric post-demand periods,
its small positive residual queues explain the MAE disadvantage versus
persistence. These observations are descriptive, not evidence of causality.
"""),
        code("""for name in ("peak12.csv", "peak5.csv", "low_queue_post_demand.csv",
             "by_intersection.csv", "by_lane.csv"):
    table = pd.read_csv(evaluation_dir / name)
    if name == "by_lane.csv":
        table = table.loc[table["predictor"] == "hgb_primary"].nlargest(8, "mae")
    display(table.round(4))
"""),
        md("""### 5.3 Permutation importance and signal dependence

The same 400 validation rows (100 randomly sampled per scenario, seed 42)
and three shared-seed repeats are used for RF and HGB. Within a family all
columns receive one common row permutation. MAE increase measures predictive
association on this sample; correlated lags can mask or redistribute
individual importance, and neither method implies causal traffic effects.
Both primary models beat their no-signal ablations on these fixed-time runs.
The current signal representation may shift under UT-04 adaptive control;
this comparison does not test such a shift.
"""),
        code("""importance6 = pd.read_csv(evaluation_dir / "permutation_importance.csv")
display(importance6.loc[~importance6["group"].str.startswith("feature:"),
                        ["predictor", "group", "n_sample", "importance_mean", "importance_std"]].round(4))
display(importance6.loc[importance6["group"].isin([
    "feature:vehicle_count_lag_0", "feature:queue_lag_4",
    "feature:lane_signal_green", "feature:lane_signal_elapsed_s"]),
    ["predictor", "group", "importance_mean"]].round(4))
display(pd.read_csv(evaluation_dir / "signal_ablation.csv").round(4))
display(Image(filename=str(evaluation_dir / "figures" / "family_importance.png")))
display(Image(filename=str(evaluation_dir / "figures" / "signal_ablation.png")))
"""),
        md("""### 5.4 Run-aware uncertainty, latency and frozen choice

The whole-run bootstrap has 2,000 fixed-seed resamples and is descriptive:
only four independent validation runs exist, one per scenario. The warm,
in-process latency benchmark times construction and four-lane inference
separately and excludes model loading. The observed host meets the provisional
1 s target; this does not establish performance on UT-04 hardware.

The Checkpoint 5 rule treated candidates within 2% overall MAE as tied, then
preferred high-demand and peak performance. RF primary has slightly lower
overall MAE; HGB primary has lower RMSE, high-demand and peak error, less
negative peak bias, and shorter inference time. HGB primary is therefore the
frozen candidate under `docs/ut03_test_protocol_v1.0.md`. The protocol fixes
the model hash, ordered features, populations, metrics and uncertainty before
the official test assessment. No test result may trigger model reselection.
"""),
        code("""display(pd.read_csv(evaluation_dir / "paired_by_run.csv").round(4))
display(pd.read_csv(evaluation_dir / "paired_uncertainty.csv").round(4))
display(pd.read_csv(evaluation_dir / "latency_review.csv").round(4))
"""),
    ])
    nbformat.write(notebook, PATH)
    print("Appended Checkpoint 6 cells:", sum(TAG in c.get("metadata", {}).get("tags", []) for c in notebook.cells))


if __name__ == "__main__":
    main()
