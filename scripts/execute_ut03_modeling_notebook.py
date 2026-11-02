"""Execute UT-03 in memory, then save only Checkpoint 5 cell outputs."""

import copy
import hashlib
import json
from pathlib import Path

import nbformat
from nbclient import NotebookClient

ROOT = Path(__file__).resolve().parent.parent
PATH = ROOT / "notebooks" / "UT03_CRISP_DM.ipynb"
TAG = "ut03_checkpoint5_modeling"


def source_hash(cells):
    text = json.dumps([c.source for c in cells], ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(text).hexdigest()


def main():
    original = nbformat.read(PATH, as_version=4)
    first_modeling = next(i for i, c in enumerate(original.cells)
                          if TAG in c.get("metadata", {}).get("tags", []))
    before = source_hash(original.cells[:first_modeling])
    executed = NotebookClient(copy.deepcopy(original), timeout=120, kernel_name="python3").execute()
    new_code = 0
    errors = 0
    for old, fresh in zip(original.cells[first_modeling:], executed.cells[first_modeling:]):
        if old.cell_type == "code":
            old.outputs = fresh.outputs
            old.execution_count = fresh.execution_count
            new_code += 1
            errors += sum(o.output_type == "error" for o in fresh.outputs)
    if errors or source_hash(original.cells[:first_modeling]) != before:
        raise RuntimeError("notebook execution failed or accepted earlier source changed")
    nbformat.write(original, PATH)
    print(f"Checkpoint 5 cells executed: {new_code}; errors: {errors}; earlier source SHA-256: {before}")


if __name__ == "__main__":
    main()
