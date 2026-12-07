"""Scoring for the live API: picks the detector and keeps per-service history.

The single-sample detector judges each reading on its own. The windowed
detector judges a reading together with the last few readings from the same
service, so the API has to remember them. LiveScorer does that:

- SENTINEL_DETECTOR chooses the detector: "single" (default) or "windowed".
- SENTINEL_WINDOW sets how many recent samples the windowed detector looks at
  (default 10).

Each service gets its own short history (a deque that drops the oldest sample
once it holds `window` of them), so one noisy service cannot blur another's
window. Until a service has a full window, its samples are judged by the
single-sample detector instead: a window of one or two readings has almost no
spread, which the windowed model never saw in training, and in a quick check it
flagged nearly every first sample as an anomaly.

History lives in memory only. It starts empty when the app restarts, and the
number of services remembered is capped, dropping the one heard from least
recently, so a client sending made-up service names cannot grow it forever.
"""
from __future__ import annotations

import os
import threading
from collections import OrderedDict, deque

from .detector import AnomalyDetector, WindowedDetector

DETECTORS = ("single", "windowed")
DEFAULT_WINDOW = 10
MAX_SERVICES = 1000


class LiveScorer:
    def __init__(
        self,
        kind: str = "single",
        window: int = DEFAULT_WINDOW,
        max_services: int = MAX_SERVICES,
    ):
        if kind not in DETECTORS:
            raise ValueError(f"unknown detector {kind!r}; choose one of {', '.join(DETECTORS)}")
        if window < 2:
            raise ValueError("window must be at least 2")
        self.kind = kind
        self.window = window
        self.max_services = max_services
        self.single = AnomalyDetector()
        self.windowed = WindowedDetector(window) if kind == "windowed" else None
        self._history: OrderedDict[str, deque] = OrderedDict()
        # FastAPI runs plain `def` endpoints in a thread pool, so two requests
        # can touch the history at the same moment.
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls) -> "LiveScorer":
        kind = os.getenv("SENTINEL_DETECTOR", "single").strip().lower()
        raw_window = os.getenv("SENTINEL_WINDOW", str(DEFAULT_WINDOW))
        try:
            window = int(raw_window)
        except ValueError:
            raise ValueError(f"SENTINEL_WINDOW must be a whole number, got {raw_window!r}") from None
        return cls(kind, window)

    @property
    def is_fitted(self) -> bool:
        return self.single.is_fitted and (self.windowed is None or self.windowed.is_fitted)

    def fit(self, samples: list[dict]) -> None:
        self.single.fit(samples)
        if self.windowed is not None:
            self.windowed.fit(samples)

    def _remember(self, sample: dict) -> list[dict]:
        """Add the sample to its service's history and return a snapshot of it."""
        service = sample.get("service", "unknown")
        with self._lock:
            history = self._history.get(service)
            if history is None:
                history = self._history[service] = deque(maxlen=self.window)
                while len(self._history) > self.max_services:
                    self._history.popitem(last=False)  # least recently heard from
            else:
                self._history.move_to_end(service)
            history.append(sample)
            return list(history)

    def score(self, sample: dict) -> dict:
        """Judge one sample. Returns anomaly, score, which detector decided,
        and how many samples of this service's history were used."""
        if self.windowed is None:
            is_anomaly, score = self.single.score(sample)
            return {"anomaly": is_anomaly, "score": score, "detector": "single", "history": 1}
        recent = self._remember(sample)
        if len(recent) < self.window:
            is_anomaly, score = self.single.score(sample)
            used = "single"
        else:
            is_anomaly, score = self.windowed.score_latest(recent)
            used = "windowed"
        return {"anomaly": is_anomaly, "score": score, "detector": used, "history": len(recent)}

    def history_size(self, service: str) -> int:
        with self._lock:
            return len(self._history.get(service, ()))
