"""Figures for the frozen UT-03 official test assessment."""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from .data import TARGET


def actual_vs_predicted(frame):
    fig, axes = plt.subplots(1, 3, figsize=(13, 4), sharex=True, sharey=True)
    top = max(float(frame[TARGET].max()), 40)
    for ax, name in zip(axes, ("persistence", "cycle_lag", "hgb_primary")):
        ax.hexbin(frame[TARGET], frame[name], gridsize=40, mincnt=1,
                  extent=(0, top, 0, top), cmap="Blues", bins="log")
        ax.plot([0, top], [0, top], color="#d9544d", linewidth=1)
        ax.set_title(name.replace("_", " "))
        ax.set_xlabel("actual queue at t+30")
    axes[0].set_ylabel("predicted queue")
    fig.suptitle("Official test: actual versus predicted queue", fontsize=12)
    fig.subplots_adjust(left=.07, right=.98, bottom=.15, top=.82, wspace=.1)
    return fig


def severity_errors(table):
    subset = table.loc[table["predictor"].isin(["persistence", "cycle_lag", "hgb_primary"])]
    pivot = subset.pivot(index="severity", columns="predictor", values="mae")
    pivot = pivot.reindex(["0", "1-4", "5-11", "12-19", "20-29", "30-37", "38+"])
    ax = pivot.plot.bar(figsize=(9, 4), color=["#e5a100", "#1eaf7a", "#888888"])
    ax.set_ylabel("MAE [vehicles]")
    ax.set_title("Official test error by true queue severity")
    ax.tick_params(axis="x", rotation=0)
    ax.figure.tight_layout()
    return ax.figure


def quality_errors(table):
    subset = table.loc[table["predictor"].isin(["persistence", "cycle_lag", "hgb_primary"])
                       & table["population"].isin(["all", "clean", "flagged", "teleport_affected"])]
    pivot = subset.pivot(index="population", columns="predictor", values="mae")
    pivot = pivot.reindex(["all", "clean", "flagged", "teleport_affected"])
    ax = pivot.plot.bar(figsize=(9, 4), color=["#e5a100", "#1eaf7a", "#888888"])
    ax.set_ylabel("MAE [vehicles]")
    ax.set_title("Official test error by data-quality population")
    ax.tick_params(axis="x", rotation=35)
    ax.legend(loc="upper center", bbox_to_anchor=(.5, -.27), ncol=3, fontsize=8)
    ax.figure.tight_layout()
    return ax.figure


def residual_distribution(frame):
    fig, axes = plt.subplots(1, 2, figsize=(11, 3.8))
    for ax, subset, title in ((axes[0], frame, "All valid test observations"),
                              (axes[1], frame.loc[frame[TARGET] >= 12], "True peaks >=12")):
        for name, color in (("persistence", "#888888"), ("cycle_lag", "#e5a100"),
                            ("hgb_primary", "#1eaf7a")):
            residual = subset[name] - subset[TARGET]
            if len(residual):
                ax.hist(residual, bins=np.arange(-25, 25.5, .5), histtype="step",
                        density=True, linewidth=1.3, color=color, label=name)
        ax.axvline(0, color="#333333", linewidth=.8)
        ax.set_title(title)
        ax.set_xlabel("prediction minus actual [vehicles]")
        ax.set_ylabel("density")
    axes[1].legend(fontsize=8)
    fig.tight_layout()
    return fig
