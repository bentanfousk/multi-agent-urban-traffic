"""Reproducible Checkpoint 6 figures from saved validation predictions."""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from .data import TARGET


def actual_vs_predicted(frame):
    fig, axes = plt.subplots(1, 3, figsize=(13, 4), sharex=True, sharey=True)
    top = max(float(frame[TARGET].max()), 35)
    for ax, predictor in zip(axes, ("cycle_lag", "rf_primary", "hgb_primary")):
        ax.hexbin(frame[TARGET], frame[predictor], gridsize=38, mincnt=1,
                  extent=(0, top, 0, top), cmap="Blues", bins="log")
        ax.plot([0, top], [0, top], color="#d9544d", linewidth=1)
        ax.set_title(predictor.replace("_", " "))
        ax.set_xlabel("actual queue at t+30")
    axes[0].set_ylabel("predicted queue")
    fig.suptitle("Actual versus predicted queue (darker cells contain more observations)", fontsize=12)
    fig.subplots_adjust(left=.07, right=.98, bottom=.15, top=.82, wspace=.1)
    return fig


def residual_distribution(frame):
    fig, axes = plt.subplots(1, 2, figsize=(12, 3.7))
    bins = np.arange(-15, 15.5, .5)
    colors = ("#888888", "#eda100", "#2a78d6", "#1baf7a")
    for name, color in zip(("persistence", "cycle_lag", "rf_primary", "hgb_primary"), colors):
        residual = frame[name] - frame[TARGET]
        axes[0].hist(residual, bins=bins, histtype="step", density=True,
                     linewidth=1.3, color=color, label=name)
        axes[1].hist(residual[frame[TARGET] >= 12], bins=bins, histtype="step",
                     density=True, linewidth=1.3, color=color, label=name)
    for ax, title in zip(axes, ("All validation observations", "True peaks ≥12")):
        ax.axvline(0, color="#333333", linewidth=.8)
        ax.set_title(title)
        ax.set_xlabel("prediction − actual [vehicles]")
        ax.set_ylabel("density")
    axes[1].legend(fontsize=8)
    fig.tight_layout()
    return fig


def difficult_case(frame):
    high = frame.loc[frame["scenario_id"] == "high"].copy()
    high["abs_error"] = (high["hgb_primary"] - high[TARGET]).abs()
    worst = high.nlargest(1, "abs_error").iloc[0]
    case = high.loc[(high["run_id"] == worst["run_id"]) & (high["lane_id"] == worst["lane_id"])
                    & (high["anchor_time_s"].between(worst["anchor_time_s"] - 150,
                                                        worst["anchor_time_s"] + 150))]
    fig, ax = plt.subplots(figsize=(10, 3.8))
    for name, color, style in ((TARGET, "#111111", "-"), ("hgb_primary", "#1baf7a", "-"),
                               ("rf_primary", "#2a78d6", "--"), ("persistence", "#888888", ":")):
        ax.plot(case["anchor_time_s"], case[name], label=name, color=color, linestyle=style)
    ax.axvline(worst["anchor_time_s"], color="#d9544d", linewidth=.8)
    ax.set_title(f"Largest HGB validation error: {worst['run_id']} / {worst['lane_id']}")
    ax.set_xlabel("anchor time [s]")
    ax.set_ylabel("queue [vehicles]")
    ax.legend(fontsize=8, ncol=2)
    fig.tight_layout()
    return fig


def family_importance(table):
    families = table.loc[~table["group"].str.startswith("feature:")]
    pivot = families.pivot(index="group", columns="predictor", values="importance_mean")
    pivot = pivot.reindex(["queue_history", "vehicle_count_history", "mean_speed_history",
                           "arrivals", "current_signal"])
    ax = pivot.plot.bar(figsize=(9, 4), color=["#2a78d6", "#1baf7a"])
    ax.set_title("Grouped permutation importance on 400 validation rows")
    ax.set_ylabel("increase in MAE [vehicles]")
    ax.tick_params(axis="x", rotation=25)
    ax.figure.tight_layout()
    return ax.figure


def signal_ablation(table):
    subset = table.loc[table["predictor"].isin(["rf_primary", "rf_no_signal",
                                                "hgb_primary", "hgb_no_signal"])]
    pivot = subset.pivot(index="signal_elapsed_bin", columns="predictor", values="mae")
    ax = pivot.plot.bar(figsize=(9, 3.8))
    ax.set_title("Validation MAE by elapsed lane signal-state time")
    ax.set_ylabel("MAE [vehicles]")
    ax.tick_params(axis="x", rotation=0)
    ax.legend(loc="upper center", bbox_to_anchor=(.5, -.14), ncol=4, fontsize=8)
    ax.figure.tight_layout()
    return ax.figure
