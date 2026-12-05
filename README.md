# SentinelAI

![CI](https://github.com/iamrhk10/sentinelai/actions/workflows/ci.yml/badge.svg)

A small FastAPI service that ingests application metrics, flags anomalies with a
scikit-learn IsolationForest baseline, and stores them as incidents in SQLite.
AI-assisted root-cause explanations are the planned next step.

## Run it (macOS)

```bash
cd sentinelai
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
```

`requirements.txt` holds what the service needs to run; `requirements-dev.txt`
adds the test tools.

## Run with Docker

```bash
docker build -t sentinelai .
docker run -d --name sentinelai -p 8000:8000 -v sentinelai-data:/data sentinelai
```

Open http://127.0.0.1:8000. Incidents are kept in the `sentinelai-data` volume,
so they survive restarts and rebuilds. Check health with `docker ps` (look for
"healthy"), read logs with `docker logs sentinelai`, and stop it with
`docker rm -f sentinelai`.

Open http://127.0.0.1:8000 for the dashboard, or http://127.0.0.1:8000/docs for the interactive API page.

## Try it

- `POST /simulate?kind=latency_spike` (or `error_burst`, `cpu_saturation`) injects a fake anomaly
- `POST /ingest` sends your own metric sample
- `GET /incidents` and `GET /incidents/{id}` show what was stored
- `POST /incidents/{id}/explain` writes a plain-English explanation onto the incident

## Tests

```bash
pytest -q
```

## Layout

- `app/simulator.py` fake metrics, normal and anomalous
- `app/detector.py` IsolationForest baseline
- `app/storage.py` SQLite incident store
- `app/explainer.py` rule-based explanations behind a swappable interface (an LLM version can plug in later)
- `app/main.py` API endpoints
- `app/static/dashboard.html` single-file dashboard (plain HTML and JavaScript, no build step)
- `tests/` API tests

## Known limits

The baseline is trained once on simulated data at startup, flags about 1% of
normal samples by design, and looks at one sample at a time rather than trends.
