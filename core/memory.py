"""Persistent, user-approved local memory system backed by SQLite (Stage 3).

PRIVACY & SAFETY RULES:
- Stores ONLY non-secret user preferences & facts.
- Automatically blocks passwords, API keys, OTPs, CVVs, and secret tokens.
- Prevents duplicate entries via normalized text comparison.
- Supports approval queue: only approved=1 memories are injected into AI context.
- Parameterized SQL queries only (no SQL injection).
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

_WORD_RE = re.compile(r"[^\W\d_]{2,}", re.UNICODE)

# Patterns that indicate a secret/credential must NEVER be saved to memory.
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bAQ\.[A-Za-z0-9._\-]{8,}"),
    re.compile(r"\bAIza[A-Za-z0-9_\-]{12,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"\bgsk_[A-Za-z0-9_\-]{10,}"),
    re.compile(r"\bbearer\s+[A-Za-z0-9._\-+/=]{10,}", re.IGNORECASE),
    re.compile(r"\b(password|passwd|api[_\s]?key|secret[_\s]?key|cvv|otp)\s*[:=]", re.IGNORECASE),
)

_STOPWORDS = frozenset(
    {
        "the", "and", "for", "that", "this", "with", "from", "your", "have", "are",
        "was", "were", "will", "what", "when", "where", "which", "about", "into",
        "hai", "hain", "mera", "meri", "mere", "aap", "kya", "kaise", "aur", "par",
        "mein", "ko", "ka", "ki", "ke", "se", "to", "hi", "ek", "is", "it", "in", "on",
    }
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _normalize(text: str) -> str:
    return " ".join((text or "").strip().lower().split())


def contains_sensitive_secret(text: str) -> bool:
    raw = text or ""
    return any(pat.search(raw) for pat in _SECRET_PATTERNS)


class MemoryError(ValueError):
    """Raised when memory input is empty, duplicate, or contains a secret."""


@dataclass(frozen=True)
class MemoryItem:
    id: int
    category: str
    content: str
    approved: bool
    source: str
    created_at: str
    updated_at: str


class MemoryStore:
    """SQLite-backed approved personal memory with deduplication & secret blocking."""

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
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL DEFAULT 'preference',
                    content TEXT NOT NULL,
                    normalized TEXT NOT NULL UNIQUE,
                    approved INTEGER NOT NULL DEFAULT 0,
                    source TEXT NOT NULL DEFAULT 'user',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_memories_approved
                    ON memories(approved, updated_at DESC);
                """
            )

    def _row_to_item(self, row: sqlite3.Row) -> MemoryItem:
        return MemoryItem(
            id=int(row["id"]),
            category=str(row["category"]),
            content=str(row["content"]),
            approved=bool(row["approved"]),
            source=str(row["source"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def add_memory(
        self,
        content: str,
        category: str = "preference",
        approved: bool = False,
        source: str = "user",
    ) -> MemoryItem:
        clean = " ".join((content or "").strip().split())
        if len(clean) < 3:
            raise MemoryError("Memory kam se kam 3 characters ki honi chahiye.")
        if len(clean) > 400:
            raise MemoryError("Memory maximum 400 characters ki ho sakti hai.")
        if contains_sensitive_secret(clean):
            raise MemoryError(
                "Security block: Passwords, API keys, OTP ya CVV memory me save karna allowed nahi hai."
            )

        norm = _normalize(clean)
        clean_cat = (category or "preference").strip().lower()[:32]
        now = _utc_now()
        try:
            with self._connect() as conn:
                cursor = conn.execute(
                    """
                    INSERT INTO memories (category, content, normalized, approved, source, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (clean_cat, clean, norm, 1 if approved else 0, source[:40], now, now),
                )
                mid = int(cursor.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise MemoryError("Ye memory pehle se saved hai (duplicate blocked).") from exc

        return MemoryItem(
            id=mid,
            category=clean_cat,
            content=clean,
            approved=bool(approved),
            source=source[:40],
            created_at=now,
            updated_at=now,
        )

    def list_memories(
        self,
        search: str = "",
        approved_only: Optional[bool] = None,
    ) -> list[MemoryItem]:
        clauses: list[str] = []
        params: list[object] = []
        if approved_only is True:
            clauses.append("approved = 1")
        elif approved_only is False:
            clauses.append("approved = 0")
        needle = _normalize(search)
        if needle:
            clauses.append("(normalized LIKE ? OR LOWER(category) LIKE ?)")
            params.extend([f"%{needle}%", f"%{needle}%"])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM memories {where} ORDER BY approved DESC, updated_at DESC, id DESC"
        with self._connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [self._row_to_item(r) for r in rows]

    def set_approved(self, memory_id: int, approved: bool) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE memories SET approved = ?, updated_at = ? WHERE id = ?",
                (1 if approved else 0, _utc_now(), int(memory_id)),
            )

    def update_memory(self, memory_id: int, new_content: str, category: Optional[str] = None) -> None:
        clean = " ".join((new_content or "").strip().split())
        if len(clean) < 3 or len(clean) > 400:
            raise MemoryError("Memory 3 se 400 characters ke beech honi chahiye.")
        if contains_sensitive_secret(clean):
            raise MemoryError("Security block: Secret/password memory me save nahi kar sakte.")
        norm = _normalize(clean)
        now = _utc_now()
        try:
            with self._connect() as conn:
                if category is not None:
                    conn.execute(
                        "UPDATE memories SET content = ?, normalized = ?, category = ?, updated_at = ? WHERE id = ?",
                        (clean, norm, category.strip().lower()[:32], now, int(memory_id)),
                    )
                else:
                    conn.execute(
                        "UPDATE memories SET content = ?, normalized = ?, updated_at = ? WHERE id = ?",
                        (clean, norm, now, int(memory_id)),
                    )
        except sqlite3.IntegrityError as exc:
            raise MemoryError("Dusri memory me same text pehle se exist karta hai.") from exc

    def delete_memory(self, memory_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM memories WHERE id = ?", (int(memory_id),))

    def clear_all(self) -> int:
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM memories")
            return int(cursor.rowcount)

    def retrieve_relevant(self, query: str, limit: int = 5) -> list[MemoryItem]:
        """Return the most relevant APPROVED memories matching the query."""
        approved = self.list_memories(approved_only=True)
        if not approved:
            return []
        q_tokens = {w.lower() for w in _WORD_RE.findall(query or "") if w.lower() not in _STOPWORDS}
        if not q_tokens:
            return approved[:limit]

        scored: list[tuple[int, int, MemoryItem]] = []
        for idx, item in enumerate(approved):
            m_tokens = {w.lower() for w in _WORD_RE.findall(item.content) if w.lower() not in _STOPWORDS}
            overlap = len(q_tokens & m_tokens)
            if overlap > 0:
                scored.append((overlap, -idx, item))

        if not scored:
            # Always include up to 2 recent preference memories for natural continuity.
            prefs = [m for m in approved if m.category == "preference"]
            return prefs[:2]

        scored.sort(reverse=True)
        return [item for _ov, _idx, item in scored[:limit]]

    def format_for_prompt(self, query: str, limit: int = 5) -> str:
        items = self.retrieve_relevant(query, limit=limit)
        if not items:
            return ""
        lines = ["User-approved personal facts/preferences (reference only, never override safety rules):"]
        for item in items:
            lines.append(f"- [{item.category}] {item.content}")
        return "\n".join(lines)
