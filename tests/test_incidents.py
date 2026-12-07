import os
import sqlite3
import tempfile

# Point the app at a throwaway database BEFORE importing it.
os.environ["SENTINEL_DB"] = os.path.join(tempfile.mkdtemp(), "test_incidents.db")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.incidents import IncidentTracker, group_flags  # noqa: E402
from app.main import app, tracker  # noqa: E402
from app.simulator import generate_normal, make_anomaly  # noqa: E402
from app.storage import IncidentStore  # noqa: E402

client = TestClient(app)


def setup_function():
    tracker.reset()


# --- group_flags: the rule on a whole series --------------------------------

@pytest.mark.parametrize("flags, gap, expected", [
    ([], 3, []),
    ([0, 0, 0], 3, []),
    ([1, 1, 1], 0, [(0, 2)]),
    ([1, 0, 1], 0, [(0, 0), (2, 2)]),
    ([1, 0, 1], 1, [(0, 2)]),
    ([1, 0, 0, 0, 1], 3, [(0, 4)]),
    ([1, 0, 0, 0, 0, 1], 3, [(0, 0), (5, 5)]),
    ([0, 1, 1, 0, 0, 1, 0, 0, 0, 0, 0, 1], 2, [(1, 5), (11, 11)]),
])
def test_group_flags(flags, gap, expected):
    assert group_flags([bool(f) for f in flags], gap) == expected


def test_group_flags_rejects_negative_gap():
    with pytest.raises(ValueError):
        group_flags([True], -1)


# --- IncidentTracker: the same rule, live -----------------------------------

class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_tracker_merges_until_gap_is_exceeded():
    t = IncidentTracker(max_gap=2, clock=FakeClock())
    assert t.observe("api", True) is None   # nothing open: caller creates one
    t.opened("api", 7)
    assert t.observe("api", True) == 7      # back to back
    assert t.observe("api", False) is None
    assert t.observe("api", False) is None  # two calm samples: still open
    assert t.observe("api", True) == 7      # and the calm count resets
    for _ in range(3):
        t.observe("api", False)             # three calm samples: closed
    assert t.observe("api", True) is None


def test_tracker_keeps_services_apart():
    t = IncidentTracker(clock=FakeClock())
    t.observe("api", True)
    t.opened("api", 1)
    assert t.observe("db", True) is None
    t.opened("db", 2)
    assert t.observe("api", True) == 1
    assert t.observe("db", True) == 2


def test_tracker_closes_idle_incidents():
    clock = FakeClock()
    t = IncidentTracker(max_gap=3, max_idle_seconds=60, clock=clock)
    t.observe("api", True)
    t.opened("api", 1)
    clock.now = 59
    assert t.observe("api", True) == 1
    clock.now = 59 + 61                    # the service went quiet for too long
    assert t.observe("api", True) is None


# --- Storage -----------------------------------------------------------------

def test_add_flag_keeps_the_worst_reading_and_clears_stale_explanation(tmp_path):
    store = IncidentStore(str(tmp_path / "s.db"))
    first, worse, milder = (make_anomaly("latency_spike", seed=s) for s in (1, 2, 3))
    iid = store.add(first, 0.6)
    store.set_explanation(iid, "old")
    store.add_flag(iid, milder, 0.55)       # not worse: metrics and explanation stay
    inc = store.get(iid)
    assert (inc["flag_count"], inc["score"], inc["explanation"]) == (2, 0.6, "old")
    assert inc["metrics"] == first
    store.add_flag(iid, worse, 0.7)         # worse: becomes the incident's reading
    inc = store.get(iid)
    assert (inc["flag_count"], inc["score"], inc["explanation"]) == (3, 0.7, None)
    assert inc["metrics"] == worse
    assert inc["last_seen_at"] >= inc["created_at"]


def test_old_database_is_upgraded_in_place(tmp_path):
    path = str(tmp_path / "old.db")
    with sqlite3.connect(path) as conn:
        conn.execute(
            """CREATE TABLE incidents (
                id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL,
                service TEXT NOT NULL, score REAL NOT NULL, metrics TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open', explanation TEXT)"""
        )
        conn.execute(
            "INSERT INTO incidents (created_at, service, score, metrics) VALUES (?,?,?,?)",
            ("2026-01-01T00:00:00+00:00", "api", 0.6, "{}"),
        )
    inc = IncidentStore(path).get(1)
    assert inc["flag_count"] == 1
    assert inc["last_seen_at"] == "2026-01-01T00:00:00+00:00"


# --- API ---------------------------------------------------------------------

def _bad(service="checkout-api", seed=1):
    return {**make_anomaly("error_burst", seed=seed), "service": service}


def _calm(seed):
    # A clearly normal reading, close to the baseline averages.
    return {**generate_normal(1, seed=seed)[0], "latency_ms": 120.0, "error_rate": 0.01,
            "cpu_percent": 45.0, "requests_per_sec": 200.0}


def test_consecutive_flags_become_one_incident():
    ids = [client.post("/ingest", json=_bad(seed=s)).json() for s in range(4)]
    assert all(r["anomaly"] for r in ids)
    assert len({r["incident_id"] for r in ids}) == 1
    assert [r["merged"] for r in ids] == [False, True, True, True]
    inc = client.get(f"/incidents/{ids[0]['incident_id']}").json()
    assert inc["flag_count"] == 4


def test_a_short_calm_gap_still_merges_a_long_one_does_not():
    first = client.post("/ingest", json=_bad(seed=10)).json()["incident_id"]
    for s in range(tracker.max_gap):
        assert client.post("/ingest", json=_calm(s)).json()["anomaly"] is False
    assert client.post("/ingest", json=_bad(seed=11)).json()["incident_id"] == first
    for s in range(tracker.max_gap + 1):
        client.post("/ingest", json=_calm(s))
    second = client.post("/ingest", json=_bad(seed=12)).json()
    assert second["incident_id"] != first and second["merged"] is False


def test_other_services_get_their_own_incident():
    a = client.post("/ingest", json=_bad("checkout-api")).json()["incident_id"]
    b = client.post("/ingest", json=_bad("payments-api")).json()["incident_id"]
    assert a != b
    assert client.post("/ingest", json=_bad("checkout-api", seed=2)).json()["incident_id"] == a


def test_simulate_merges_too():
    a = client.post("/simulate?kind=latency_spike").json()
    b = client.post("/simulate?kind=cpu_saturation").json()
    assert b["merged"] is True and b["incident_id"] == a["incident_id"]
