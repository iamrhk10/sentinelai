import os
import tempfile

import pytest

os.environ.setdefault("SENTINEL_DB", os.path.join(tempfile.mkdtemp(), "test.db"))

from fastapi.testclient import TestClient  # noqa: E402

import app.main as main  # noqa: E402
from app.live import LiveScorer  # noqa: E402
from app.simulator import generate_normal, make_anomaly  # noqa: E402

WINDOW = 10


@pytest.fixture(scope="module")
def trained():
    s = LiveScorer("windowed", window=WINDOW)
    s.fit(generate_normal(1000, seed=1))
    return s


@pytest.fixture
def windowed(trained):
    trained._history.clear()  # same trained model, empty history for each test
    return trained


def _feed(scorer, samples, service="checkout-api"):
    return [scorer.score({**s, "service": service}) for s in samples]


def test_from_env_defaults_to_single(monkeypatch):
    monkeypatch.delenv("SENTINEL_DETECTOR", raising=False)
    monkeypatch.delenv("SENTINEL_WINDOW", raising=False)
    s = LiveScorer.from_env()
    assert s.kind == "single" and s.windowed is None


def test_from_env_reads_detector_and_window(monkeypatch):
    monkeypatch.setenv("SENTINEL_DETECTOR", " Windowed ")
    monkeypatch.setenv("SENTINEL_WINDOW", "5")
    s = LiveScorer.from_env()
    assert s.kind == "windowed" and s.window == 5 and s.windowed.window == 5


@pytest.mark.parametrize("env", [{"SENTINEL_DETECTOR": "magic"},
                                 {"SENTINEL_WINDOW": "ten"},
                                 {"SENTINEL_WINDOW": "1"}])
def test_from_env_rejects_bad_settings(monkeypatch, env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    with pytest.raises(ValueError):
        LiveScorer.from_env()


def test_single_mode_keeps_no_history():
    s = LiveScorer("single")
    s.fit(generate_normal(200, seed=2))
    results = _feed(s, generate_normal(5, seed=3))
    assert {r["detector"] for r in results} == {"single"}
    assert s.history_size("checkout-api") == 0


def test_windowed_uses_single_detector_until_history_is_full(windowed):
    results = _feed(windowed, generate_normal(WINDOW + 5, seed=4))
    assert [r["detector"] for r in results] == ["single"] * (WINDOW - 1) + ["windowed"] * 6
    assert [r["history"] for r in results] == list(range(1, WINDOW + 1)) + [WINDOW] * 5
    assert windowed.history_size("checkout-api") == WINDOW  # never grows past the window


def test_each_service_has_its_own_history(windowed):
    _feed(windowed, generate_normal(WINDOW, seed=5), service="a")
    _feed(windowed, generate_normal(3, seed=6), service="b")
    assert windowed.history_size("a") == WINDOW
    assert windowed.history_size("b") == 3
    # A full window for "a" does not let "b" skip its warm-up.
    assert _feed(windowed, generate_normal(1, seed=7), service="b")[0]["detector"] == "single"


def test_number_of_services_is_capped(trained):
    s = LiveScorer("windowed", window=WINDOW, max_services=3)
    s.single, s.windowed = trained.single, trained.windowed  # reuse trained models
    for name in ["a", "b", "c"]:
        _feed(s, generate_normal(2, seed=8), service=name)
    _feed(s, generate_normal(1, seed=9), service="a")  # "a" is now the most recent
    _feed(s, generate_normal(1, seed=10), service="d")  # evicts "b", the stalest
    assert s.history_size("b") == 0
    assert s.history_size("a") == 3 and s.history_size("d") == 1


def test_windowed_mode_is_quiet_on_normal_traffic(windowed):
    results = _feed(windowed, generate_normal(300, seed=11))[WINDOW:]
    flagged = sum(r["anomaly"] for r in results)
    assert flagged / len(results) < 0.05


def test_windowed_mode_flags_a_spike_after_warm_up(windowed):
    _feed(windowed, generate_normal(WINDOW, seed=12))
    r = windowed.score(make_anomaly("latency_spike", seed=13))
    assert r["detector"] == "windowed" and r["anomaly"] is True


def test_api_in_windowed_mode(monkeypatch, windowed):
    monkeypatch.setattr(main, "scorer", windowed)
    client = TestClient(main.app)
    assert client.get("/health").json()["detector"] == "windowed"

    bodies = []
    for sample in generate_normal(WINDOW, seed=14):
        sample["service"] = "payments-api"
        r = client.post("/ingest", json=sample)
        assert r.status_code == 200
        bodies.append(r.json())
    assert bodies[0]["detector"] == "single" and bodies[0]["history"] == 1
    assert bodies[-1]["detector"] == "windowed" and bodies[-1]["history"] == WINDOW

    r = client.post("/simulate?kind=error_burst").json()
    assert r["anomaly"] is True and r["incident_id"] is not None
