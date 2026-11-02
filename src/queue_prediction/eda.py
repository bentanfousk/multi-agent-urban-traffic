"""CRISP-DM Data Understanding analyses for UT-03 (descriptive only, no model fitting).

Every function returns pandas tables and/or a matplotlib figure; the script
`scripts/ut03_data_understanding.py` and the notebook both call these functions,
so figures and numbers come from one implementation.

Analysis population: unless stated otherwise, analyses use the TRAINING split.
Validation and test appear only in the split-comparison and quality-flag
sections, which document the data and are not used for modelling decisions.
"""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from scipy import stats  # noqa: E402

from .data import (DEMAND_END_S, PEAK_THRESHOLDS, SCENARIOS, SPLITS,  # noqa: E402
                   TARGET, lane_has_green, load_raw_run, training_peak_thresholds)

# Validated categorical slots (dataviz reference palette, light mode): scenarios use 4
# slots in fixed order and are faceted or direct-labelled; splits use 3 slots.
SCENARIO_COLORS = dict(zip(SCENARIOS, ["#2a78d6", "#eb6834", "#1baf7a", "#eda100"]))
SPLIT_COLORS = dict(zip(SPLITS, ["#2a78d6", "#eb6834", "#1baf7a"]))
SERIES = ["#2a78d6", "#eb6834", "#1baf7a"]
STATUS_COLORS = {"collision_affected": "#d03b3b", "teleport_affected": "#ec835a"}
BLUE_RAMP = ["#cde2fb", "#9ec5f4", "#6da7ec", "#3987e5", "#256abf", "#184f95", "#0d366b"]
SURFACE, INK, INK_2, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#e4e3df"
LAGS = range(13)


def _style():
    plt.rcParams.update({
        "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
        "axes.edgecolor": GRID, "axes.labelcolor": INK_2, "axes.titlecolor": INK, "text.color": INK,
        "xtick.color": INK_2, "ytick.color": INK_2, "axes.grid": True, "grid.color": GRID,
        "grid.linewidth": 0.6, "axes.spines.top": False, "axes.spines.right": False,
        "font.size": 9, "axes.titlesize": 10, "figure.titlesize": 12, "lines.linewidth": 1.6,
        "legend.frameon": False, "figure.dpi": 110,
    })


_style()


def _fig(title, nrows=1, ncols=1, size=(10, 4), **kw):
    fig, axes = plt.subplots(nrows, ncols, figsize=size, squeeze=False, **kw)
    fig.suptitle(title, x=0.01, ha="left", fontweight="bold")
    return fig, axes


def train(df, clean=False):
    t = df[df["split"] == "train"]
    return t[t["quality_status"] == "clean"] if clean else t


def _summary(values):
    v = pd.Series(values)
    return {"n": int(v.size), "mean": round(float(v.mean()), 4), "std": round(float(v.std()), 4),
            "zero_share": round(float((v == 0).mean()), 4), "p50": float(v.quantile(0.5)),
            "p90": float(v.quantile(0.9)), "p95": float(v.quantile(0.95)), "p99": float(v.quantile(0.99)),
            "max": int(v.max())}


def summarize(df, by, value=TARGET):
    rows = [{**dict(zip(by if isinstance(by, list) else [by], k if isinstance(k, tuple) else (k,))),
             **_summary(g[value])} for k, g in df.groupby(by, observed=True)]
    return pd.DataFrame(rows)


# ------------------------------------------------------------------------- 1-2 overview
def overview(df):
    """Verified dataset dimensions."""
    per_split = df.groupby("split", observed=True).agg(samples=(TARGET, "size"), runs=("run_id", "nunique"))
    return {
        "samples": int(len(df)), "runs": int(df["run_id"].nunique()), "lanes": int(df["lane_id"].nunique()),
        "intersections": sorted(df["intersection_id"].unique().tolist()),
        "scenarios": {s: int(n) for s, n in df.groupby("scenario_id", observed=True)["run_id"].nunique().items()},
        "samples_per_run": sorted(df.groupby("run_id").size().unique().tolist()),
        "anchor_range_s": [int(df["anchor_time_s"].min()), int(df["anchor_time_s"].max())],
        "split_samples": {k: int(v) for k, v in per_split["samples"].items()},
        "split_runs": {k: int(v) for k, v in per_split["runs"].items()},
        "duplicate_keys": int(df.duplicated(["run_id", "lane_id", "anchor_time_s"]).sum()),
        "label_offset_s": sorted((df["target_time_s"] - df["anchor_time_s"]).unique().tolist()),
    }


