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


def window_features(samples: list[dict], window: int = 10) -> np.ndarray:
    """Turn a time-ordered list of samples into features that include recent history.

    For each sample we keep its own four values, plus the average and the
    spread (standard deviation) of the last `window` samples including itself.
    The average smooths out random noise, so a small but sustained shift (say,
    latency 35 ms above normal for ten samples running) stands out even though
    no single reading looks alarming. The first few samples use whatever
    history exists so far.
    """
    X = _to_matrix(samples)
    feats = np.empty((len(X), X.shape[1] * 3))
    for i in range(len(X)):
        w = X[max(0, i - window + 1): i + 1]
        feats[i] = np.concatenate([X[i], w.mean(axis=0), w.std(axis=0)])
    return feats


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

    def score_batch(self, samples: list[dict]) -> tuple[np.ndarray, np.ndarray]:
        """Score many samples at once. Returns (flags, scores) arrays."""
        if not self.is_fitted:
            raise RuntimeError("Detector is not trained yet")
        x = _to_matrix(samples)
        return self.model.predict(x) == -1, -self.model.score_samples(x)


class WindowedDetector:
    """Same IsolationForest idea, but each sample is judged together with the
    recent past (see window_features). It needs a time-ordered series: either a
    whole batch (score_batch) or, in the live API, the last few samples of one
    service (score_latest, fed by app/live.py)."""

    def __init__(self, window: int = 10, contamination: float = 0.01, random_state: int = 42):
        self.window = window
        self.model = IsolationForest(
            n_estimators=200, contamination=contamination, random_state=random_state
        )
        self.is_fitted = False

    def fit(self, samples: list[dict]) -> None:
        if len(samples) < self.window + 50:
            raise ValueError("Need at least window + 50 samples to train a baseline")
        # Skip the first window-1 rows: their history is shorter than a full
        # window, so they look slightly different from everything after them.
        self.model.fit(window_features(samples, self.window)[self.window - 1:])
        self.is_fitted = True

    def score_batch(self, samples: list[dict]) -> tuple[np.ndarray, np.ndarray]:
        if not self.is_fitted:
            raise RuntimeError("Detector is not trained yet")
        x = window_features(samples, self.window)
        return self.model.predict(x) == -1, -self.model.score_samples(x)

    def score_latest(self, recent: list[dict]) -> tuple[bool, float]:
        """Score the newest sample of a time-ordered list, judged together with
        the samples before it. Only the last `window` samples are used.

        The model was trained on full windows only, so a list shorter than
        `window` gives unreliable results (a lone sample has zero spread, which
        never happened in training). Callers should wait for a full window.
        """
        if not self.is_fitted:
            raise RuntimeError("Detector is not trained yet")
        x = window_features(recent[-self.window:], self.window)[-1:]
        return bool(self.model.predict(x)[0] == -1), float(-self.model.score_samples(x)[0])
