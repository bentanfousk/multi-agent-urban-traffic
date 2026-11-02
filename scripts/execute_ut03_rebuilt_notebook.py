"""Execute the separate educational notebook from a fresh kernel."""

from pathlib import Path

import nbformat
from nbclient import NotebookClient


root = Path(__file__).resolve().parents[1]
path = root / "notebooks" / "UT03_CRISP_DM_Rebuilt.ipynb"
notebook = nbformat.read(path, as_version=4)


def completed(cell, cell_index, **kwargs):
    if cell.cell_type == "code":
        print(f"Completed code cell {cell_index}", flush=True)


client = NotebookClient(
    notebook,
    timeout=3600,
    kernel_name="python3",
    resources={"metadata": {"path": str(root)}},
    on_cell_complete=completed,
)
try:
    client.execute()
finally:
    nbformat.write(notebook, path)
print("Executed notebook from a fresh kernel; saved all outputs.", flush=True)