# ------------------------------------------------------------------------- 3 target distributions
def target_tables(df):
    t = train(df)
    return {"by_scenario": summarize(t, "scenario_id"), "by_intersection": summarize(t, "intersection_id"),
            "by_lane": summarize(t, ["intersection_id", "lane_id"]),
            "overall_train": pd.DataFrame([_summary(t[TARGET])])}


def fig_target_distribution(df):
    t = train(df)
    fig, axes = _fig("Figure 1 - Target distribution (stopped vehicles at t+30), training split, by scenario",
                     1, 4, (12, 3.4), sharey=True)
    vmax = int(t[TARGET].max())
    for ax, scen in zip(axes[0], SCENARIOS):
        counts = t.loc[t["scenario_id"] == scen, TARGET].value_counts().reindex(range(vmax + 1), fill_value=0)
        ax.bar(counts.index, counts.values, width=0.8, color=SCENARIO_COLORS[scen])
        ax.set_yscale("log")
        ax.set_title(f"{scen}  (zero share {(t.loc[t['scenario_id'] == scen, TARGET] == 0).mean():.0%})")
        ax.set_xlabel("target_queue_t_plus_30 [vehicles]")
    axes[0][0].set_ylabel("samples (log scale)")
    fig.tight_layout()
    return fig


def fig_lane_heatmap(df):
    t = train(df)
    pivot = t.pivot_table(index="lane_id", columns="scenario_id", values=TARGET, aggfunc="mean", observed=True)
    lanes = t[["intersection_id", "lane_id"]].drop_duplicates().sort_values(["intersection_id", "lane_id"])
    pivot = pivot.loc[lanes["lane_id"], SCENARIOS]
    fig, axes = _fig("Figure 2 - Mean target per lane and scenario (training split)", 1, 1, (7, 6.5))
    ax = axes[0][0]
    cmap = matplotlib.colors.LinearSegmentedColormap.from_list("blue", BLUE_RAMP)
    im = ax.imshow(pivot.values, aspect="auto", cmap=cmap)
    ax.set_xticks(range(len(SCENARIOS)), SCENARIOS)
    ax.set_yticks(range(len(pivot)), [f"{j} {lane}" for j, lane in lanes.values])
    ax.grid(False)
    for i in range(pivot.shape[0]):
        for k in range(pivot.shape[1]):
            v = pivot.values[i, k]
            ax.text(k, i, f"{v:.2f}", ha="center", va="center", fontsize=8,
                    color="white" if v > np.nanmax(pivot.values) * 0.55 else INK)
    fig.colorbar(im, ax=ax, label="mean stopped vehicles at t+30")
    fig.tight_layout()
    return fig, pivot.round(4).reset_index()


# ------------------------------------------------------------------------- 4 zero / nonzero / extremes
def queue_level_table(df, thresholds=PEAK_THRESHOLDS):
    t = train(df)
    lo, hi = thresholds["sensitivity"], thresholds["primary"]
    rows = []
    for scen, g in t.groupby("scenario_id", observed=True):
        y = g[TARGET]
        rows.append({"scenario_id": scen, "n": len(y), "zero": round((y == 0).mean(), 4),
                     f"1-{lo - 1}": round(((y >= 1) & (y < lo)).mean(), 4),
                     f"{lo}-{hi - 1}": round(((y >= lo) & (y < hi)).mean(), 4),
                     f">={hi}": round((y >= hi).mean(), 4), "max": int(y.max())})
    return pd.DataFrame(rows)


