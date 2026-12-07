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
3. Flagged samples are saved as incidents in SQLite. Consecutive flags for the
   same service join one incident instead of opening a new one each time (see
   [Merging flags into incidents](#merging-flags-into-incidents)).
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
| `POST /ingest` | Send one metric sample. Returns whether it was an anomaly, and if so the incident it opened or joined (`merged` says which). |
| `POST /simulate?kind=...` | Inject a fake anomaly: `latency_spike`, `error_burst` or `cpu_saturation`. Merged like any other flag. |
| `GET /incidents` | List stored incidents, newest first. |
| `GET /incidents/{id}` | One incident, including its explanation if there is one. |
| `POST /incidents/{id}/explain` | Generate and save a plain-English explanation. |
| `GET /baseline` | The "normal" values the explainer and dashboard compare against. |
| `GET /health` | Liveness check, used by the Docker healthcheck. |

## Merging flags into incidents

A real problem rarely trips the detector once. A minute-long latency spike
flags reading after reading, and the windowed detector keeps flagging for a few
samples after it ends. One incident per flag would mean being told about the
same problem again and again.

So a flag joins its service's open incident when at most 3 calm samples have
passed since that incident's last flag. Otherwise it opens a new one. A short
gap is allowed because noisy metrics often dip back to normal for a reading or
two in the middle of a real problem. A merged incident keeps a count of its
flags, the time of the latest one, and its worst reading, which is what the
score, the dashboard and the explainer describe. If a worse reading arrives
after an explanation was saved, the explanation is cleared so it never
describes numbers the incident no longer shows.

The live API counts calm samples per service in memory. A service that stops
sending can't produce calm samples, so its incident also closes after 5
minutes with no new flag. Both limits can be changed:

| Variable | Default | Meaning |
|---|---|---|
| `SENTINEL_MERGE_GAP` | `3` | Calm samples allowed between flags of one incident. `0` merges only back-to-back flags. |
| `SENTINEL_MERGE_IDLE_SECONDS` | `300` | Seconds without a flag before a service's incident closes. |

In the dashboard this means that clicking Simulate twice within 5 minutes adds
the second reading to the first incident, and a note says so.

## Tests

```bash
pytest -q
```

The suite covers the API, the explainer rules, input validation, merging flags
into incidents (on a series, live, and in storage, including upgrading an older
database), the evaluation, and the dashboard route. GitHub Actions runs it on every push, then builds the Docker
image and checks that the running container answers.

## Project layout

```
app/
  main.py          API endpoints
  detector.py      IsolationForest wrappers: single-sample and windowed
  incidents.py     merges consecutive flags for a service into one incident
  evaluation.py    labelled test series and a precision/recall report
  simulator.py     fake metrics, normal and anomalous
  storage.py       SQLite incident store
  explainer.py     rule-based explanations behind a swappable interface
  static/
    dashboard.html single-file dashboard, plain HTML and JavaScript
tests/             API, detection, incident merging, explainer and dashboard tests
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

### Merging flags cuts false alarms

The tables above judge every sample on its own. A person on call is told about
alerts, so the evaluation also counts those, first with one alert per flag and
then with consecutive flags merged into incidents (gap 3, as in the live API):

| Detector | Alerts, one per flag | False alerts, one per flag | Alerts, merged | False alerts, merged |
|---|---|---|---|---|
| single sample | 502 | 118 | 218 | 108 |
| windowed (10) | 1,482 | 806 | 216 | 120 |

There were 90 real incidents across the 5 series. A false alert is one that
does not overlap any of them.

- For the windowed detector, false alerts drop from 806 to 120 (85% fewer) and
  total alerts from 1,482 to 216. Most of its false alarms were the echo, and
  the echo starts right where the incident ends, so it now folds into the
  incident it belongs to instead of paging again.
- The single-sample detector has no echo, so merging mostly removes repeat
  alerts for real incidents (502 to 218). Its false alerts barely move (118 to
  108), because its mistakes are isolated readings in calm traffic.
- After merging the two detectors raise about the same number of false alerts,
  while the windowed one still catches slow problems sooner. That was the
  condition for moving it into the live API.
- Merging changes nothing at the sample level: precision, recall, catches and
  delays above are the same, because the same samples are flagged.
- Real incidents still produce more than one alert each (110 true alerts for
  90 incidents with the single-sample detector, 96 with the windowed one).
  The gradual ones, like drift, flag in bursts with longer quiet stretches in
  between.

The gap is a trade-off, and the evaluation prints a sweep:

| False alerts | gap 0 | gap 1 | gap 3 | gap 5 | gap 10 |
|---|---|---|---|---|---|
| single sample | 117 | 117 | 108 | 101 | 88 |
| windowed (10) | 187 | 152 | 120 | 108 | 98 |

A larger gap keeps lowering the count, but it also stitches together
unrelated flags, and in real traffic it could hide a second problem that starts
soon after the first. The simulated incidents are always 60 or more samples
apart, so this evaluation cannot measure that cost. Gap 3 takes most of the
gain and keeps incidents short-lived.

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
- Counting alerts instead of samples changed the picture. Merging flags into
  incidents removed most of the windowed detector's false alarms without
  touching the model at all.

## Limits

- The live API trains once at startup on simulated data and judges one sample
  at a time, so it cannot see trends. The windowed detector can, but it is
  only used in the evaluation for now.
- It flags roughly 1% of normal samples by design (the `contamination`
  setting), which would mean noisy alerts on real traffic. Merging removes
  repeats, not these isolated false flags.
- Which incident is open for each service is kept in memory, so after a
  restart the next flag opens a new incident even if the problem is ongoing.
- The explanation rules were written to fit the three simulated scenarios.
  They are a heuristic, not a diagnosis, and real systems would need rules
  based on real incidents.
- There is no authentication, and the metrics source is simulated.

## Next

- Use the windowed detector in the live API with a per-service history buffer,
  now that merged incidents keep its echo from raising extra alerts.
- A language-model explainer, with the rule-based one as a fallback.
