"""Add the saved frozen peak-RMSE table to the new Checkpoint 7 notebook cell."""

from pathlib import Path

import nbformat

PATH = Path(__file__).resolve().parent.parent / "notebooks/UT03_CRISP_DM.ipynb"
TAG = "ut03_checkpoint7_final_test"


def main():
    notebook = nbformat.read(PATH, as_version=4)
    cells = [cell for cell in notebook.cells if TAG in cell.get("metadata", {}).get("tags", [])
             and cell.cell_type == "code" and "all_by_severity.csv" in cell.source]
    if len(cells) != 1:
        raise ValueError("expected one Checkpoint 7 peak analysis cell")
    cell = cells[0]
    line = 'display(pd.read_csv(test_dir / "peak_subset_metrics.csv").round(4))\n'
    if line in cell.source:
        raise SystemExit("peak RMSE table already present")
    marker = 'display(pd.read_csv(test_dir / "all_by_severity.csv")'
    cell.source = cell.source.replace(marker, line + marker, 1)
    cell.outputs = []
    cell.execution_count = None
    nbformat.write(notebook, PATH)
    print("Added frozen peak-RMSE table to Checkpoint 7 notebook cell")


if __name__ == "__main__":
    main()
