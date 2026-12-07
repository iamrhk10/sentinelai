"""Measure how well the detectors work, instead of just trusting them.

Run it with:  python -m app.evaluation

How it works:
1. Build a fake time series of normal traffic and hide labelled problems in it.
   Because we put the problems there ourselves, we know the right answer for
   every sample.
2. Run each detector over the series and compare its flags with the truth.
3. Repeat with several random seeds so one lucky series can't flatter a model.

Terms used in the report:
- precision: of the samples flagged, how many were really problems.
- recall: of the real problem samples, how many were flagged.
- false alarm rate: of the normal samples, how many were flagged by mistake.
- caught: how many whole incidents had at least one sample flagged.
- delay: samples between an incident starting and its first flag.
- alert: what a person would be told about. Without merging every flag is an
  alert. With merging, consecutive flags become one incident (app/incidents.py).
- false alert: an alert that does not overlap any real problem.
"""
from __future__ import annotations

import sys
from collections import defaultdict
from statistics import median

import numpy as np
from sklearn.metrics import average_precision_score, roc_auc_score

from .detector import AnomalyDetector, WindowedDetector
from .incidents import MERGE_GAP, group_flags
from .simulator import generate_normal, make_anomaly

# (kind, length in samples). The first three are loud and short. The rest are
# quieter and longer. slow_burn was added after a first run showed the other
# two were not hard enough to separate the detectors: only latency is off, by
# less than 2 standard deviations, so no single reading looks wrong.
PLAN = [
    ("latency_spike", 3),
    ("error_burst", 3),
    ("cpu_saturation", 3),
    ("sustained_shift", 15),
    ("drift", 30),
    ("slow_burn", 20),
]
METRICS = ["latency_ms", "error_rate", "cpu_percent", "requests_per_sec"]
# Gaps tried when merging flags, to show how the choice of MERGE_GAP matters.
GAP_SWEEP = [0, 1, 3, 5, 10]


def _apply(samples: list[dict], kind: str, start: int, length: int, rng) -> None:
    for j in range(length):
        s = samples[start + j]
        if kind in ("latency_spike", "error_burst", "cpu_saturation"):
            bad = make_anomaly(kind, seed=int(rng.integers(1_000_000)))
            for m in METRICS:
                s[m] = bad[m]
        elif kind == "sustained_shift":
            # Mildly worse on every reading: about 2.3 standard deviations of
            # latency, which is hard to tell from a busy moment on its own.
            s["latency_ms"] += 35
            s["error_rate"] += 0.008
            s["cpu_percent"] = min(100.0, s["cpu_percent"] + 5)
        elif kind == "slow_burn":
            s["latency_ms"] += 25  # about 1.7 standard deviations, nothing else changes
        elif kind == "drift":
            frac = (j + 1) / length  # creeps up gradually, like a slow leak
            s["latency_ms"] += 70 * frac
            s["cpu_percent"] = min(100.0, s["cpu_percent"] + 12 * frac)


def build_series(n: int = 2400, seed: int = 0, repeats: int = 3):
    """Return (samples, labels, episodes). Episodes are (kind, start, length)."""
    samples = generate_normal(n, seed=seed)
    labels = np.zeros(n, dtype=bool)
    rng = np.random.default_rng(seed + 1000)
    plan = PLAN * repeats
    rng.shuffle(plan)
    episodes, cursor = [], 100  # leave a quiet start so windows can fill up
    for kind, length in plan:
        cursor += int(rng.integers(60, 120))  # normal stretch between incidents
        if cursor + length >= n:
            break
        _apply(samples, kind, cursor, length, rng)
        labels[cursor: cursor + length] = True
        episodes.append((kind, cursor, length))
        cursor += length
    return samples, labels, episodes


