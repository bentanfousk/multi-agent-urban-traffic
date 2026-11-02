"""UT-03 Checkpoint 3: CRISP-DM Data Understanding (descriptive analysis only).

Reads the accepted UT-02 dataset (read-only) and writes
    results/ut03/data_understanding/figures/fig*.png
    results/ut03/data_understanding/tables/*.csv
    results/ut03/data_understanding/summary.json
No model is fitted and no UT-02 artifact is modified.

Usage (from the project root):
    python scripts/ut03_data_understanding.py
"""

import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import matplotlib.pyplot as plt  # noqa: E402

from queue_prediction import eda  # noqa: E402
from queue_prediction.data import PROJECT_ROOT, load_supervised  # noqa: E402

OUT = PROJECT_ROOT / "results" / "ut03" / "data_understanding"


def save_fig(fig, name):
    path = OUT / "figures" / f"{name}.png"
    fig.savefig(path, dpi=130, bbox_inches="tight", metadata={"Software": None})
    plt.close(fig)
    return path.relative_to(PROJECT_ROOT).as_posix()


def save_table(table, name):
    path = OUT / "tables" / f"{name}.csv"
    table.to_csv(path, index=False, lineterminator="\n")
    return path.relative_to(PROJECT_ROOT).as_posix()


def main():
    (OUT / "figures").mkdir(parents=True, exist_ok=True)
    (OUT / "tables").mkdir(parents=True, exist_ok=True)
    df = load_supervised()
    files = {"figures": [], "tables": []}
    summary = {"overview": eda.overview(df), "peak_thresholds": eda.thresholds_check(df)}

    for name, table in eda.target_tables(df).items():
        files["tables"].append(save_table(table, f"target_{name}"))
    files["figures"].append(save_fig(eda.fig_target_distribution(df), "fig01_target_distribution"))
    fig, pivot = eda.fig_lane_heatmap(df)
    files["figures"].append(save_fig(fig, "fig02_lane_scenario_mean_target"))
    files["tables"].append(save_table(pivot, "lane_scenario_mean_target"))

    levels = eda.queue_level_table(df)
    files["tables"] += [save_table(levels, "queue_levels_by_scenario"),
                        save_table(eda.extremes_table(df), "extreme_targets_train")]
    summary["queue_levels_train"] = levels.to_dict("records")
    files["figures"].append(save_fig(eda.fig_time_series(), "fig03_time_series_seed42"))

    fig, cond = eda.fig_conditional_relationships(df)
    files["figures"].append(save_fig(fig, "fig04_conditional_relationships"))
    for name, table in cond.items():
        files["tables"].append(save_table(table, f"conditional_target_by_{name}"))
    lag_table, other_rho = eda.lag_correlations(df)
    files["tables"].append(save_table(lag_table, "lag_spearman_correlations"))
    files["figures"].append(save_fig(eda.fig_lag_correlations(lag_table), "fig05_lag_correlations"))
    summary["spearman_lag0"] = lag_table.iloc[0].to_dict()
    summary["spearman_anchor_features"] = other_rho
    sig = eda.signal_table(df)
    files["tables"].append(save_table(sig, "signal_state_summary"))
    files["figures"].append(save_fig(eda.fig_signal(sig), "fig06_signal_states"))

    missing = eda.missing_speed_table(df)
    files["tables"].append(save_table(missing, "missing_speed"))
    summary["missing_speed_null_iff_empty_violations"] = int(missing["null_iff_empty_violations"].sum())

    shares, persistence = eda.peak_tables(df)
    files["tables"] += [save_table(shares, "peak_shares_by_split_scenario"),
                        save_table(persistence, "peak_persistence_train")]
    files["figures"].append(save_fig(eda.fig_peaks(shares), "fig07_peak_shares"))
    summary["peak_persistence_train"] = persistence[persistence["scenario_id"] == "all"].to_dict("records")

    for name, table in eda.quality_tables(df).items():
        files["tables"].append(save_table(table, f"quality_{name}"))
    files["figures"].append(save_fig(eda.fig_quality(df), "fig08_quality_flags"))

    post, straddle = eda.post_demand_table(df)
    files["tables"].append(save_table(post, "post_demand_vs_demand_train"))
    files["figures"].append(save_fig(eda.fig_post_demand(df), "fig09_post_demand"))
    summary["post_demand"] = {"train_samples_label_after_demand_end_anchor_before": straddle,
                              "by_scenario": post.to_dict("records")}

    split_summary, ks = eda.split_tables(df)
    files["tables"] += [save_table(split_summary, "target_by_scenario_and_split"),
                        save_table(ks, "split_distribution_comparison")]
    files["figures"].append(save_fig(eda.fig_split_ecdf(df), "fig10_split_ecdf"))
    summary["split_comparison"] = ks.to_dict("records")

    summary["files"] = files
    with open(OUT / "summary.json", "w", encoding="utf-8", newline="\n") as fh:
        json.dump(summary, fh, indent=2, sort_keys=True, default=float)
        fh.write("\n")
    print(json.dumps({k: summary[k] for k in ("overview", "peak_thresholds",
                                               "missing_speed_null_iff_empty_violations")}, indent=2))
    print(f"{len(files['figures'])} figures, {len(files['tables'])} tables -> "
          f"{OUT.relative_to(PROJECT_ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
