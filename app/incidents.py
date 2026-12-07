"""Turn individual anomaly flags into incidents.

A real problem rarely produces a single flagged sample. A latency spike that
lasts a minute trips the detector on many readings in a row, and the windowed
detector keeps flagging for a few samples after it ends because its rolling
window still holds the bad readings. Raising one incident per flag would page
someone again and again for the same thing.

So flags for the same service are merged: a new flag joins the service's open
incident as long as only a few calm samples (``max_gap``) have passed since
that incident's last flag. Allowing a short gap matters because noisy metrics
dip back to normal for a reading or two in the middle of a real problem.

Two pieces share that rule:
- ``group_flags`` works on a whole recorded series and is used by the evaluation.
- ``IncidentTracker`` applies it live, one sample at a time, in the API.
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Sequence

# How many calm samples may sit between two flags that still belong to the same
# incident. Chosen from the sweep in app/evaluation.py: 3 removes most repeat
# alerts, and larger values gain little while risking merging separate problems.
MERGE_GAP = 3

# The live API cannot count calm samples for a service that stops sending, so
# an incident also closes after this many seconds without a new flag.
MERGE_IDLE_SECONDS = 300.0


def group_flags(flags: Sequence[bool], max_gap: int = MERGE_GAP) -> list[tuple[int, int]]:
    """Merge flagged positions in a time-ordered series into incidents.

    Returns (first, last) index pairs, both inclusive. Two flags join the same
    incident when at most ``max_gap`` unflagged samples lie between them.
    """
    if max_gap < 0:
        raise ValueError("max_gap must be 0 or more")
    groups: list[list[int]] = []
    for i, flagged in enumerate(flags):
        if not flagged:
            continue
        if groups and i - groups[-1][1] - 1 <= max_gap:
            groups[-1][1] = i
        else:
            groups.append([i, i])
    return [(a, b) for a, b in groups]


class IncidentTracker:
    """Remembers, per service, which incident is still open.

    Call ``observe`` for every sample the detector judges, flagged or not. For a
    flagged sample it returns the id of the open incident to add the flag to, or
    None when a new incident should be created, in which case report its id with
    ``opened``. State lives in memory, so a restart starts fresh incidents.
    """

    def __init__(
        self,
        max_gap: int = MERGE_GAP,
        max_idle_seconds: float = MERGE_IDLE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ):
        if max_gap < 0:
            raise ValueError("max_gap must be 0 or more")
        self.max_gap = max_gap
        self.max_idle_seconds = max_idle_seconds
        self.clock = clock
        # service -> [incident id, calm samples since its last flag, time of last flag]
        self._open: dict[str, list] = {}
        # The API serves requests on several threads. Callers hold this lock
        # around observe() and opened() so two flags cannot both open an incident.
        self.lock = threading.Lock()

    def observe(self, service: str, flagged: bool) -> int | None:
        state = self._open.get(service)
        if state is not None and self.clock() - state[2] > self.max_idle_seconds:
            del self._open[service]
            state = None
        if not flagged:
            if state is not None:
                state[1] += 1
                if state[1] > self.max_gap:
                    del self._open[service]
            return None
        if state is None:
            return None
        state[1] = 0
        state[2] = self.clock()
        return state[0]

    def opened(self, service: str, incident_id: int) -> None:
        self._open[service] = [incident_id, 0, self.clock()]

    def reset(self) -> None:
        self._open.clear()
