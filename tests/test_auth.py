import os
import tempfile

os.environ["SENTINEL_DB"] = os.path.join(tempfile.mkdtemp(), "test_auth.db")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import MAX_INCIDENTS_LIMIT, app  # noqa: E402

client = TestClient(app)
KEY = "test-key-123"


@pytest.fixture
def key_required(monkeypatch):
    monkeypatch.setenv("SENTINEL_API_KEY", KEY)


@pytest.mark.parametrize(
    "method,path",
    [
        ("get", "/baseline"),
        ("get", "/incidents"),
        ("get", "/incidents/1"),
        ("post", "/simulate?kind=error_burst"),
        ("post", "/incidents/1/explain"),
    ],
)
def test_protected_routes_reject_missing_key(key_required, method, path):
    r = getattr(client, method)(path)
    assert r.status_code == 401


def test_ingest_rejects_missing_key(key_required):
    r = client.post("/ingest", json={"latency_ms": 1, "error_rate": 0, "cpu_percent": 1, "requests_per_sec": 1})
    assert r.status_code == 401


def test_wrong_key_is_rejected(key_required):
    assert client.get("/incidents", headers={"X-API-Key": "nope"}).status_code == 401


def test_right_key_is_accepted(key_required):
    assert client.get("/incidents", headers={"X-API-Key": KEY}).status_code == 200


def test_health_and_dashboard_stay_open(key_required):
    assert client.get("/health").status_code == 200
    assert client.get("/dashboard").status_code == 200


def test_no_key_configured_means_open(monkeypatch):
    monkeypatch.delenv("SENTINEL_API_KEY", raising=False)
    assert client.get("/incidents").status_code == 200


@pytest.mark.parametrize("limit", [0, -1, MAX_INCIDENTS_LIMIT + 1, 10**9])
def test_incident_limit_is_bounded(limit):
    assert client.get(f"/incidents?limit={limit}").status_code == 422


def test_incident_limit_at_max_is_fine():
    assert client.get(f"/incidents?limit={MAX_INCIDENTS_LIMIT}").status_code == 200
