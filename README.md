# SentinelAI

A small FastAPI service that ingests application metrics, flags anomalies with a
scikit-learn IsolationForest baseline, and stores them as incidents in SQLite.
AI-assisted root-cause explanations are the planned next step.

## Run it (macOS)

```bash
cd sentinelai
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000/docs for the interactive API page.

## Try it

- `POST /simulate?kind=latency_spike` (or `error_burst`, `cpu_saturation`) injects a fake anomaly
- `POST /ingest` sends your own metric sample
- `GET /incidents` and `GET /incidents/{id}` show what was stored

## Tests

```bash
pytest -q
```

## Layout

- `app/simulator.py` fake metrics, normal and anomalous
- `app/detector.py` IsolationForest baseline
- `app/storage.py` SQLite incident store
- `app/main.py` API endpoints
- `tests/` API tests

## Known limits

The baseline is trained once on simulated data at startup, flags about 1% of
normal samples by design, and looks at one sample at a time rather than trends.
