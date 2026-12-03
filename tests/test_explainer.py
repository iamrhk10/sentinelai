import os
import tempfile

os.environ["SENTINEL_DB"] = os.path.join(tempfile.mkdtemp(), "test_explainer.db")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.explainer import RuleBasedExplainer, get_explainer  # noqa: E402
from app.main import app  # noqa: E402
from app.simulator import generate_normal, make_anomaly  # noqa: E402

client = TestClient(app)


def _incident(sample):
    return {"id": 1, "service": sample["service"], "score": 0.7, "metrics": sample}


@pytest.mark.parametrize(
    "kind, expected",
    [
        ("error_burst", "failing requests"),
        ("cpu_saturation", "saturation"),
        ("latency_spike", "slower"),
    ],
)
def test_rule_explainer_matches_scenario(kind, expected):
    text = RuleBasedExplainer().explain(_incident(make_anomaly(kind, seed=3)))
    assert expected in text
    assert "Suggested checks" in text
    assert "not a confirmed diagnosis" in text


def test_unremarkable_sample_gets_fallback_explanation():
    text = RuleBasedExplainer().explain(_incident(generate_normal(1, seed=5)[0]))
    assert "No single metric" in text


def test_factory():
    assert isinstance(get_explainer("rule"), RuleBasedExplainer)
    with pytest.raises(ValueError):
        get_explainer("does-not-exist")


def test_explain_endpoint_stores_text():
    incident_id = client.post("/simulate?kind=error_burst").json()["incident_id"]
    r = client.post(f"/incidents/{incident_id}/explain")
    assert r.status_code == 200
    assert "failing requests" in r.json()["explanation"]
    # And it is persisted, not just returned:
    again = client.get(f"/incidents/{incident_id}").json()
    assert again["explanation"] == r.json()["explanation"]


def test_explain_missing_incident_is_404():
    assert client.post("/incidents/99999/explain").status_code == 404
