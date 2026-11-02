"""Complete the frozen peak-RMSE table from saved one-time predictions.

No model is loaded, no predictions are generated, and no threshold changes.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from queue_prediction import data, deployment, metrics  # noqa: E402

OUT = data.PROJECT_ROOT / "results/ut03/final_test"
PREDICTORS = ("persistence", "cycle_lag", "hgb_primary", "rf_primary", "hgb_no_signal")


def main():
    state = json.loads((OUT / "execution_state.json").read_text(encoding="utf-8"))
    if state["status"] != "completed":
        raise ValueError("official test scoring is incomplete")
    destination = OUT / "peak_subset_metrics.csv"
    if destination.exists():
        raise FileExistsError("peak subset metrics already completed")
    frame = pd.read_csv(OUT / "predictions.csv")
    if len(frame) != 25920 or set(frame["split"]) != {"test"}:
        raise ValueError("saved prediction population mismatch")
    rows = []
    for population, part in (("all", frame), ("clean", frame.loc[frame["quality_status"] == "clean"])):
        for threshold in (12, 5):
            peak = part.loc[part[data.TARGET] >= threshold]
            for name in PREDICTORS:
                y = peak[data.TARGET].to_numpy()
                p = peak[name].to_numpy()
                rows.append({"population": population, "threshold": threshold,
                             "predictor": name, "n": len(peak),
                             "mae": metrics.mae(y, p), "rmse": metrics.rmse(y, p),
                             "bias": float(np.mean(p - y)),
                             "recall": float(np.mean(p >= threshold))})
    pd.DataFrame(rows).to_csv(destination, index=False, lineterminator="\n")
    manifest_path = OUT / "run_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["output_sha256"][destination.name] = deployment.file_sha256(destination)
    manifest["peak_rmse_completion"] = "derived once from frozen saved predictions; no new inference"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("Completed fixed-threshold peak RMSE from saved predictions; no model inference")


if __name__ == "__main__":
    main()
