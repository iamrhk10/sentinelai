"""Baseline anomaly detection with scikit-learn's IsolationForest.

Idea: train the model only on "normal" data. IsolationForest learns what normal
looks like by randomly splitting the data; points that are easy to isolate with
few splits are unusual. predict() returns -1 for anomalies and 1 for normal.
score_samples() gives a continuous score (lower = more abnormal).
"""
from __future__ import annotations

import numpy as np
from sklearn.ensemble import IsolationForest

from .simulator import FEATURES


def _to_matrix(samples: list[dict]) -> np.ndarray:
    return np.array([[s[f] for f in FEATURES] for s in samples], dtype=float)


class AnomalyDetector:
    def __init__(self, contamination: float = 0.01, random_state: int = 42):
        # contamination = the share of training data we expect to be anomalous.
        self.model = IsolationForest(
            n_estimators=200, contamination=contamination, random_state=random_state
        )
        self.is_fitted = False

    def fit(self, samples: list[dict]) -> None:
        if len(samples) < 50:
            raise ValueError("Need at least 50 samples to train a baseline")
        self.model.fit(_to_matrix(samples))
        self.is_fitted = True

    def score(self, sample: dict) -> tuple[bool, float]:
        """Return (is_anomaly, anomaly_score). Higher score = more abnormal."""
        if not self.is_fitted:
            raise RuntimeError("Detector is not trained yet")
        x = _to_matrix([sample])
        is_anomaly = bool(self.model.predict(x)[0] == -1)
        # score_samples is negative-is-worse, so flip the sign for readability.
        anomaly_score = float(-self.model.score_samples(x)[0])
        return is_anomaly, anomaly_score
