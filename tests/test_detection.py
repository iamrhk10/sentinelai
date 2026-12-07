import numpy as np
import pytest

from app.detector import AnomalyDetector, WindowedDetector, window_features
from app.evaluation import PLAN, build_series, evaluate, report
from app.incidents import MERGE_GAP
from app.simulator import FEATURES, generate_normal


def _sample(**overrides):
    base = {"latency_ms": 100.0, "error_rate": 0.01, "cpu_percent": 40.0, "requests_per_sec": 200.0}
    base.update(overrides)
    return base


def test_window_features_shape_and_values():
    samples = [_sample(latency_ms=v) for v in (100, 200, 300, 400)]
    feats = window_features(samples, window=3)
    assert feats.shape == (4, len(FEATURES) * 3)
    # Columns: current (0-3), rolling mean (4-7), rolling std (8-11). Latency is column 0.
    assert feats[0, 4] == 100          # first sample: only itself in the window
    assert feats[2, 4] == pytest.approx(200)   # mean of 100, 200, 300
    assert feats[3, 4] == pytest.approx(300)   # window slides: 200, 300, 400
    assert feats[3, 8] == pytest.approx(np.std([200, 300, 400]))


def test_windowed_detector_needs_training_and_enough_data():
    det = WindowedDetector(window=10)
    with pytest.raises(RuntimeError):
        det.score_batch(generate_normal(20, seed=1))
    with pytest.raises(ValueError):
        det.fit(generate_normal(30, seed=1))


@pytest.mark.parametrize("make", [lambda: AnomalyDetector(), lambda: WindowedDetector(10)])
def test_both_detectors_flag_an_obvious_incident(make):
    det = make()
    det.fit(generate_normal(1500, seed=100))
    series = generate_normal(200, seed=7)
    for i in range(120, 124):
        series[i]["latency_ms"] = 2000.0   # far outside anything normal
    flags, scores = det.score_batch(series)
    assert flags[120:124].any()
    assert scores[120:124].max() > np.median(scores)


def test_build_series_labels_match_episodes():
    samples, labels, episodes = build_series(seed=3)
    assert len(samples) == len(labels)
    assert len(episodes) > 0
    assert labels.sum() == sum(length for _, _, length in episodes)
    known = {kind for kind, _ in PLAN}
    assert {kind for kind, _, _ in episodes} <= known
    # Episodes never overlap and never start in the quiet opening stretch.
    starts = [s for _, s, _ in episodes]
    assert min(starts) >= 100
    for (_, s1, l1), (_, s2, _) in zip(episodes, episodes[1:]):
        assert s1 + l1 < s2


def test_build_series_is_repeatable():
    a = build_series(seed=5)
    b = build_series(seed=5)
    assert a[2] == b[2]
    assert [s["latency_ms"] for s in a[0]] == [s["latency_ms"] for s in b[0]]


def test_evaluate_returns_sane_numbers_and_a_report():
    res = evaluate(seeds=range(2))
    assert set(res["agg"]) == {"single sample", "windowed (10)"}
    for name, a in res["agg"].items():
        assert a["tp"] + a["fn"] > 0
        assert 0 <= a["fp"] / a["normal"] <= 1
        assert all(0.5 <= x <= 1 for x in res["auc"][name])
    for name, by_gap in res["alerts"].items():
        raw_alerts, raw_false = by_gap[None]
        merged_alerts, merged_false = by_gap[MERGE_GAP]
        # Merging can only combine alerts, never add them.
        assert merged_alerts <= raw_alerts and merged_false <= raw_false
        assert raw_alerts == _flag_count(res, name)
    text = report(res)
    assert "Precision" in text and "slow_burn" in text
    assert "False alerts" in text


def _flag_count(res, name):
    a = res["agg"][name]
    return int(a["tp"] + a["fp"])
