# SentinelAI

![CI](https://github.com/iamrhk10/sentinelai/actions/workflows/ci.yml/badge.svg)

SentinelAI watches application metrics, flags unusual behaviour with a
machine-learning baseline, stores each anomaly as an incident, and explains in
plain English what probably went wrong and what to check first.

It is a learning project built end to end: API, model, storage, dashboard,
tests, Docker and CI. The metrics are simulated, so you can run the whole thing
without any real system behind it.

![SentinelAI dashboard showing three incidents and an explanation](docs/dashboard.png)

## How it works

```mermaid
flowchart LR
    SRC["Metric source<br/>(simulator or your service)"] -->|"POST /ingest"| API["FastAPI app"]
    API --> DET["IsolationForest<br/>detector"]
    DET -->|"anomaly found"| DB[("SQLite<br/>incidents")]
    DB --> API
    API -->|"POST /incidents/{id}/explain"| EXP["Explainer<br/>(rule-based)"]
    EXP -->|"saved on the incident"| DB
    UI["Dashboard"] <-->|"REST calls"| API
```

1. A metric sample arrives: latency, error rate, CPU and requests per second.
2. An IsolationForest, trained only on normal traffic, scores it. Samples that
   are easy to separate from the normal cloud of points are flagged.
3. Flagged samples are saved as incidents in SQLite.
4. Asking for an explanation measures how far each metric is from normal (in
   standard deviations), matches the pattern against a set of rules, and saves
   a likely cause and suggested checks on the incident.

## Run it

**With Docker** (nothing else to install):

```bash
docker build -t sentinelai .
docker run -d --name sentinelai -p 8000:8000 -v sentinelai-data:/data sentinelai
```

**Without Docker** (macOS or Linux):

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
```

Then open http://127.0.0.1:8000 for the dashboard, or
http://127.0.0.1:8000/docs for the interactive API page. Click one of the
Simulate buttons to create an incident, select it, and choose Explain incident.

Incidents are kept in a SQLite file. With Docker it lives in the
`sentinelai-data` volume, so it survives restarts and rebuilds.

## API

| Method and path | What it does |
|---|---|
| `POST /ingest` | Send one metric sample. Returns whether it was an anomaly and creates an incident if so. |
| `POST /simulate?kind=...` | Inject a fake anomaly: `latency_spike`, `error_burst` or `cpu_saturation`. |
| `GET /incidents?limit=50` | List stored incidents, newest first. `limit` is 1 to 200 (default 50). |
| `GET /incidents/{id}` | One incident, including its explanation if there is one. |
| `POST /incidents/{id}/explain` | Generate and save a plain-English explanation. |
| `GET /baseline` | The "normal" values the explainer and dashboard compare against. |

### API key

Set `SENTINEL_API_KEY` to require a key. Every route above then needs an
`X-API-Key` header with that value, and answers `401` without it. `/health`
and the dashboard page stay open; the dashboard asks for the key once and
keeps it in the browser.

```bash
export SENTINEL_API_KEY="$(openssl rand -hex 32)"
docker run -d --name sentinelai -p 8000:8000 -v sentinelai-data:/data \
  -e SENTINEL_API_KEY sentinelai
curl -H "X-API-Key: $SENTINEL_API_KEY" http://127.0.0.1:8000/incidents
```

With no key set the API is open, which is handy locally, and the server logs a
warning at startup.
| `GET /health` | Liveness check, used by the Docker healthcheck. |

## Tests

```bash
pytest -q
```

The suite covers the API, the explainer rules, input validation, and the
dashboard route. GitHub Actions runs it on every push, then builds the Docker
image and checks that the running container answers.

## Project layout

```
app/
  main.py          API endpoints
  detector.py      IsolationForest wrappers: single-sample and windowed
  evaluation.py    labelled test series and a precision/recall report
  simulator.py     fake metrics, normal and anomalous
  storage.py       SQLite incident store
  explainer.py     rule-based explanations behind a swappable interface
  static/
    dashboard.html single-file dashboard, plain HTML and JavaScript
tests/             API, explainer and dashboard tests
Dockerfile         non-root image with a healthcheck
.github/workflows/ CI: tests, then Docker build and smoke test
```

## Evaluation

A detector you have not measured is a guess, so `app/evaluation.py` hides
labelled problems inside simulated traffic and scores two detectors against
the known truth:

```bash
python -m app.evaluation
```

- **single sample**: what the live API uses today. Each reading is judged alone.
- **windowed (10)**: each reading is judged together with the average and spread
  of the last 10. It needs a time-ordered series, so it is not wired into the
  live API yet.

Results over 5 random series of 2,400 samples (15 incidents of each type):

| Detector | Precision | Recall | False alarm rate | False alarm rate, calm periods only |
|---|---|---|---|---|
| single sample | 0.76 | 0.35 | 0.011 | 0.011 |
| windowed (10) | 0.46 | 0.61 | 0.074 | 0.020 |

| Incident type | Length | Caught (single) | Caught (windowed) | Median delay (single) | Median delay (windowed) |
|---|---|---|---|---|---|
| latency_spike | 3 | 15/15 | 15/15 | 0 | 0 |
| error_burst | 3 | 15/15 | 15/15 | 0 | 0 |
| cpu_saturation | 3 | 15/15 | 15/15 | 0 | 0 |
| sustained_shift | 15 | 15/15 | 15/15 | 1 | 1 |
| drift | 30 | 15/15 | 15/15 | 13 | 8 |
| slow_burn | 20 | 14/15 | 15/15 | 9 | 5 |

What this says, and what it does not:

- Loud incidents are caught instantly by both. Windowing adds nothing there.
- Windowing flags slow problems sooner (a drift after 8 samples instead of 13,
  a slow burn after 5 instead of 9), and recall is higher.
- The price is noise. In calm periods it raises about twice as many false
  alarms, and it keeps alerting for several samples after an incident ends,
  because the rolling window still contains the bad readings. Most of its
  headline false alarm rate is that echo.
- I expected the sustained shift to separate the two detectors and it did not:
  three metrics moved together, which was unusual enough on its own. The
  `slow_burn` scenario (one metric, under 2 standard deviations) was added
  after seeing that, so treat it as a case chosen to show where windowing
  helps, not as a neutral benchmark.
- Differences like 14/15 against 15/15 are within noise at this sample size.
  The delay differences are more convincing but still come from simulated data
  with 15 incidents per type, so none of this proves anything about real
  traffic.

The natural fix for the echo is to merge consecutive flags into one incident
before alerting, which is the next thing to build before putting the windowed
detector in the live path.

## Design decisions

- **Train on normal data only.** Real incidents are rare and come in endless
  varieties, so the model learns what normal looks like and flags departures
  from it, instead of needing labelled examples of every failure.
- **A swappable explainer.** Explanations sit behind a small interface. Today
  it is rule-based, so the project runs offline with no API key. A language
  model version can implement the same method without touching the rest.
- **SQLite.** One file, no server, and enough for a single-service project.
- **The dashboard never builds HTML from strings.** Incident text can come from
  outside systems, so the page writes it as plain text. A test fails if
  `innerHTML` appears in the page.
- **Small, boring container.** Slim base image, dependencies installed before
  code so rebuilds are fast, non-root user, data kept in a volume.

## What I learned building it

- My first simulated latency spike was too gentle and the model missed it. Real
  latency problems drag CPU and throughput with them, so I made the simulator
  do the same. Tests of a detector are also tests of the data you feed it.
- A z-score (distance from normal in standard deviations) is a simple way to
  turn raw numbers into something a person can read at a glance.
- Writing the explainer as an interface first made it obvious where a language
  model would plug in later.
- CI paid for itself immediately: a broken Dockerfile now fails on GitHub
  before anyone else runs it.
- I assumed windowing would clearly beat the single-sample detector. Measuring
  it showed a trade-off instead: earlier detection of slow problems, paid for
  with more false alarms and an echo after each incident.

## Limits

- The live API trains once at startup on simulated data and judges one sample
  at a time, so it cannot see trends. The windowed detector can, but it is
  only used in the evaluation for now.
- It flags roughly 1% of normal samples by design (the `contamination`
  setting), which would mean noisy alerts on real traffic.
- The explanation rules were written to fit the three simulated scenarios.
  They are a heuristic, not a diagnosis, and real systems would need rules
  based on real incidents.
- Authentication is a single shared API key (no users, roles or rotation),
  and the metrics source is simulated.

## Next

- Merge consecutive flags into one incident, then use the windowed detector in
  the live API with a per-service history buffer.
- A language-model explainer, with the rule-based one as a fallback.
