"""Tables and figures for the UT-05 notebook. Reads only results/ut05/ files; never runs SUMO.

Claim rule (stated in the notebook): an effect of mode M vs baseline B is called
  CLEAR      if every per-seed paired difference has the same sign AND |mean difference| > seed spread
             (max - min of B over seeds),
  CONSISTENT if every per-seed difference has the same sign but the mean is within the seed spread,
  NO CLEAR DIFFERENCE otherwise.
"""

import json
from pathlib import Path

import pandas as pd

from multi_agent.topology import PROJECT_ROOT

UT05 = PROJECT_ROOT / "results" / "ut05"
COLORS = {"fixed": "#7f7f7f", "reactive": "#1f77b4", "cooperative": "#2ca02c", "priority": "#d62728",
          "ped_coop": "#9467bd", "rl": "#8c564b"}


def pending(path):
    print(f"PENDING: {Path(path).relative_to(PROJECT_ROOT)} not found (experiment not run yet).")


def load(path):
    path = Path(path)
    if not path.is_file():
        pending(path)
        return None
    return pd.read_csv(path)


def verdict(runs, metric, mode, baseline, by, higher_is_better=False):
    """Claim label for one metric, using paired per-seed differences.

    seeds_improved = "k/n": seeds where `mode` beat `baseline` (lower is better unless higher_is_better).
    """
    out = []
    for key, grp in runs.groupby(by):
        key = key if isinstance(key, tuple) else (key,)
        a = grp[grp["mode"] == mode].set_index("seed")[metric]
        b = grp[grp["mode"] == baseline].set_index("seed")[metric]
        seeds = sorted(set(a.index) & set(b.index))
        if not seeds:
            continue
        d = (a.loc[seeds] - b.loc[seeds]).astype(float)
        spread = float(b.loc[seeds].max() - b.loc[seeds].min())
        same = (d > 0).all() or (d < 0).all()
        label = ("CLEAR" if same and abs(d.mean()) > spread else "CONSISTENT" if same else "NO CLEAR DIFFERENCE")
        out.append({**dict(zip(by, key)), "metric": metric, "mode": mode, "vs": baseline, "n_seeds": len(seeds),
                    "mean_delta": round(d.mean(), 2), "delta_min": round(d.min(), 2), "delta_max": round(d.max(), 2),
                    "baseline_seed_spread": round(spread, 2),
                    "seeds_improved": f"{int(((d > 0) if higher_is_better else (d < 0)).sum())}/{len(seeds)}",
                    "direction": ("better" if (d.mean() > 0) == higher_is_better else "worse") if d.mean() != 0 else "same",
                    "verdict": label})
    return out


def mean_range_table(runs, metrics, by, mode_order):
    rows = []
    for key, grp in runs.groupby(by + ["mode"]):
        r = dict(zip(by + ["mode"], key)) | {"n": len(grp)}
        for m in metrics:
            v = grp[m].astype(float)
            r[m] = f"{v.mean():.1f} [{v.min():.1f}–{v.max():.1f}]"
        rows.append(r)
    df = pd.DataFrame(rows)
    df["_o"] = df["mode"].map({m: i for i, m in enumerate(mode_order)})
    return df.sort_values(by + ["_o"]).drop(columns="_o").reset_index(drop=True)


def bar_with_seeds(ax, runs, metric, group_col, groups, modes, title):
    width = 0.8 / len(modes)
    for k, mode in enumerate(modes):
        xs, means = [], []
        for i, g in enumerate(groups):
            v = runs[(runs[group_col] == g) & (runs["mode"] == mode)][metric].dropna().astype(float)
            x = i + (k - (len(modes) - 1) / 2) * width
            if len(v):
                ax.scatter([x] * len(v), v, s=12, color="black", zorder=3)
                xs.append(x)
                means.append(v.mean())
        ax.bar(xs, means, width=width, color=COLORS.get(mode, None), label=mode)
    ax.set_xticks(range(len(groups)), groups)
    ax.set_title(title, fontsize=10)
    ax.grid(axis="y", alpha=0.3)


