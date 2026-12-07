import os
import tempfile

# Point the app at a throwaway database BEFORE importing it.
os.environ["SENTINEL_DB"] = os.path.join(tempfile.mkdtemp(), "test.db")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app, tracker  # noqa: E402
from app.simulator import generate_normal  # noqa: E402

client = TestClient(app)


def setup_function():
    # Each test starts with no open incidents, so earlier tests' flags are not merged in.
    tracker.reset()


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["detector_ready"] is True


def test_normal_metric_is_not_flagged():
    sample = generate_normal(1, seed=123)[0]
    r = client.post("/ingest", json=sample)
    assert r.status_code == 200
    assert r.json()["anomaly"] is False


def test_anomaly_creates_incident():
    for kind in ["latency_spike", "error_burst", "cpu_saturation"]:
        tracker.reset()  # a fresh incident for each kind
        r = client.post(f"/simulate?kind={kind}")
        assert r.status_code == 200
        body = r.json()
        assert body["anomaly"] is True, kind
        assert body["incident_id"] is not None
        assert body["merged"] is False

    incidents = client.get("/incidents").json()
    assert len(incidents) >= 3
    one = client.get(f"/incidents/{incidents[0]['id']}")
    assert one.status_code == 200
    assert one.json()["flag_count"] == 1


def test_unknown_kind_and_missing_incident():
    assert client.post("/simulate?kind=nope").status_code == 400
    assert client.get("/incidents/99999").status_code == 404


def test_validation_rejects_bad_input():
    r = client.post("/ingest", json={"latency_ms": -5, "error_rate": 2,
                                     "cpu_percent": 50, "requests_per_sec": 100})
    assert r.status_code == 422
