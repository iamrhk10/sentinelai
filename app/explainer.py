"""Turns an incident's raw numbers into a plain-English explanation.

Two ideas to learn here:
1. A "z-score" says how many standard deviations a value sits from normal.
   Latency of 900ms when normal is 120 +/- 15 is a z-score of about 52.
2. The Explainer is an interface (a Protocol). Anything with an explain()
   method that takes an incident and returns text can be plugged in. Today we
   ship a rule-based version that needs no API key. Later an LLM-backed class
   can implement the same method and nothing else in the app has to change.
"""
from __future__ import annotations

import os
from typing import Protocol

from .simulator import BASELINE

Z_THRESHOLD = 3.0  # beyond this many standard deviations we call a metric "off"
CPU_SATURATED = 90.0  # percent


class Explainer(Protocol):
    def explain(self, incident: dict) -> str: ...


def _zscore(feature: str, value: float) -> float:
    mean, std = BASELINE[feature]
    return (value - mean) / std


class RuleBasedExplainer:
    """Simple pattern rules. A heuristic starting point, not a diagnosis."""

    def explain(self, incident: dict) -> str:
        m = incident["metrics"]
        z = {f: _zscore(f, m[f]) for f in BASELINE}

        latency_high = z["latency_ms"] >= Z_THRESHOLD
        errors_high = z["error_rate"] >= Z_THRESHOLD
        cpu_saturated = m["cpu_percent"] >= CPU_SATURATED
        cpu_elevated = z["cpu_percent"] >= Z_THRESHOLD
        traffic_low = z["requests_per_sec"] <= -Z_THRESHOLD
        traffic_high = z["requests_per_sec"] >= Z_THRESHOLD

        # Order matters: the first matching rule becomes the headline.
        if errors_high:
            cause = (
                "A burst of failing requests. This often points to a bad deploy "
                "or a failing dependency such as a database or payment provider."
            )
            if latency_high:
                cause += " Latency also rose, which fits timeouts and retries against a failing dependency."
            checks = [
                "Check whether a deploy or config change went out just before this",
                "Look at error logs for the most common error message",
                "Check the health of downstream services this API calls",
            ]
        elif cpu_saturated:
            cause = (
                "CPU is close to saturation, so requests are likely queueing for "
                "processing time. Common causes are a runaway process, an "
                "inefficient code path, or too little capacity for current load."
            )
            checks = [
                "Find the busiest processes or endpoints at this time",
                "Compare against recent deploys for a new expensive code path",
                "Consider whether the service needs more instances",
            ]
        elif latency_high:
            cause = (
                "Responses became much slower without a matching error spike, "
                "so this looks like a slow downstream call, lock contention, or "
                "cold caches rather than outright failures."
            )
            if cpu_elevated and traffic_low:
                cause += (
                    " CPU is higher and throughput is lower than usual, which "
                    "suggests work is backing up behind the slow responses."
                )
            checks = [
                "Check latency of the database and other services this API calls",
                "Look for slow queries or lock waits around this time",
                "Check cache hit rate for a recent drop",
            ]
        elif traffic_high:
            cause = "Traffic is far above normal. This could be a legitimate surge or abusive traffic."
            checks = [
                "Check where the extra traffic is coming from",
                "Confirm autoscaling and rate limits are working",
            ]
        elif traffic_low:
            cause = "Traffic dropped sharply. An upstream problem, routing issue, or client-side outage may be stopping requests from arriving."
            checks = [
                "Check load balancer and upstream service health",
                "Check whether a recent release broke clients",
            ]
        else:
            cause = (
                "No single metric is far outside its normal range, but the "
                "combination of readings is unusual compared with the baseline."
            )
            checks = ["Review the metrics around this time for a gradual trend"]

        lines = [
            f"Incident #{incident.get('id', '?')} on {incident.get('service', 'unknown')} "
            f"(anomaly score {incident.get('score', 0):.3f})",
            "",
            "What looks off:",
        ]
        off = [f for f in BASELINE if abs(z[f]) >= Z_THRESHOLD]
        for f in off:
            mean, _ = BASELINE[f]
            lines.append(f"- {f}: {m[f]:.4g} (normal is about {mean:.4g}, {z[f]:+.1f} std devs)")
        if not off:
            lines.append("- no single metric is more than 3 std devs from normal")
        lines += ["", f"Likely cause: {cause}", "", "Suggested checks:"]
        lines += [f"- {c}" for c in checks]
        lines += [
            "",
            "Note: generated by simple rules, not a confirmed diagnosis.",
        ]
        return "\n".join(lines)


def get_explainer(name: str | None = None) -> Explainer:
    """Pick an explainer by name. Reads SENTINEL_EXPLAINER, default 'rule'."""
    name = (name or os.getenv("SENTINEL_EXPLAINER", "rule")).lower()
    if name == "rule":
        return RuleBasedExplainer()
    raise ValueError(f"Unknown explainer: {name!r}. Available: 'rule'")
