"""Repair two display-only figures from saved Checkpoint 7 tables.

Does not read test targets, predict, or recompute performance metrics.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from queue_prediction import data, deployment, test_figures  # noqa: E402

OUT = data.PROJECT_ROOT / "results/ut03/final_test"


def main():
    state = json.loads((OUT / "execution_state.json").read_text(encoding="utf-8"))
    if state["status"] != "completed":
        raise ValueError("official test scoring was not completed")
    for name, table, render in (
        ("severity_errors.png", pd.read_csv(OUT / "all_by_severity.csv"), test_figures.severity_errors),
        ("quality_errors.png", pd.read_csv(OUT / "populations.csv"), test_figures.quality_errors),
    ):
        fig = render(table)
        path = OUT / "figures" / name
        fig.savefig(path, dpi=150, bbox_inches="tight")
        plt.close(fig)
    path = OUT / "run_manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    for name in ("severity_errors.png", "quality_errors.png"):
        manifest["output_sha256"][f"figures/{name}"] = deployment.file_sha256(OUT / "figures" / name)
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("Updated two display-only figures and their manifest hashes; no scoring performed")


if __name__ == "__main__":
    main()
