"""Generates fake application metrics so we can build without a real system.

A "metric sample" is one snapshot of how a service is doing at a moment in time.
Normal traffic hovers around a typical value with some random noise. When we ask
for an anomaly, we push the numbers into a clearly unhealthy range (a latency
spike, an error burst, CPU saturation) so the detector has something to find.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np

FEATURES = ["latency_ms", "error_rate", "cpu_percent", "requests_per_sec"]

# What "normal" looks like: (typical value, typical wobble). The explainer uses
# these to say how far a reading is from normal.
BASELINE = {
    "latency_ms": (120.0, 15.0),
    "error_rate": (0.01, 0.005),
    "cpu_percent": (45.0, 6.0),
    "requests_per_sec": (200.0, 20.0),
}


def generate_normal(n: int, seed: int | None = None) -> list[dict]:
    rng = np.random.default_rng(seed)
    start = datetime.now(timezone.utc) - timedelta(seconds=n)
    samples = []
    for i in range(n):
        samples.append(
            {
                "timestamp": (start + timedelta(seconds=i)).isoformat(),
                "service": "checkout-api",
                "latency_ms": float(rng.normal(120, 15)),
                "error_rate": float(abs(rng.normal(0.01, 0.005))),
                "cpu_percent": float(np.clip(rng.normal(45, 6), 0, 100)),
                "requests_per_sec": float(rng.normal(200, 20)),
            }
        )
    return samples


def make_anomaly(kind: str = "latency_spike", seed: int | None = None) -> dict:
    """Return one unhealthy sample. kind: latency_spike | error_burst | cpu_saturation."""
    rng = np.random.default_rng(seed)
    sample = generate_normal(1, seed)[0]
    if kind == "latency_spike":
        # Real latency spikes rarely happen in isolation: slow responses back up
        # work, so CPU climbs and throughput drops. Modelling that also gives the
        # detector more than one unusual signal to notice.
        sample["latency_ms"] = float(rng.normal(900, 80))
        sample["cpu_percent"] = float(np.clip(rng.normal(75, 5), 0, 100))
        sample["requests_per_sec"] = float(rng.normal(120, 15))
    elif kind == "error_burst":
        sample["error_rate"] = float(rng.normal(0.35, 0.05))
        sample["latency_ms"] = float(rng.normal(300, 40))
    elif kind == "cpu_saturation":
        sample["cpu_percent"] = float(np.clip(rng.normal(98, 1), 0, 100))
        sample["latency_ms"] = float(rng.normal(500, 60))
    else:
        raise ValueError(f"unknown anomaly kind: {kind}")
    return sample
