"""FastAPI app: ingest metrics, detect anomalies, store incidents."""
from __future__ import annotations

import logging
import os
import secrets
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Security
from fastapi.security import APIKeyHeader
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field

from .detector import AnomalyDetector
from .explainer import get_explainer
from .simulator import BASELINE, generate_normal, make_anomaly
from .storage import IncidentStore

log = logging.getLogger("sentinelai")

app = FastAPI(title="SentinelAI", version="0.1.0")

# Largest page /incidents will return, so one request can't dump the whole table.
MAX_INCIDENTS_LIMIT = 200

# Simple API key auth. Set SENTINEL_API_KEY to require an "X-API-Key" header on
# every API route except /health and the dashboard page itself. Leave it unset
# for local development: the API is then open, and a warning is logged.
API_KEY_HEADER = "X-API-Key"
_api_key_header = APIKeyHeader(name=API_KEY_HEADER, auto_error=False)


def require_api_key(provided: str | None = Security(_api_key_header)) -> None:
    expected = os.getenv("SENTINEL_API_KEY")
    if not expected:
        return
    # compare_digest takes the same time whether the first or last character
    # differs, so the key can't be guessed one character at a time.
    if provided is None or not secrets.compare_digest(provided.encode(), expected.encode()):
        raise HTTPException(
            status_code=401,
            detail="Missing or invalid API key",
            headers={"WWW-Authenticate": API_KEY_HEADER},
        )


if not os.getenv("SENTINEL_API_KEY"):
    log.warning("SENTINEL_API_KEY is not set: the API accepts requests without a key.")

protected = [Depends(require_api_key)]

# Module-level singletons keep the MVP simple. Later we can swap these for
# dependency injection when we need cleaner tests or multiple services.
store = IncidentStore(os.getenv("SENTINEL_DB", "sentinelai.db"))
detector = AnomalyDetector()
detector.fit(generate_normal(1000, seed=1))  # train a baseline on startup
explainer = get_explainer()  # rule-based by default; see SENTINEL_EXPLAINER


class Metric(BaseModel):
    service: str = "checkout-api"
    timestamp: str | None = None
    latency_ms: float = Field(ge=0)
    error_rate: float = Field(ge=0, le=1)
    cpu_percent: float = Field(ge=0, le=100)
    requests_per_sec: float = Field(ge=0)


STATIC_DIR = Path(__file__).parent / "static"


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/dashboard")


@app.get("/dashboard", include_in_schema=False)
def dashboard():
    """Serve the single-file dashboard page."""
    return FileResponse(STATIC_DIR / "dashboard.html")


@app.get("/health")
def health():
    return {"status": "ok", "detector_ready": detector.is_fitted}


@app.get("/baseline", dependencies=protected)
def baseline():
    """What 'normal' looks like, so the dashboard can show distance from normal
    without hard-coding the numbers a second time."""
    return {f: {"mean": mean, "std": std} for f, (mean, std) in BASELINE.items()}


@app.post("/ingest", dependencies=protected)
def ingest(metric: Metric):
    sample = metric.model_dump()
    is_anomaly, score = detector.score(sample)
    incident_id = store.add(sample, score) if is_anomaly else None
    return {"anomaly": is_anomaly, "score": round(score, 4), "incident_id": incident_id}


@app.post("/simulate", dependencies=protected)
def simulate(kind: str = "latency_spike"):
    """Inject a fake anomaly so you can see the whole pipeline work."""
    try:
        sample = make_anomaly(kind)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    is_anomaly, score = detector.score(sample)
    incident_id = store.add(sample, score) if is_anomaly else None
    return {"kind": kind, "anomaly": is_anomaly, "score": round(score, 4), "incident_id": incident_id}


@app.get("/incidents", dependencies=protected)
def list_incidents(limit: int = Query(50, ge=1, le=MAX_INCIDENTS_LIMIT)):
    return store.list(limit)


@app.get("/incidents/{incident_id}", dependencies=protected)
def get_incident(incident_id: int):
    incident = store.get(incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    return incident


@app.post("/incidents/{incident_id}/explain", dependencies=protected)
def explain_incident(incident_id: int):
    """Generate (or regenerate) a plain-English explanation and save it."""
    incident = store.get(incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    store.set_explanation(incident_id, explainer.explain(incident))
    return store.get(incident_id)