def extremes_table(df, n=10):
    t = train(df)
    cols = ["run_id", "intersection_id", "lane_id", "anchor_time_s", TARGET, "queue_lag_0", "quality_status"]
    return t.sort_values([TARGET, "run_id", "lane_id", "anchor_time_s"], ascending=[False, True, True, True])[cols].head(n)


# ------------------------------------------------------------------------- 5 time series
TS_LANES = ["W1_to_J1_0", "J2_to_J4_0"]


def fig_time_series(seed=42, lanes=TS_LANES):
    """Raw queue_count of two fixed lanes in the seed-42 (training) run of every scenario."""
    fig, axes = _fig(f"Figure 3 - Representative queue time series (raw queue_count, seed {seed}, training runs)",
                     4, 1, (12, 9), sharex=True)
    for ax, scen in zip(axes[:, 0], SCENARIOS):
        raw = load_raw_run(f"{scen}_seed{seed}")
        for lane, color in zip(lanes, SERIES):
            s = raw[raw["lane_id"] == lane].sort_values("sim_time_s")
            ax.plot(s["sim_time_s"], s["queue_count"], color=color, lw=1.0, label=lane)
            flagged = s[s["quality_status"] != "clean"]
            for status, g in flagged.groupby("quality_status"):
                ax.scatter(g["sim_time_s"], g["queue_count"], s=10, color=STATUS_COLORS[status], zorder=3,
                           label=f"{lane}: {status}")
        ax.axvline(DEMAND_END_S, color=INK_2, lw=1, ls="--")
        ax.text(DEMAND_END_S + 20, ax.get_ylim()[1] * 0.9, "demand ends", color=INK_2, fontsize=8)
        ax.set_title(f"{scen}_seed{seed}", loc="left")
        ax.set_ylabel("stopped vehicles")
        ax.legend(loc="upper left", ncol=4, fontsize=8)
    axes[-1][0].set_xlabel("simulation time [s]")
    fig.tight_layout()
    return fig


# ------------------------------------------------------------------------- 6 / 11 predictors vs target
def _conditional(ax, x, y, label, cap=None):
    d = pd.DataFrame({"x": x, "y": y}).dropna()
    if cap is not None:
        d["x"] = d["x"].clip(upper=cap)
    g = d.groupby("x")["y"]
    m, q1, q3, n = g.mean(), g.quantile(0.25), g.quantile(0.75), g.size()
    keep = n >= 30
    ax.fill_between(m.index[keep], q1[keep], q3[keep], color=SERIES[0], alpha=0.18, lw=0, label="IQR")
    ax.plot(m.index[keep], m[keep], color=SERIES[0], marker="o", ms=3, label="mean")
    ax.set_xlabel(label + (f" (capped at {cap})" if cap else ""))
    ax.set_ylabel("target at t+30")
    return pd.DataFrame({"x": m.index, "mean_target": m.values.round(4), "p25": q1.values, "p75": q3.values,
                         "n": n.values})


