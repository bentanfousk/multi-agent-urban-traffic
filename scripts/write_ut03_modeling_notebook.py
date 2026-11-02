"""Append the Checkpoint 5 CRISP-DM section without changing accepted earlier cells."""

from pathlib import Path

import nbformat

ROOT = Path(__file__).resolve().parent.parent
PATH = ROOT / "notebooks" / "UT03_CRISP_DM.ipynb"
TAG = "ut03_checkpoint5_modeling"


def main():
    notebook = nbformat.read(PATH, as_version=4)
    if any(TAG in cell.get("metadata", {}).get("tags", []) for cell in notebook.cells):
        raise SystemExit("Checkpoint 5 section already exists; no cells changed")

    def md(source):
        return nbformat.v4.new_markdown_cell(source, metadata={"tags": [TAG]})

    def code(source):
        return nbformat.v4.new_code_cell(source, metadata={"tags": [TAG]})

    notebook.cells.extend([
        md("""## 4. Modeling (Checkpoint 5)

Two supervised regressors are compared: `RandomForestRegressor` (an average of
bootstrapped decision trees) and `HistGradientBoostingRegressor` (sequential
histogram-binned trees). Each uses the approved primary 42-feature matrix and
the 40-feature no-signal ablation. The deterministic, stateless Checkpoint 4
preprocessor and exact feature order are reused. Only clean observations from
the 12 official training runs are fitted.

**Search design, declared before validation:** three fixed hyperparameter
combinations per algorithm/configuration; mean MAE over three run-grouped CV
folds selects each candidate. Fold 0/1/2 holds out seed 42/43/44 from every
scenario. The full search space, tie breakers, and provisional selection rule
are in `docs/ut03_modeling_protocol.md`. The four official validation runs are
used once after refitting the four CV winners. The official test split is not
scored. No learned preprocessing is used. Random seed 42 and RF thread count 2
are fixed. HGB internal early stopping is disabled.
"""),
        code("""from pathlib import Path
import json
import pandas as pd
import matplotlib.pyplot as plt
from IPython.display import display

model_dir = ROOT / "results" / "ut03" / "modeling"
folds = json.loads((model_dir / "cv_folds.json").read_text(encoding="utf-8"))
selected = json.loads((model_dir / "cv_selected.json").read_text(encoding="utf-8"))
search = json.loads((model_dir / "cv_search.json").read_text(encoding="utf-8"))
manifest = json.loads((model_dir / "run_manifest.json").read_text(encoding="utf-8"))
assert manifest["test_scored"] is False
display(pd.DataFrame(folds))
pd.DataFrame([{"model": k, **v} for k, v in selected.items()])
"""),
        md("""### 4.1 Training CV and selected hyperparameters

Each fold contains four held-out runs and eight fitting runs, with no run
overlap. The table below retains every searched combination, all fold MAEs and
RMSEs, and training time. Final refit times are stored in `run_manifest.json`.
This paired search is intentionally small and does not establish global
hyperparameter optimality.
"""),
        code("""cv_table = pd.DataFrame([{
    "algorithm": r["algorithm"], "features": r["feature_set"],
    "candidate": r["candidate_id"], "parameters": str(r["params"]),
    "fold_MAE": [round(f["mae"], 4) for f in r["folds"]],
    "mean_CV_MAE": r["mean_cv_mae"], "mean_CV_RMSE": r["mean_cv_rmse"],
    "CV_fit_seconds": r["total_cv_fit_seconds"]} for r in search])
display(cv_table.round(4))
"""),
        md("""### 4.2 Official validation comparison

All six predictors use the same 25,920 validation observations. Persistence is
the required baseline; cycle lag is a diagnostic exploiting the fixed 70 s
signal program and is not a deployment guarantee under adaptive control.
Peak metrics use the training-derived thresholds of 12 and 5 vehicles.
The CSV files include scenario, intersection, lane, post-demand and saturated
breakdowns with the sample count for each subset.
"""),
        code("""overall = pd.read_csv(model_dir / "validation_overall.csv")
by_scenario = pd.read_csv(model_dir / "validation_by_scenario.csv")
post_demand = pd.read_csv(model_dir / "validation_post_demand.csv")
saturated = pd.read_csv(model_dir / "validation_saturated.csv")
comparison = json.loads((model_dir / "validation_comparison.json").read_text(encoding="utf-8"))
display(overall.round(4))
display(by_scenario[["scenario_id", "predictor", "n", "mae", "rmse", "peak12_mae", "peak12_bias"]].round(4))
display(post_demand[["scenario_id", "predictor", "n", "mae", "rmse"]].round(4))
display(saturated.round(4))
display(pd.DataFrame(comparison).T[["delta_mae_vs_persistence", "relative_mae_improvement_vs_persistence",
                                     "delta_mae_vs_cycle_lag", "relative_mae_improvement_vs_cycle_lag"]].round(4))
"""),
        code("""fig, axes = plt.subplots(1, 2, figsize=(12, 3.8))
overall.plot.bar(x="predictor", y="mae", ax=axes[0], legend=False, color="#2a78d6")
overall.plot.bar(x="predictor", y="peak12_mae", ax=axes[1], legend=False, color="#eb6834")
axes[0].set_title("Overall validation MAE")
axes[1].set_title("Peak MAE (target ≥ 12)")
for ax in axes:
    ax.set_ylabel("vehicles")
    ax.tick_params(axis="x", rotation=45)
fig.tight_layout()
plt.show()

fig, ax = plt.subplots(figsize=(9, 3.7))
by_scenario.pivot(index="scenario_id", columns="predictor", values="mae").plot.bar(ax=ax)
ax.set_title("Validation MAE by demand scenario")
ax.set_ylabel("vehicles")
ax.tick_params(axis="x", rotation=0)
fig.tight_layout()
plt.show()
"""),
        md("""### 4.3 Inference latency and preliminary interpretation

The four-lane benchmark separates feature batch construction from inference
and excludes model loading. Times depend on the host. RF importance is native
impurity decrease, which can favor correlated or high-cardinality inputs.
HGB importance is permutation increase in MAE on 800 scenario-balanced
validation rows with two repeats. Correlated lag features can divide their
importance; these are preliminary descriptions, not causal effects.
"""),
        code("""latency_results = json.loads((model_dir / "latency.json").read_text(encoding="utf-8"))
latency_table = pd.DataFrame([{
    "model": k, "batch": str(v["batch_shape"]),
    "construction_median_ms": v["input_construction"]["median_ms"],
    "construction_p95_ms": v["input_construction"]["p95_ms"],
    "inference_median_ms": v["inference"]["median_ms"],
    "inference_p95_ms": v["inference"]["p95_ms"]} for k, v in latency_results.items()])
display(latency_table.round(4))
importance = pd.read_csv(model_dir / "feature_importance.csv")
display(importance.groupby("predictor", group_keys=False).head(8).round(4))
"""),
        md("""### 4.4 Limitations and provisional decision

The validation comparison contains only four independent runs, one per
scenario. The high-demand run is especially important for congestion peaks.
Training uses the fixed-time signal program; the primary signal feature may
encounter unseen state durations under adaptive UT-04 control. Cycle lag also
depends on the fixed 70 s cycle. The small search budget and preliminary
feature-importance review do not replace Checkpoint 6 error analysis.

The provisional recommendation and its numeric justification are documented
in `docs/ut03_modeling_report.md`. No final deployment artifact is designated,
and the official test split remains untouched for scoring.
"""),
    ])
    nbformat.write(notebook, PATH)
    print(f"Appended {sum(TAG in c.get('metadata', {}).get('tags', []) for c in notebook.cells)} Modeling cells")


if __name__ == "__main__":
    main()