# ---------------------------------------------------------------------------- emergency
def emergency_figure(runs, path=None):
    import matplotlib.pyplot as plt
    modes = [m for m in ["fixed", "reactive", "cooperative", "priority"] if m in set(runs["mode"])]
    scen = [s for s in ["medium", "high"] if s in set(runs["scenario"])]
    panels = [("amb_travel_time_s", "Ambulance travel time (s)"), ("amb_stops", "Ambulance stops per trip"),
              ("amb_time_stopped_s", "Ambulance time stopped (s)"),
              ("others_mean_time_loss_s", "Other vehicles: mean time loss (s)"),
              ("emergency_holds", "Emergency holds (EXTEND) per run"),
              ("event_forecast_fallback_pct", "Forecast fallback during events (%)")]
    fig, axes = plt.subplots(2, 3, figsize=(14, 7.5))
    for ax, (m, t) in zip(axes.flat, panels):
        bar_with_seeds(ax, runs, m, "scenario", scen, modes, t)
    h, l = axes[0, 0].get_legend_handles_labels()
    fig.legend(h, l, loc="lower center", ncol=len(modes), title="bar = mean over seeds, dots = seeds")
    fig.suptitle("UT-05 A: emergency vehicles (same routes and seeds for every controller)")
    fig.tight_layout(rect=(0, 0.08, 1, 1))
    if path:
        fig.savefig(path, dpi=120)
    return fig


# ---------------------------------------------------------------------------- pedestrians
def peds_figure(runs, path=None):
    import matplotlib.pyplot as plt
    modes = [m for m in ["fixed", "cooperative", "ped_coop"] if m in set(runs["mode"])]
    levels = [s for s in ["low", "high"] if s in set(runs["ped_level"])]
    panels = [("ped_wait_mean_s", "Pedestrian waiting, mean (s)"), ("ped_wait_p95_s", "Pedestrian waiting, p95 (s)"),
              ("veh_wait_mean_s", "Vehicle waiting, mean (s)"),
              ("cuts_with_peds_on_crossing", "Greens cut with a person on its crossing"),
              ("ped_on_crossing_vetoes", "Supervisor vetoes ped_on_crossing"),
              ("emergency_braking", "SUMO emergency braking events")]
    fig, axes = plt.subplots(2, 3, figsize=(14, 7.5))
    for ax, (m, t) in zip(axes.flat, panels):
        bar_with_seeds(ax, runs, m, "ped_level", levels, modes, t)
        ax.set_xlabel("pedestrian demand level")
    h, l = axes[0, 0].get_legend_handles_labels()
    fig.legend(h, l, loc="lower center", ncol=len(modes), title="bar = mean over seeds, dots = seeds")
    fig.suptitle("UT-05 B: pedestrians (medium vehicle demand; same vehicle + person files per seed)")
    fig.tight_layout(rect=(0, 0.08, 1, 1))
    if path:
        fig.savefig(path, dpi=120)
    return fig


def tradeoff_figure(sweep, path=None):
    import matplotlib.pyplot as plt
    g = sweep.groupby("mode").agg(ped=("ped_wait_mean_s", "mean"), ped_lo=("ped_wait_mean_s", "min"),
                                  ped_hi=("ped_wait_mean_s", "max"), veh=("veh_wait_mean_s", "mean"),
                                  veh_lo=("veh_wait_mean_s", "min"), veh_hi=("veh_wait_mean_s", "max"),
                                  p95=("ped_wait_p95_s", "mean")).reset_index()
    fig, ax = plt.subplots(figsize=(8, 5.5))
    for _, r in g.iterrows():
        c = "#2ca02c" if r["mode"] == "cooperative" else "#9467bd"
        ax.errorbar(r["veh"], r["ped"], xerr=[[r["veh"] - r["veh_lo"]], [r["veh_hi"] - r["veh"]]],
                    yerr=[[r["ped"] - r["ped_lo"]], [r["ped_hi"] - r["ped"]]], fmt="o", color=c, capsize=3)
        ax.annotate(r["mode"].replace("ped_coop_", ""), (r["veh"], r["ped"]), textcoords="offset points",
                    xytext=(6, 4), fontsize=9)
    w = g[g["mode"].str.endswith("_x30") & g["mode"].str.startswith("ped_coop_w")].copy()
    w["wp"] = w["mode"].str.extract(r"_w([0-9.]+)_")[0].astype(float)
    w = w.sort_values("wp")
    ax.plot(w["veh"], w["ped"], "--", color="#9467bd", alpha=0.6, label="w_p sweep (X = 30 s)")
    ax.set_xlabel("vehicle mean waiting time (s)")
    ax.set_ylabel("pedestrian mean waiting time (s)")
    ax.set_title("Pedestrian vs vehicle waiting per w_p / X (high ped demand, seeds 50–52; bars = seed range)")
    ax.grid(alpha=0.3)
    ax.legend()
    fig.tight_layout()
    if path:
        fig.savefig(path, dpi=120)
    return fig, g


