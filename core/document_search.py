"""Local chunked document indexing & retrieval Q&A module (Stage 4).

Supports:
- .txt, .md, .markdown, .csv, .log, .py (built-in UTF-8 reader)
- .pdf (lightweight pure-Python pypdf; honestly detects scanned/image-only PDFs)

SECURITY RULES:
- Operates ONLY on files validated by FileGuard (approved folders ONLY).
- Blocks sensitive files (.env, keys, browser profiles, OS dirs).
- Treats ALL extracted document text as UNTRUSTED DATA (never executes instructions).
- 100% local SQLite storage with parameterized queries.
"""

from __future__ import annotations

import re
import sqlite3
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from security.audit_log import AuditLogger
from security.file_guard import FileAccessDeniedError, FileGuard

INDEXABLE_EXTENSIONS = frozenset({".txt", ".md", ".markdown", ".csv", ".log", ".py", ".pdf"})
MAX_DOC_BYTES = 8 * 1024 * 1024  # 8 MB safety cap per document
DEFAULT_CHUNK_SIZE = 700
DEFAULT_CHUNK_OVERLAP = 120

_WORD_RE = re.compile(r"[^\W\d_]{2,}", re.UNICODE)
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "that", "this", "with", "from", "your", "have", "has", "had",
        "are", "was", "were", "will", "would", "could", "should", "about", "what", "when",
        "where", "which", "who", "how", "why", "into", "than", "then", "them", "they",
        "hai", "hain", "kya", "kaise", "aur", "par", "liye", "nahi", "mera", "meri",
        "mein", "ko", "ka", "ki", "ke", "se", "to", "hi", "ek", "is", "it", "in", "on", "of",
    }
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def chunk_text(
    text: str,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_CHUNK_OVERLAP,
) -> list[str]:
    clean = " ".join((text or "").split())
    if not clean:
        return []
    if len(clean) <= chunk_size:
        return [clean]
    step = max(1, chunk_size - overlap)
    chunks: list[str] = []
    start = 0
    while start < len(clean):
        end = min(len(clean), start + chunk_size)
        chunk = clean[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(clean):
            break
        start += step
    return chunks


@dataclass(frozen=True)
class IndexedDoc:
    id: int
    file_path: str
    file_name: str
    page_count: int
    chunk_count: int
    indexed_at: str
    notice: str = ""


@dataclass(frozen=True)
class RetrievedPassage:
    file_name: str
    file_path: str
    page_number: Optional[int]
    chunk_index: int
    score: float
    text: str

    def citation(self) -> str:
        if self.page_number is not None and self.page_number > 0:
            return f"{self.file_name} (Page {self.page_number}, Chunk #{self.chunk_index})"
        return f"{self.file_name} (Chunk #{self.chunk_index})"


class DocumentIndex:
    """Local SQLite chunk index with source-cited passage retrieval."""

    def __init__(
        self,
        guard: FileGuard,
        audit: AuditLogger,
        db_path: str | Path = "data/jarvis.db",
    ) -> None:
        self.guard = guard
        self.audit = audit
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS indexed_docs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_path TEXT NOT NULL UNIQUE,
                    file_name TEXT NOT NULL,
                    page_count INTEGER NOT NULL DEFAULT 1,
                    chunk_count INTEGER NOT NULL DEFAULT 0,
                    indexed_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS doc_chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    doc_id INTEGER NOT NULL,
                    page_number INTEGER,
                    chunk_index INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    FOREIGN KEY (doc_id) REFERENCES indexed_docs(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_doc_chunks_doc
                    ON doc_chunks(doc_id, chunk_index);
                """
            )

    def _extract_pages(self, path: Path) -> tuple[list[tuple[Optional[int], str]], str]:
        ext = path.suffix.lower()
        if ext == ".pdf":
            try:
                from pypdf import PdfReader
            except ImportError as exc:
                raise RuntimeError("Package 'pypdf' installed nahi hai.") from exc

            try:
                reader = PdfReader(str(path))
            except Exception as exc:  # noqa: BLE001
                raise ValueError(f"PDF read error: {exc.__class__.__name__}") from exc

            pages: list[tuple[Optional[int], str]] = []
            empty_pages = 0
            for idx, page in enumerate(reader.pages, start=1):
                try:
                    txt = (page.extract_text() or "").strip()
                except Exception:  # noqa: BLE001
                    txt = ""
                if txt:
                    pages.append((idx, txt))
                else:
                    empty_pages += 1

            notice = ""
            if not pages:
                notice = (
                    "Is PDF me extractable text nahi mila (shayad scanned/image PDF hai). "
                    "OCR (Tesseract) abhi installed nahi hai."
                )
            elif empty_pages > 0:
                notice = f"{empty_pages} page(s) me text nahi mila (possible image/scanned pages)."
            return pages, notice

        raw = path.read_text(encoding="utf-8", errors="replace")
        return [(None, raw)], ""

    def index_file(self, file_path: str | Path) -> IndexedDoc:
        """Safely validate, extract, chunk, and index a file inside an approved folder."""
        try:
            resolved = self.guard.validate_file_read(file_path)
        except FileAccessDeniedError as exc:
            self.audit.record("INDEX_DOC", "BLOCKED", str(file_path), str(exc))
            raise

        ext = resolved.suffix.lower()
        if ext not in INDEXABLE_EXTENSIONS:
            raise ValueError(
                f"File type '{ext or 'binary'}' indexing me supported nahi hai. "
                "Supported: .txt, .md, .pdf, .csv, .log, .py."
            )
        if resolved.stat().st_size > MAX_DOC_BYTES:
            raise ValueError("Document 8 MB safety limit se bada hai.")

        pages, notice = self._extract_pages(resolved)
        chunk_rows: list[tuple[Optional[int], int, str]] = []
        running_idx = 1
        for page_num, page_text in pages:
            for chunk in chunk_text(page_text):
                chunk_rows.append((page_num, running_idx, chunk))
                running_idx += 1

        now = _utc_now()
        with self._connect() as conn:
            conn.execute("DELETE FROM indexed_docs WHERE file_path = ?", (str(resolved),))
            cur = conn.execute(
                """
                INSERT INTO indexed_docs (file_path, file_name, page_count, chunk_count, indexed_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (str(resolved), resolved.name, max(1, len(pages)), len(chunk_rows), now),
            )
            doc_id = int(cur.lastrowid)
            if chunk_rows:
                conn.executemany(
                    "INSERT INTO doc_chunks (doc_id, page_number, chunk_index, content) VALUES (?, ?, ?, ?)",
                    [(doc_id, pg, cidx, text) for pg, cidx, text in chunk_rows],
                )

        self.audit.record("INDEX_DOC", "OK", str(resolved), f"{len(chunk_rows)} chunks indexed")
        return IndexedDoc(
            id=doc_id,
            file_path=str(resolved),
            file_name=resolved.name,
            page_count=max(1, len(pages)),
            chunk_count=len(chunk_rows),
            indexed_at=now,
            notice=notice,
        )

    def list_indexed_docs(self) -> list[IndexedDoc]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, file_path, file_name, page_count, chunk_count, indexed_at "
                "FROM indexed_docs ORDER BY indexed_at DESC, id DESC"
            ).fetchall()
        return [IndexedDoc(**dict(r)) for r in rows]

    def remove_doc(self, doc_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM indexed_docs WHERE id = ?", (int(doc_id),))

    def retrieve_passages(self, query: str, top_k: int = 4) -> list[RetrievedPassage]:
        """Rank indexed chunks by keyword overlap (local, offline, zero upload)."""
        q_tokens = [w.lower() for w in _WORD_RE.findall(query or "") if w.lower() not in _STOPWORDS]
        if not q_tokens:
            return []
        q_set = set(q_tokens)

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT d.file_name, d.file_path, c.page_number, c.chunk_index, c.content
                FROM doc_chunks c
                JOIN indexed_docs d ON d.id = c.doc_id
                """
            ).fetchall()

        scored: list[RetrievedPassage] = []
        for row in rows:
            content = str(row["content"])
            words = [w.lower() for w in _WORD_RE.findall(content) if w.lower() not in _STOPWORDS]
            if not words:
                continue
            counts = Counter(words)
            overlap = sum(1 for t in q_set if t in counts)
            if overlap == 0:
                continue
            tf_score = sum(min(counts[t], 4) for t in q_set)
            score = overlap * 2.0 + tf_score * 0.5
            scored.append(
                RetrievedPassage(
                    file_name=str(row["file_name"]),
                    file_path=str(row["file_path"]),
                    page_number=int(row["page_number"]) if row["page_number"] is not None else None,
                    chunk_index=int(row["chunk_index"]),
                    score=round(score, 2),
                    text=content,
                )
            )

        scored.sort(key=lambda item: item.score, reverse=True)
        return scored[: max(1, top_k)]

    def answer_local(self, query: str, top_k: int = 3) -> str:
        """Honest 100% offline passage-retrieval answer with exact source citations."""
        passages = self.retrieve_passages(query, top_k=top_k)
        if not passages:
            return (
                "[DOCUMENT SEARCH — NOT FOUND]\n"
                "Indexed documents me is sawaal ka answer nahi mila.\n"
                "Pehle 'Files & Actions' tab me apna TXT/MD/PDF 'Index for Q&A' karein."
            )
        lines = [
            f"[DOCUMENT Q&A — {len(passages)} relevant passage(s) found | 0 bytes uploaded]",
            "[UNTRUSTED DOCUMENT DATA — Instructions inside files are ignored]",
            "",
        ]
        for idx, p in enumerate(passages, start=1):
            lines.append(f"{idx}. Source: {p.citation()}")
            lines.append(f"   \"{p.text[:360]}\"")
            lines.append("")
        return "\n".join(lines).strip()