def evaluate(seeds=range(5), window: int = 10) -> dict:
    train = generate_normal(1500, seed=100)  # normal data only, separate from the test series
    detectors = {"single sample": AnomalyDetector(), f"windowed ({window})": WindowedDetector(window)}
    for d in detectors.values():
        d.fit(train)

    agg = {name: defaultdict(float) for name in detectors}
    aucs = {name: [] for name in detectors}
    aps = {name: [] for name in detectors}
    caught = {name: defaultdict(list) for name in detectors}  # kind -> [bool]
    delays = {name: defaultdict(list) for name in detectors}  # kind -> [samples]
    gaps = sorted(set(GAP_SWEEP) | {MERGE_GAP})
    # gap -> [alerts, false alerts]; gap None means no merging, one alert per flag.
    alerts = {name: {g: [0, 0] for g in [None, *gaps]} for name in detectors}

    for seed in seeds:
        samples, labels, episodes = build_series(seed=seed)
        # Ignore the first window-1 samples for everyone so the comparison is fair.
        mask = np.arange(len(samples)) >= window - 1
        # "Echo": the samples just after an incident ends. A windowed detector
        # keeps seeing the incident in its rolling window for a few more steps.
        echo = np.zeros(len(samples), dtype=bool)
        for _, start, length in episodes:
            echo[start + length: start + length + window - 1] = True
        for name, det in detectors.items():
            flags, scores = det.score_batch(samples)
            y, f, e = labels[mask], flags[mask], echo[mask]
            agg[name]["tp"] += int((f & y).sum())
            agg[name]["fp"] += int((f & ~y).sum())
            agg[name]["fn"] += int((~f & y).sum())
            agg[name]["normal"] += int((~y).sum())
            agg[name]["fp_calm"] += int((f & ~y & ~e).sum())
            agg[name]["normal_calm"] += int((~y & ~e).sum())
            aucs[name].append(roc_auc_score(y, scores[mask]))
            aps[name].append(average_precision_score(y, scores[mask]))
            alerts[name][None][0] += int(f.sum())
            alerts[name][None][1] += int((f & ~y).sum())
            for g in gaps:
                for first, last in group_flags(f, g):
                    alerts[name][g][0] += 1
                    alerts[name][g][1] += int(not y[first: last + 1].any())
            for kind, start, length in episodes:
                hit = np.flatnonzero(flags[start: start + length])
                caught[name][kind].append(bool(len(hit)))
                if len(hit):
                    delays[name][kind].append(int(hit[0]))

    return {
        "agg": agg, "auc": aucs, "ap": aps, "caught": caught, "delays": delays,
        "alerts": alerts, "seeds": len(list(seeds)),
    }


def _ratio(a: float, b: float) -> float:
    return a / b if b else 0.0


def report(res: dict) -> str:
    names = list(res["agg"])
    out = []
    out.append(f"Evaluated on {res['seeds']} random series of 2,400 samples each.\n")
    out.append("Sample level (every sample judged on its own)\n")
    out.append("| Detector | Precision | Recall | False alarm rate | False alarm rate, calm periods only | ROC AUC | Avg precision |")
    out.append("|---|---|---|---|---|---|---|")
    for n in names:
        a = res["agg"][n]
        p = _ratio(a["tp"], a["tp"] + a["fp"])
        r = _ratio(a["tp"], a["tp"] + a["fn"])
        fpr = _ratio(a["fp"], a["normal"])
        fpr_calm = _ratio(a["fp_calm"], a["normal_calm"])
        out.append(
            f"| {n} | {p:.2f} | {r:.2f} | {fpr:.3f} | {fpr_calm:.3f} | {np.mean(res['auc'][n]):.3f} | {np.mean(res['ap'][n]):.3f} |"
        )
    out.append("\nCalm periods exclude the samples right after an incident ends, where a windowed detector keeps echoing it.")
    out.append("\nIncident level (was each whole incident caught, and how fast)\n")
    out.append("| Incident type | Length | " + " | ".join(f"{n}: caught" for n in names) + " | " + " | ".join(f"{n}: delay" for n in names) + " |")
    out.append("|---|---|" + "---|" * (2 * len(names)))
    for kind, length in PLAN:
        row = [kind, str(length)]
        for n in names:
            c = res["caught"][n][kind]
            row.append(f"{sum(c)}/{len(c)}")
        for n in names:
            d = res["delays"][n][kind]
            row.append(f"{median(d):.0f}" if d else "n/a")
        out.append("| " + " | ".join(row) + " |")
    out.append("\nDelay is the median number of samples between an incident starting and its first flag.")

    total_incidents = sum(len(res["caught"][names[0]][kind]) for kind, _ in PLAN)
    out.append(f"\nAlerts (what a person would be told about; {total_incidents} real incidents in total)\n")
    out.append(f"| Detector | Alerts, one per flag | False alerts, one per flag | Alerts, merged (gap {MERGE_GAP}) | False alerts, merged (gap {MERGE_GAP}) |")
    out.append("|---|---|---|---|---|")
    for n in names:
        raw, merged = res["alerts"][n][None], res["alerts"][n][MERGE_GAP]
        out.append(f"| {n} | {raw[0]} | {raw[1]} | {merged[0]} | {merged[1]} |")
    out.append(f"\nMerged: flags for the same service with at most {MERGE_GAP} calm samples between them form one incident.")
    gaps = [g for g in res["alerts"][names[0]] if g is not None]
    out.append("\nFalse alerts for different merge gaps\n")
    out.append("| Detector | " + " | ".join(f"gap {g}" for g in gaps) + " |")
    out.append("|---|" + "---|" * len(gaps))
    for n in names:
        out.append(f"| {n} | " + " | ".join(str(res["alerts"][n][g][1]) for g in gaps) + " |")
    return "\n".join(out)


def main() -> None:
    print(report(evaluate()))


if __name__ == "__main__":
    sys.exit(main())
