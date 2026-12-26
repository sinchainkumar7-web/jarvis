"""Feedback & controlled learning module backed by SQLite (Stage 5).

HONESTY & SAFETY RULES:
- Stores thumbs-up / thumbs-down ratings & user corrections separately.
- Unreviewed feedback stays status='pending' — NEVER trusted until approved!
- ONLY status='approved' corrections are injected as reference context.
- Clearly states that storing feedback does NOT alter underlying AI model weights.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from core.memory import contains_sensitive_secret

_WORD_RE = re.compile(r"[^\W\d_]{2,}", re.UNICODE)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class FeedbackEntry:
    id: int
    question: str
    answer: str
    rating: str  # "up" or "down"
    correction: str
    status: str  # "pending", "approved", "rejected"
    created_at: str
    updated_at: str


class FeedbackError(ValueError):
    """Raised when feedback input is invalid or contains secret tokens."""


class FeedbackStore:
    """SQLite store for ratings, corrections & human-approved learning examples."""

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
                CREATE TABLE IF NOT EXISTS feedback_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    question TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    rating TEXT NOT NULL CHECK(rating IN ('up', 'down')),
                    correction TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending'
                        CHECK(status IN ('pending', 'approved', 'rejected')),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_feedback_status
                    ON feedback_entries(status, id DESC);
                """
            )

    def _row_to_entry(self, row: sqlite3.Row) -> FeedbackEntry:
        return FeedbackEntry(
            id=int(row["id"]),
            question=str(row["question"]),
            answer=str(row["answer"]),
            rating=str(row["rating"]),
            correction=str(row["correction"]),
            status=str(row["status"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def add_feedback(
        self,
        question: str,
        answer: str,
        rating: str,
        correction: str = "",
    ) -> FeedbackEntry:
        clean_rating = (rating or "").strip().lower()
        if clean_rating not in {"up", "down"}:
            raise FeedbackError("Rating sirf 'up' ya 'down' ho sakti hai.")
        q = (question or "").strip()[:1000]
        a = (answer or "").strip()[:2000]
        c = (correction or "").strip()[:1500]
        if contains_sensitive_secret(q) or contains_sensitive_secret(c):
            raise FeedbackError("Security block: Feedback/correction me API key ya password allow nahi hai.")

        now = _utc_now()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO feedback_entries (question, answer, rating, correction, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'pending', ?, ?)
                """,
                (q, a, clean_rating, c, now, now),
            )
            fid = int(cur.lastrowid)
        return FeedbackEntry(fid, q, a, clean_rating, c, "pending", now, now)

    def list_entries(self, status_filter: Optional[str] = None) -> list[FeedbackEntry]:
        with self._connect() as conn:
            if status_filter in {"pending", "approved", "rejected"}:
                rows = conn.execute(
                    "SELECT * FROM feedback_entries WHERE status = ? ORDER BY id DESC",
                    (status_filter,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM feedback_entries ORDER BY id DESC").fetchall()
        return [self._row_to_entry(r) for r in rows]

    def set_status(self, entry_id: int, status: str) -> None:
        if status not in {"pending", "approved", "rejected"}:
            raise FeedbackError(f"Invalid status: {status}")
        with self._connect() as conn:
            conn.execute(
                "UPDATE feedback_entries SET status = ?, updated_at = ? WHERE id = ?",
                (status, _utc_now(), int(entry_id)),
            )

    def update_correction(self, entry_id: int, new_correction: str) -> None:
        c = (new_correction or "").strip()[:1500]
        if contains_sensitive_secret(c):
            raise FeedbackError("Security block: Correction me secret/password allow nahi hai.")
        with self._connect() as conn:
            conn.execute(
                "UPDATE feedback_entries SET correction = ?, updated_at = ? WHERE id = ?",
                (c, _utc_now(), int(entry_id)),
            )

    def delete_entry(self, entry_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM feedback_entries WHERE id = ?", (int(entry_id),))

    def format_approved_for_prompt(self, query: str, limit: int = 3) -> str:
        """Retrieve ONLY approved corrections relevant to the current question."""
        approved = [e for e in self.list_entries("approved") if e.correction.strip()]
        if not approved:
            return ""
        q_tokens = {w.lower() for w in _WORD_RE.findall(query or "")}
        if not q_tokens:
            return ""
        matched: list[tuple[int, FeedbackEntry]] = []
        for entry in approved:
            e_tokens = {w.lower() for w in _WORD_RE.findall(entry.question)}
            ov = len(q_tokens & e_tokens)
            if ov > 0:
                matched.append((ov, entry))
        if not matched:
            return ""
        matched.sort(key=lambda pair: pair[0], reverse=True)
        lines = [
            "Approved user corrections (reference context — does NOT alter model weights):"
        ]
        for _ov, e in matched[:limit]:
            lines.append(f"- Q: {e.question[:180]} | Preferred answer: {e.correction[:280]}")
        return "\n".join(lines)
