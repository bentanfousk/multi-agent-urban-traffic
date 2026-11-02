"""Deterministic CSV/JSON reading and writing for UT-02 data files."""

import csv
import hashlib
import json

INT_FIELDS = {"seed", "sim_time_s", "queue_count", "vehicle_count", "tls_phase_index", "phase_elapsed_s",
              "arrivals_10s", "anchor_time_s", "target_time_s", "target_queue_t_plus_30"}
INT_PREFIXES = ("queue_lag_", "vehicle_count_lag_")
FLOAT_FIELDS = {"mean_speed_mps"}
FLOAT_PREFIXES = ("mean_speed_lag_",)


def _is_int(name):
    return name in INT_FIELDS or name.startswith(INT_PREFIXES)


def _is_float(name):
    return name in FLOAT_FIELDS or name.startswith(FLOAT_PREFIXES)


def format_value(name, value):
    if value is None:
        return ""
    if _is_float(name):
        return f"{value:.4f}"
    return str(value)


def parse_value(name, text):
    """Typed value; empty text becomes None (never 0)."""
    if text == "":
        return None
    if _is_int(name):
        return int(text)
    if _is_float(name):
        return float(text)
    return text


def write_csv(path, fields, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(fields)
        for row in rows:
            writer.writerow([format_value(f, row[f]) for f in fields])


def read_csv(path, typed=True):
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        header = reader.fieldnames
        rows = [{k: parse_value(k, v) if typed else v for k, v in r.items()} for r in reader]
    return header, rows


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
        fh.write("\n")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
