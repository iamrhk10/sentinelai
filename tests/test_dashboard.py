import os
import tempfile

os.environ["SENTINEL_DB"] = os.path.join(tempfile.mkdtemp(), "test_dashboard.db")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import STATIC_DIR, app  # noqa: E402

client = TestClient(app)


def test_dashboard_is_served():
    r = client.get("/dashboard")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert "SentinelAI" in r.text


def test_root_redirects_to_dashboard():
    r = client.get("/", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert r.headers["location"] == "/dashboard"


def test_baseline_endpoint():
    body = client.get("/baseline").json()
    assert set(body) == {"latency_ms", "error_rate", "cpu_percent", "requests_per_sec"}
    assert body["latency_ms"] == {"mean": 120.0, "std": 15.0}


def test_page_never_uses_innerhtml():
    # Incident text can come from outside systems. The page must render it as
    # plain text so a hostile value cannot run as script.
    html = (STATIC_DIR / "dashboard.html").read_text(encoding="utf-8")
    assert "innerHTML" not in html
    assert "document.write" not in html


def test_page_calls_the_real_endpoints():
    html = (STATIC_DIR / "dashboard.html").read_text(encoding="utf-8")
    for path in ["/baseline", "/health", "/incidents?limit=50", "/simulate?kind=", "/explain"]:
        assert path in html


def test_page_sends_the_api_key_header():
    html = (STATIC_DIR / "dashboard.html").read_text(encoding="utf-8")
    assert '"X-API-Key"' in html