# ---------------------------------------------------------------------------- RL
def rl_figure(curve, path=None):
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.2))
    roll = curve.rolling(10, min_periods=1).mean()
    for ax, (m, t) in zip(axes, [("total_reward", "Episode reward (4 agents)"),
                                 ("mean_network_queue_veh", "Mean network queue (veh)"),
                                 ("shield_vetoes", "Shield vetoes per episode")]):
        ax.plot(curve["episode"], curve[m], ".", alpha=0.4, color="#8c564b", label="episode")
        ax.plot(curve["episode"], roll[m], "-", color="#8c564b", label="10-episode mean")
        ax.set_title(t, fontsize=10)
        ax.set_xlabel("training episode (1200 s, seeds 60-69)")
        ax.grid(alpha=0.3)
    ax2 = axes[0].twinx()
    ax2.plot(curve["episode"], curve["epsilon"], color="grey", lw=1)
    ax2.set_ylabel("epsilon", color="grey")
    axes[0].legend(fontsize=8)
    fig.suptitle("UT-05 C: shared tabular Q-learning, learning curve")
    fig.tight_layout()
    if path:
        fig.savefig(path, dpi=120)
    return fig


def vetoes_table(runs, by):
    rows = []
    for _, r in runs.iterrows():
        v = json.loads(r["vetoes"]) if isinstance(r.get("vetoes"), str) else {}
        rows.append({**{k: r[k] for k in by}, "seed": r["seed"], "mode": r["mode"], **v})
    df = pd.DataFrame(rows).fillna(0)
    num = [c for c in df.columns if c not in by + ["seed", "mode"]]
    return df.groupby(by + ["mode"])[num].mean().round(1).reset_index()


# ---------------------------------------------------------------------------- RL v2
def rl_v2_figure(root, variants=("rl", "rl_no_forecast", "rl_no_messages"), path=None):
    import matplotlib.pyplot as plt
    colors = {"rl": "#8c564b", "rl_no_forecast": "#e377c2", "rl_no_messages": "#17becf"}
    fig, axes = plt.subplots(1, 3, figsize=(16, 4.4))
    for v in variants:
        lc, vl = Path(root) / v / "learning_curve.csv", Path(root) / v / "validation.csv"
        if not lc.is_file():
            continue
        c = pd.read_csv(lc)
        axes[0].plot(c["episodes"], c["train_reward"], ".", alpha=0.25, color=colors[v])
        axes[0].plot(c["episodes"], c["train_reward"].rolling(5, min_periods=1).mean(), color=colors[v], label=v)
        axes[2].plot(c["episodes"], c["req_SWITCH"] / (c["req_HOLD"] + c["req_SWITCH"] + c["req_EXTEND"]),
                     color=colors[v], label=f"{v} SWITCH share")
        axes[2].plot(c["episodes"], c["req_EXTEND"] / (c["req_HOLD"] + c["req_SWITCH"] + c["req_EXTEND"]), "--",
                     color=colors[v], label=f"{v} EXTEND share")
        if vl.is_file():
            val = pd.read_csv(vl)
            axes[1].plot(val["episodes"], val["val_reward"], "o-", color=colors[v], label=v)
            b = val[val["episodes"] == val["best_episode"].iloc[-1]]
            axes[1].scatter(b["episodes"], b["val_reward"], s=160, facecolors="none", edgecolors=colors[v])
    axes[0].set_title("training reward per agent-epoch (ε-greedy; line = 5-round mean)", fontsize=10)
    axes[1].set_title("validation reward (greedy, seeds 70-73 × medium/high); circle = kept checkpoint", fontsize=10)
    axes[2].set_title("share of requests (training, incl. exploration)", fontsize=10)
    for ax in axes:
        ax.set_xlabel("training episodes (1800 s each)")
        ax.grid(alpha=0.3)
        ax.legend(fontsize=7)
    fig.suptitle("UT-05 RL v2: shared Double DQN on the full world")
    fig.tight_layout()
    if path:
        fig.savefig(path, dpi=120)
    return fig
