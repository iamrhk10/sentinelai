"""FastAPI app: ingest metrics, detect anomalies, store incidents."""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field

from .live import LiveScorer
from .explainer import get_explainer
from .simulator import BASELINE, generate_normal, make_anomaly
from .storage import IncidentStore

app = FastAPI(title="SentinelAI", version="0.1.0")

# Module-level singletons keep the MVP simple. Later we can swap these for
# dependency injection when we need cleaner tests or multiple services.
store = IncidentStore(os.getenv("SENTINEL_DB", "sentinelai.db"))
# Single-sample or windowed detector, chosen by SENTINEL_DETECTOR (see app/live.py).
scorer = LiveScorer.from_env()
scorer.fit(generate_normal(1000, seed=1))  # train a baseline on startup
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
    return {"status": "ok", "detector_ready": scorer.is_fitted, "detector": scorer.kind}


@app.get("/baseline")
def baseline():
    """What 'normal' looks like, so the dashboard can show distance from normal
    without hard-coding the numbers a second time."""
    return {f: {"mean": mean, "std": std} for f, (mean, std) in BASELINE.items()}


@app.post("/ingest")
def ingest(metric: Metric):
    return _judge(metric.model_dump())


@app.post("/simulate")
def simulate(kind: str = "latency_spike"):
    """Inject a fake anomaly so you can see the whole pipeline work."""
    try:
        sample = make_anomaly(kind)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"kind": kind, **_judge(sample)}


def _judge(sample: dict) -> dict:
    """Score a sample, save an incident if it is an anomaly, and report back.

    `detector` says which model decided: in windowed mode a service's first few
    samples are judged by the single-sample model until its history is full.
    `history` is how many of the service's recent samples were looked at.
    """
    result = scorer.score(sample)
    incident_id = store.add(sample, result["score"]) if result["anomaly"] else None
    return {
        "anomaly": result["anomaly"],
        "score": round(result["score"], 4),
        "incident_id": incident_id,
        "detector": result["detector"],
        "history": result["history"],
    }


@app.get("/incidents")
def list_incidents(limit: int = 50):
    return store.list(limit)


@app.get("/incidents/{incident_id}")
def get_incident(incident_id: int):
    incident = store.get(incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    return incident


@app.post("/incidents/{incident_id}/explain")
def explain_incident(incident_id: int):
    """Generate (or regenerate) a plain-English explanation and save it."""
    incident = store.get(incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    store.set_explanation(incident_id, explainer.explain(incident))
    return store.get(incident_id)
