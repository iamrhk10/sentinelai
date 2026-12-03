"""Incident storage in SQLite (a single file, built into Python, no server needed)."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone


class IncidentStore:
    def __init__(self, path: str = "sentinelai.db"):
        self.path = path
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS incidents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    service TEXT NOT NULL,
                    score REAL NOT NULL,
                    metrics TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    explanation TEXT
                )"""
            )

    def add(self, sample: dict, score: float) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO incidents (created_at, service, score, metrics) VALUES (?,?,?,?)",
                (
                    datetime.now(timezone.utc).isoformat(),
                    sample.get("service", "unknown"),
                    score,
                    json.dumps(sample),
                ),
            )
            return cur.lastrowid

    def list(self, limit: int = 50) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM incidents ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row(r) for r in rows]

    def get(self, incident_id: int) -> dict | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM incidents WHERE id = ?", (incident_id,)
            ).fetchone()
        return self._row(row) if row else None

    def set_explanation(self, incident_id: int, text: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE incidents SET explanation = ? WHERE id = ?", (text, incident_id)
            )

    @staticmethod
    def _row(row: sqlite3.Row) -> dict:
        d = dict(row)
        d["metrics"] = json.loads(d["metrics"])
        return d
