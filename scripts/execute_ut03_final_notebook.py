"""Execute all notebook cells in memory, save only Checkpoint 7 outputs."""

import copy
import hashlib
import json
from pathlib import Path

import nbformat
from nbclient import NotebookClient

ROOT = Path(__file__).resolve().parent.parent
PATH = ROOT / "notebooks" / "UT03_CRISP_DM.ipynb"
TAG = "ut03_checkpoint7_final_test"


def source_hash(cells):
    return hashlib.sha256(json.dumps([c.source for c in cells], ensure_ascii=False).encode("utf-8")).hexdigest()


def main():
    original = nbformat.read(PATH, as_version=4)
    first = next(i for i, cell in enumerate(original.cells)
                 if TAG in cell.get("metadata", {}).get("tags", []))
    prior_hash = source_hash(original.cells[:first])
    executed = NotebookClient(copy.deepcopy(original), timeout=120, kernel_name="python3").execute()
    ncode = errors = 0
    for old, fresh in zip(original.cells[first:], executed.cells[first:]):
        if old.cell_type == "code":
            old.outputs = fresh.outputs
            old.execution_count = fresh.execution_count
            ncode += 1
            errors += sum(output.output_type == "error" for output in fresh.outputs)
    if errors or source_hash(original.cells[:first]) != prior_hash:
        raise RuntimeError("execution failed or accepted earlier notebook source changed")
    nbformat.write(original, PATH)
    print(f"Checkpoint 7 code cells: {ncode}; errors: {errors}; earlier source SHA-256: {prior_hash}")


if __name__ == "__main__":
    main()
