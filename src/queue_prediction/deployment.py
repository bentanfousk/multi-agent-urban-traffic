"""Frozen UT-03 HGB forecasting interface for future UT-04 integration.

This module predicts queues only. It has no traffic-light control behavior.
"""

import hashlib
import json
from pathlib import Path

import numpy as np

from . import features, modeling, signal


def file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class FrozenForecaster:
    """Hash-checked 42-feature model with deterministic input validation.

    `predict_rows` accepts accepted UT-02-style anchor rows. For live use,
    maintain one `LaneFeatureBuffer` per incoming lane, then call
    `predict_buffers` once all four histories are complete.
    """

    def __init__(self, model_path, feature_manifest_path, model_sha256,
                 feature_manifest_sha256):
        if file_sha256(model_path) != model_sha256:
            raise ValueError("frozen model artifact hash mismatch")
        if file_sha256(feature_manifest_path) != feature_manifest_sha256:
            raise ValueError("frozen feature manifest hash mismatch")
        manifest = json.loads(Path(feature_manifest_path).read_text(encoding="utf-8"))
        expected = manifest["feature_sets"]["primary"]
        if expected != features.FEATURE_SETS["primary"] or len(expected) != 42:
            raise ValueError("active feature pipeline differs from frozen 42-feature schema")
        artifact = modeling.load_artifact(model_path)
        if artifact["algorithm"] != "hist_gradient_boosting" or artifact["feature_set"] != "primary":
            raise ValueError("package is not the selected HGB primary model")
        if list(artifact["feature_names"]) != expected:
            raise ValueError("artifact feature names or order differ from manifest")
        self.artifact = artifact
        self.feature_names = tuple(expected)
        self.supported_signal_pairs = {tuple(pair) for pair in manifest["observed_signal_states_train"]}
        self.model_sha256 = model_sha256
        self.feature_manifest_sha256 = feature_manifest_sha256

    @classmethod
    def from_package(cls, package_dir):
        directory = Path(package_dir)
        metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
        if metadata["model_id"] != "hgb_primary" or metadata["feature_set"] != "primary":
            raise ValueError("unsupported forecasting package")
        return cls(directory / "model.joblib", directory / "feature_manifest.json",
                   metadata["model_sha256"], metadata["feature_manifest_sha256"])

    def predict_matrix(self, matrix):
        result = modeling.predict_artifact(self.artifact, matrix)
        if not np.isfinite(result).all() or (result < 0).any():
            raise ValueError("invalid model output")
        return result

    def predict_rows(self, anchor_rows):
        matrix = features.FeatureBuilder("primary").fit(anchor_rows).transform(anchor_rows)
        return self.predict_matrix(matrix)

    def predict_buffers(self, buffers):
        if len(buffers) != 4:
            raise ValueError("one intersection batch requires exactly four incoming lanes")
        lane_ids = [buffer.lane_id for buffer in buffers]
        if len(set(lane_ids)) != 4:
            raise ValueError("duplicate lane in intersection batch")
        links = signal.load_lane_links()
        if any(lane not in links for lane in lane_ids):
            raise ValueError("unknown incoming lane")
        if len({links[lane][0] for lane in lane_ids}) != 1:
            raise ValueError("batch contains lanes from multiple intersections")
        batch = features.intersection_batch(buffers)
        if batch is None:
            return None  # cold start or missing 10 s observation
        ordered_lanes, matrix = batch
        if any(buffer.signal[0] not in ("green", "red") for buffer in buffers):
            raise ValueError("unsupported lane signal state")
        if any(tuple(pair) not in self.supported_signal_pairs for pair in matrix[:, -2:]):
            raise ValueError("lane signal state/duration outside training support")
        return ordered_lanes, self.predict_matrix(matrix)
