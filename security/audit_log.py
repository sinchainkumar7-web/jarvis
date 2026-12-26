"""Local SQLite security audit log (records actions WITHOUT secrets or file bodies)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class AuditEntry:
    id: int
    action: str
    target_path: str
    status: str  # "OK", "BLOCKED", "ERROR", "CANCELLED"
    detail: str
    created_at: str


class AuditLogger:
    """Stores concise security events in SQLite without saving sensitive content."""

    def __init__(self, db_path: str | Path = "data/jarvis.db") -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    action TEXT NOT NULL,
                    target_path TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_audit_created
                    ON audit_logs(id DESC);
                """
            )

    def record(
        self,
        action: str,
        status: str,
        target_path: str = "",
        detail: str = "",
    ) -> None:
        clean_action = (action or "UNKNOWN").strip().upper()[:40]
        clean_status = (status or "OK").strip().upper()[:20]
        clean_target = (target_path or "")[:300]
        clean_detail = (detail or "")[:240]
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs (action, target_path, status, detail, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (clean_action, clean_target, clean_status, clean_detail, _utc_now()),
            )

    def list_recent(self, limit: int = 100) -> list[AuditEntry]:
        safe_limit = max(1, min(int(limit), 500))
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, action, target_path, status, detail, created_at
                FROM audit_logs
                ORDER BY id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        return [AuditEntry(**dict(row)) for row in rows]
