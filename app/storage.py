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
                    explanation TEXT,
                    last_seen_at TEXT,
                    flag_count INTEGER NOT NULL DEFAULT 1
                )"""
            )
            # Databases made before incidents could merge lack the last two
            # columns. Add them in place so existing incidents are kept.
            have = {r["name"] for r in conn.execute("PRAGMA table_info(incidents)")}
            if "last_seen_at" not in have:
                conn.execute("ALTER TABLE incidents ADD COLUMN last_seen_at TEXT")
            if "flag_count" not in have:
                conn.execute("ALTER TABLE incidents ADD COLUMN flag_count INTEGER NOT NULL DEFAULT 1")
            conn.execute("UPDATE incidents SET last_seen_at = created_at WHERE last_seen_at IS NULL")

    def add(self, sample: dict, score: float) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO incidents (created_at, last_seen_at, service, score, metrics)"
                " VALUES (?,?,?,?,?)",
                (now, now, sample.get("service", "unknown"), score, json.dumps(sample)),
            )
            return cur.lastrowid

    def add_flag(self, incident_id: int, sample: dict, score: float) -> None:
        """Record another flagged sample on an existing incident.

        The incident keeps the worst reading seen so far as its metrics and
        score, since that is what the explainer and dashboard describe. When a
        worse reading replaces it, a saved explanation no longer matches the
        metrics, so it is cleared and can be generated again.
        """
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "UPDATE incidents SET flag_count = flag_count + 1, last_seen_at = ? WHERE id = ?",
                (now, incident_id),
            )
            conn.execute(
                "UPDATE incidents SET score = ?, metrics = ?, explanation = NULL"
                " WHERE id = ? AND score < ?",
                (score, json.dumps(sample), incident_id, score),
            )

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
