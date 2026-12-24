from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def connect(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS operations (
            request_id TEXT PRIMARY KEY,
            operation TEXT NOT NULL,
            instance_id TEXT NOT NULL,
            reason TEXT NOT NULL,
            requested_by TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            approved_by TEXT,
            approved_at TEXT
        );
        CREATE TABLE IF NOT EXISTS audit_events (
            sequence INTEGER PRIMARY KEY AUTOINCREMENT,
            occurred_at TEXT NOT NULL,
            actor TEXT NOT NULL,
            event_type TEXT NOT NULL,
            request_id TEXT,
            details_json TEXT NOT NULL,
            previous_hash TEXT NOT NULL,
            event_hash TEXT NOT NULL
        );
        CREATE TRIGGER IF NOT EXISTS audit_no_update
        BEFORE UPDATE ON audit_events BEGIN SELECT RAISE(ABORT, 'audit events are append-only'); END;
        CREATE TRIGGER IF NOT EXISTS audit_no_delete
        BEFORE DELETE ON audit_events BEGIN SELECT RAISE(ABORT, 'audit events are append-only'); END;
        """
    )
    return db


def append_event(
    db: sqlite3.Connection,
    *,
    actor: str,
    event_type: str,
    request_id: str | None,
    details: dict[str, Any],
) -> str:
    occurred_at = datetime.now(timezone.utc).isoformat()
    details_json = json.dumps(details, sort_keys=True, separators=(",", ":"))
    previous = db.execute(
        "SELECT event_hash FROM audit_events ORDER BY sequence DESC LIMIT 1"
    ).fetchone()
    previous_hash = previous["event_hash"] if previous else "0" * 64
    body = "\n".join((occurred_at, actor, event_type, request_id or "", details_json, previous_hash))
    event_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
    db.execute(
        """INSERT INTO audit_events
           (occurred_at, actor, event_type, request_id, details_json, previous_hash, event_hash)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (occurred_at, actor, event_type, request_id, details_json, previous_hash, event_hash),
    )
    return event_hash


def verify_chain(path: Path) -> tuple[bool, int]:
    db = connect(path)
    previous_hash = "0" * 64
    count = 0
    for row in db.execute("SELECT * FROM audit_events ORDER BY sequence"):
        body = "\n".join(
            (row["occurred_at"], row["actor"], row["event_type"], row["request_id"] or "",
             row["details_json"], previous_hash)
        )
        expected = hashlib.sha256(body.encode("utf-8")).hexdigest()
        if row["previous_hash"] != previous_hash or row["event_hash"] != expected:
            db.close()
            return False, count
        previous_hash = expected
        count += 1
    db.close()
    return True, count