def fig_conditional_relationships(df):
    t = train(df, clean=True)
    fig, axes = _fig("Figure 4 - Target vs anchor-time predictors (clean training samples; groups with n >= 30)",
                     1, 4, (14, 3.6))
    tables = {
        "queue_lag_0": _conditional(axes[0][0], t["queue_lag_0"], t[TARGET], "queue_lag_0", cap=35),
        "vehicle_count_lag_0": _conditional(axes[0][1], t["vehicle_count_lag_0"], t[TARGET],
                                            "vehicle_count_lag_0", cap=35),
        "arrivals_10s": _conditional(axes[0][2], t["arrivals_10s"], t[TARGET], "arrivals_10s"),
        "mean_speed_lag_0": _conditional(axes[0][3], (t["mean_speed_lag_0"] // 1), t[TARGET],
                                         "mean_speed_lag_0 [m/s], 1 m/s bins"),
    }
    empty = t.loc[t["vehicle_count_lag_0"] == 0, TARGET]
    axes[0][3].axhline(empty.mean(), color=SERIES[1], ls="--", lw=1.2,
                       label=f"empty lane at t (speed null): mean {empty.mean():.2f}")
    axes[0][3].legend(loc="upper right", fontsize=8)
    axes[0][0].legend(loc="upper left")
    fig.tight_layout()
    return fig, tables


def lag_correlations(df):
    """Spearman rank correlation of the target with each lag (clean training samples)."""
    t = train(df, clean=True)
    rows = []
    for k in LAGS:
        row = {"lag": k, "offset_s": -10 * k}
        for f in ("queue", "vehicle_count", "mean_speed"):
            col = f"{f}_lag_{k}"
            d = t[[col, TARGET]].dropna()
            row[f"{f}_rho"] = round(float(stats.spearmanr(d[col], d[TARGET]).statistic), 4)
        rows.append(row)
    other = {c: round(float(stats.spearmanr(t[c], t[TARGET]).statistic), 4)
             for c in ("arrivals_10s", "phase_elapsed_s", "tls_phase_index")}
    return pd.DataFrame(rows), other


def fig_lag_correlations(table):
    fig, axes = _fig("Figure 5 - Spearman correlation of the t+30 target with each history lag "
                     "(clean training samples)", 1, 1, (9, 3.8))
    ax = axes[0][0]
    for col, color, name in (("queue_rho", SERIES[0], "queue_lag_k"),
                             ("vehicle_count_rho", SERIES[1], "vehicle_count_lag_k"),
                             ("mean_speed_rho", SERIES[2], "mean_speed_lag_k (non-empty lanes)")):
        ax.plot(table["offset_s"], table[col], color=color, marker="o", ms=4, label=name)
        ax.text(table["offset_s"].iloc[0] + 2, table[col].iloc[0], f" {table[col].iloc[0]:+.2f}", color=INK_2,
                va="center", fontsize=8)
    ax.axhline(0, color=INK_2, lw=0.8)
    ax.set_xlabel("lag offset relative to anchor t [s]")
    ax.set_ylabel("Spearman rho with target")
    ax.legend(loc="center left", ncol=3, fontsize=8)
    fig.tight_layout()
    return fig


def signal_table(df):
    t = train(df, clean=True).copy()
    t["lane_green"] = lane_has_green(t)
    g = t.groupby(["tls_phase_index", "phase_elapsed_s", "approach_group"], observed=True)
    out = g.agg(n=(TARGET, "size"), lane_green=("lane_green", "first"), mean_queue_t=("queue_lag_0", "mean"),
                mean_target=(TARGET, "mean")).reset_index()
    out["cycle_pos_s"] = t.groupby(["tls_phase_index", "phase_elapsed_s", "approach_group"],
                                   observed=True)["anchor_time_s"].first().values % 70
    return out.sort_values(["approach_group", "cycle_pos_s"]).round(4).reset_index(drop=True)


def fig_signal(table):
    fig, axes = _fig("Figure 6 - Mean queue at t and at t+30 by observed signal state "
                     "(baseline_fixed, clean training samples)", 1, 2, (12, 3.8), sharey=True)
    for ax, group in zip(axes[0], ("NS", "EW")):
        g = table[table["approach_group"] == group].sort_values("cycle_pos_s")
        labels = [f"ph{p} +{e}s\n{'green' if gr else 'not green'}" for p, e, gr in
                  zip(g["tls_phase_index"], g["phase_elapsed_s"], g["lane_green"])]
        x = np.arange(len(g))
        ax.bar(x - 0.2, g["mean_queue_t"], 0.38, color=SERIES[0], label="queue at t (queue_lag_0)")
        ax.bar(x + 0.2, g["mean_target"], 0.38, color=SERIES[1], label="target at t+30")
        ax.set_xticks(x, labels, fontsize=7.5)
        ax.set_title(f"{group} approaches", loc="left")
        ax.set_ylabel("mean stopped vehicles")
    handles, labels = axes[0][0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=2, bbox_to_anchor=(0.5, 0.0))
    fig.tight_layout(rect=(0, 0.07, 1, 1))
    return fig


# ------------------------------------------------------------------------- 7 missing speed
def missing_speed_table(df):
    rows = []
    for (split, scen), g in df.groupby(["split", "scenario_id"], observed=True):
        row = {"split": split, "scenario_id": scen, "n": len(g)}
        for k in (0, 6, 12):
            row[f"null_share_lag_{k}"] = round(float(g[f"mean_speed_lag_{k}"].isna().mean()), 4)
        row["null_iff_empty_violations"] = int(sum(
            (g[f"mean_speed_lag_{k}"].isna() != (g[f"vehicle_count_lag_{k}"] == 0)).sum() for k in LAGS))
        rows.append(row)
    return pd.DataFrame(rows)


# ------------------------------------------------------------------------- 8 peaks
def peak_tables(df, thresholds=PEAK_THRESHOLDS):
    t = train(df, clean=True)
    share_rows, persist_rows = [], []
    for (split, scen), g in df.groupby(["split", "scenario_id"], observed=True):
        share_rows.append({"split": split, "scenario_id": scen, "n": len(g),
                           **{f"share_y>={v}": round(float((g[TARGET] >= v).mean()), 4) for v in thresholds.values()}})
    for name, tau in thresholds.items():
        for scen, g in [("all", t)] + list(t.groupby("scenario_id", observed=True)):
            peak, prev = g[TARGET] >= tau, g["queue_lag_0"] >= tau
            persist_rows.append({
                "threshold": name, "tau": tau, "scenario_id": scen, "peak_samples": int(peak.sum()),
                "P(peak at t+30 | peak at t)": round(float(peak[prev].mean()), 4) if prev.any() else None,
                "P(peak at t | peak at t+30)": round(float(prev[peak].mean()), 4) if peak.any() else None,
                "onset_share (peak at t+30, not at t)": round(float((peak & ~prev).sum() / max(peak.sum(), 1)), 4),
            })
    return pd.DataFrame(share_rows), pd.DataFrame(persist_rows)


def fig_peaks(share_table, thresholds=PEAK_THRESHOLDS):
    t = share_table[share_table["split"] == "train"]
    fig, axes = _fig("Figure 7 - Share of training samples at or above the training-derived peak thresholds",
                     1, 1, (8, 3.6))
    ax = axes[0][0]
    x = np.arange(len(t))
    for i, (name, tau) in enumerate(thresholds.items()):
        vals = t[f"share_y>={tau}"].values
        bars = ax.bar(x + (i - 0.5) * 0.38, vals, 0.36, color=SERIES[i],
                      label=f"y >= {tau} ({name}, P{int(100 * {'primary': .95, 'sensitivity': .90}[name])})")
        ax.bar_label(bars, labels=[f"{v:.1%}" for v in vals], fontsize=8, color=INK_2, padding=2)
    ax.set_xticks(x, t["scenario_id"])
    ax.set_ylabel("share of samples")
    ax.legend(loc="upper left")
    fig.tight_layout()
    return fig


# ------------------------------------------------------------------------- 9 quality flags
def quality_tables(df):
    by_run = (df[df["quality_status"] != "clean"].groupby(["split", "scenario_id", "run_id", "quality_status"],
                                                           observed=True).size().rename("samples").reset_index())
    by_split = df.groupby(["split", "quality_status"], observed=True).size().unstack(fill_value=0).reset_index()
    affected = df[df["run_id"].isin(by_run["run_id"].unique())]
    target_cmp = summarize(affected, ["run_id", "quality_status"])
    reasons = (df[df["quality_status"] != "clean"].assign(
        part=lambda d: d["quality_reason"].str.extract(r"^(history|label)")[0]
        + d["quality_reason"].str.contains(";").map({True: "+label", False: ""}))
        .groupby(["run_id", "part"]).size().rename("samples").reset_index())
    return {"flagged_by_run": by_run, "status_by_split": by_split, "target_clean_vs_flagged": target_cmp,
            "flag_window_part": reasons}


def fig_quality(df):
    runs = sorted(df.loc[df["quality_status"] != "clean", "run_id"].unique())
    fig, axes = _fig("Figure 8 - Where quality flags occur: anchor times of flagged samples and their targets",
                     len(runs), 1, (12, 2.4 * len(runs)), sharex=True)
    for ax, run in zip(axes[:, 0], runs):
        g = df[df["run_id"] == run]
        clean = g[g["quality_status"] == "clean"]
        ax.scatter(clean["anchor_time_s"], clean[TARGET], s=2, color=GRID, label="clean")
        for status, h in g[g["quality_status"] != "clean"].groupby("quality_status"):
            ax.scatter(h["anchor_time_s"], h[TARGET], s=6, color=STATUS_COLORS[status],
                       label=f"{status} ({len(h)})")
        ax.axvline(DEMAND_END_S, color=INK_2, lw=1, ls="--")
        ax.set_title(f"{run}  (split: {g['split'].iloc[0]})", loc="left")
        ax.set_ylabel("target")
        ax.legend(loc="upper left", fontsize=8, markerscale=2)
    axes[-1][0].set_xlabel("anchor time [s]")
    fig.tight_layout()
    return fig


# ------------------------------------------------------------------------- 10 post-demand
def post_demand_table(df):
    t = train(df).assign(period=lambda d: np.where(d["anchor_time_s"] >= DEMAND_END_S, "post (>=3600 s)",
                                                   "demand (<3600 s)"))
    out = summarize(t, ["scenario_id", "period"])
    straddle = t[(t["anchor_time_s"] < DEMAND_END_S) & (t["target_time_s"] >= DEMAND_END_S)]
    return out, int(len(straddle))


def fig_post_demand(df, bin_s=60):
    t = train(df)
    fig, axes = _fig(f"Figure 9 - Mean target over anchor time ({bin_s} s bins, training runs pooled) "
                     "with the end of demand", 1, 4, (14, 3.4))
    for ax, scen in zip(axes[0], SCENARIOS):
        g = t[t["scenario_id"] == scen]
        m = g.groupby(g["anchor_time_s"] // bin_s * bin_s)[TARGET].mean()
        ax.plot(m.index, m.values, color=SCENARIO_COLORS[scen], lw=1.4)
        ax.axvline(DEMAND_END_S, color=INK_2, lw=1, ls="--")
        ax.set_title(scen, loc="left")
        ax.set_xlabel("anchor time [s]")
    axes[0][0].set_ylabel("mean target")
    fig.tight_layout()
    return fig


# ------------------------------------------------------------------------- 12 split differences
def split_tables(df, thresholds=PEAK_THRESHOLDS):
    summary = summarize(df, ["scenario_id", "split"])
    rows = []
    for scen in SCENARIOS:
        tr = df.loc[(df["scenario_id"] == scen) & (df["split"] == "train"), TARGET]
        for other in ("validation", "test"):
            o = df.loc[(df["scenario_id"] == scen) & (df["split"] == other), TARGET]
            rows.append({"scenario_id": scen, "comparison": f"train vs {other}",
                         "ks_statistic": round(float(stats.ks_2samp(tr, o).statistic), 4),
                         "mean_difference": round(float(o.mean() - tr.mean()), 4)})
    return summary, pd.DataFrame(rows)


def fig_split_ecdf(df):
    fig, axes = _fig("Figure 10 - Target ECDF per scenario and official split (documentation only; "
                     "not used for modelling decisions)", 1, 4, (14, 3.4), sharey=True)
    for ax, scen in zip(axes[0], SCENARIOS):
        for split in SPLITS:
            y = np.sort(df.loc[(df["scenario_id"] == scen) & (df["split"] == split), TARGET].values)
            ax.step(y, np.arange(1, len(y) + 1) / len(y), where="post", color=SPLIT_COLORS[split], label=split)
        ax.set_title(scen, loc="left")
        ax.set_xlabel("target [vehicles]")
    axes[0][0].set_ylabel("cumulative share")
    axes[0][0].legend(loc="lower right")
    fig.tight_layout()
    return fig


def thresholds_check(df):
    derived = training_peak_thresholds(df)
    return {"derived_from_clean_train": derived, "specified": PEAK_THRESHOLDS,
            "match": {k: derived[k] == PEAK_THRESHOLDS[k] for k in PEAK_THRESHOLDS}}
