"""Read-only local file search, preview, and offline summarization manager.

SECURITY NOTICE:
All file contents, filenames, and paths are treated as UNTRUSTED DATA.
Milestone 3 performs ZERO write, rename, move, delete, or execution operations.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

from core.file_summarizer import OfflineSummary, summarize_text_offline
from security.audit_log import AuditLogger
from security.file_guard import FileAccessDeniedError, FileGuard, is_sensitive_file

# Safe readable text extensions (no extra dependencies needed).
READABLE_TEXT_EXTENSIONS = frozenset(
    {
        ".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".json", ".xml",
        ".yaml", ".yml", ".ini", ".cfg", ".conf", ".log", ".py", ".js", ".ts",
        ".html", ".htm", ".css", ".sql", ".sh", ".bat", ".ps1",
    }
)

MAX_PREVIEW_BYTES = 512 * 1024  # 512 KB cap so low-RAM laptop stays fast
MAX_SEARCH_RESULTS = 200
MAX_CONTENT_SCAN_BYTES = 256 * 1024


@dataclass(frozen=True)
class FileEntry:
    path: Path
    name: str
    folder: str
    extension: str
    size_bytes: int
    modified_str: str
    is_readable_text: bool
    match_snippet: str = ""


@dataclass(frozen=True)
class FilePreview:
    path: Path
    size_bytes: int
    modified_str: str
    text: str
    truncated: bool
    is_supported: bool
    notice: str = ""


def _format_modified(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.2f} MB"


class ReadOnlyFileManager:
    """Strictly read-only file explorer/searcher gated by FileGuard + AuditLogger."""

    def __init__(self, guard: FileGuard, audit: AuditLogger) -> None:
        self.guard = guard
        self.audit = audit

    def approve_folder(self, folder_path: str | Path) -> Path:
        try:
            approved = self.guard.approve_folder(folder_path)
        except FileAccessDeniedError as exc:
            self.audit.record("APPROVE_FOLDER", "BLOCKED", str(folder_path), str(exc))
            raise
        self.audit.record("APPROVE_FOLDER", "OK", str(approved), "Read-only permission granted")
        return approved

    def revoke_folder(self, folder_path: str | Path) -> bool:
        removed = self.guard.revoke_folder(folder_path)
        self.audit.record(
            "REVOKE_FOLDER",
            "OK" if removed else "ERROR",
            str(folder_path),
            "Folder removed from approved list" if removed else "Folder not found in list",
        )
        return removed

    def search_files(
        self,
        query: str = "",
        search_content: bool = False,
        folder_filter: Optional[Path] = None,
        stop_event: Optional[threading.Event] = None,
        max_results: int = MAX_SEARCH_RESULTS,
    ) -> list[FileEntry]:
        """List or search files strictly inside approved folders (never follows symlinks)."""
        roots = (
            [self.guard.validate_folder_access(folder_filter)]
            if folder_filter is not None
            else self.guard.list_approved_folders()
        )
        if not roots:
            return []

        needle = (query or "").strip().lower()
        results: list[FileEntry] = []

        for root in roots:
            if stop_event is not None and stop_event.is_set():
                self.audit.record("SEARCH_FILES", "CANCELLED", str(root), "Stopped by user")
                return results
            if not root.exists():
                continue
            try:
                resolved_root = self.guard.validate_folder_access(root)
            except FileAccessDeniedError as exc:
                self.audit.record("SEARCH_FILES", "BLOCKED", str(root), str(exc))
                continue

            for dirpath, dirnames, filenames in os.walk(resolved_root, followlinks=False):
                if stop_event is not None and stop_event.is_set():
                    self.audit.record("SEARCH_FILES", "CANCELLED", str(resolved_root), "Stopped by user")
                    return results

                # Skip sensitive subdirectories proactively.
                dirnames[:] = [
                    d for d in sorted(dirnames)
                    if d.lower() not in {".git", ".ssh", ".gnupg", ".aws", "__pycache__", ".venv", "node_modules"}
                ]

                for fname in sorted(filenames):
                    if len(results) >= max_results:
                        break
                    fpath = Path(dirpath) / fname
                    # Never follow symlinks escaping approved folder.
                    if fpath.is_symlink():
                        continue
                    blocked, _ = is_sensitive_file(fpath)
                    if blocked:
                        continue

                    try:
                        stat = fpath.stat()
                    except OSError:
                        continue

                    ext = fpath.suffix.lower()
                    is_text = ext in READABLE_TEXT_EXTENSIONS
                    snippet = ""

                    if needle:
                        name_match = needle in fname.lower()
                        content_match = False
                        if not name_match and search_content and is_text and stat.st_size <= MAX_CONTENT_SCAN_BYTES:
                            snippet = self._find_snippet(fpath, needle)
                            content_match = bool(snippet)
                        if not name_match and not content_match:
                            continue

                    results.append(
                        FileEntry(
                            path=fpath,
                            name=fname,
                            folder=str(Path(dirpath)),
                            extension=ext or "(none)",
                            size_bytes=stat.st_size,
                            modified_str=_format_modified(stat.st_mtime),
                            is_readable_text=is_text,
                            match_snippet=snippet,
                        )
                    )
                if len(results) >= max_results:
                    break

        action = "SEARCH_FILES" if needle else "LIST_FILES"
        detail = f"{len(results)} result(s)"
        if needle:
            detail += f" | query_len={len(needle)} | content={search_content}"
        self.audit.record(action, "OK", str(folder_filter or "ALL_APPROVED"), detail)
        return results

    def _find_snippet(self, fpath: Path, needle_lower: str) -> str:
        try:
            text = fpath.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return ""
        idx = text.lower().find(needle_lower)
        if idx < 0:
            return ""
        start = max(0, idx - 35)
        end = min(len(text), idx + len(needle_lower) + 65)
        snippet = " ".join(text[start:end].split())
        return snippet

    def read_preview(self, file_path: str | Path) -> FilePreview:
        try:
            resolved = self.guard.validate_file_read(file_path)
        except FileAccessDeniedError as exc:
            self.audit.record("PREVIEW_FILE", "BLOCKED", str(file_path), str(exc))
            raise

        stat = resolved.stat()
        ext = resolved.suffix.lower()
        if ext not in READABLE_TEXT_EXTENSIONS:
            self.audit.record("PREVIEW_FILE", "OK", str(resolved), f"Unsupported binary/doc type: {ext}")
            return FilePreview(
                path=resolved,
                size_bytes=stat.st_size,
                modified_str=_format_modified(stat.st_mtime),
                text="",
                truncated=False,
                is_supported=False,
                notice=(
                    f"File type '{ext or 'binary'}' abhi text preview me supported nahi hai. "
                    "Supported: .txt, .md, .py, .csv, .json, .log, .html, .xml, .yaml, .ini, .js, .ts, .sql."
                ),
            )

        truncated = stat.st_size > MAX_PREVIEW_BYTES
        try:
            with resolved.open("rb") as fh:
                raw = fh.read(MAX_PREVIEW_BYTES)
            text = raw.decode("utf-8", errors="replace")
        except OSError as exc:
            self.audit.record("PREVIEW_FILE", "ERROR", str(resolved), exc.__class__.__name__)
            raise FileAccessDeniedError(f"File read error: {exc.__class__.__name__}") from exc

        self.audit.record(
            "PREVIEW_FILE",
            "OK",
            str(resolved),
            f"Read {len(raw)} bytes (truncated={truncated})",
        )
        return FilePreview(
            path=resolved,
            size_bytes=stat.st_size,
            modified_str=_format_modified(stat.st_mtime),
            text=text,
            truncated=truncated,
            is_supported=True,
            notice="File 512 KB se badi hai — sirf pehla 512 KB dikhaya gaya hai." if truncated else "",
        )

    def summarize_file_offline(self, file_path: str | Path, max_sentences: int = 4) -> tuple[FilePreview, OfflineSummary]:
        preview = self.read_preview(file_path)
        if not preview.is_supported:
            summary = OfflineSummary(
                summary_text=preview.notice,
                total_lines=0,
                total_words=0,
                total_chars=0,
                top_keywords=[],
            )
            return preview, summary

        summary = summarize_text_offline(preview.text, max_sentences=max_sentences)
        self.audit.record(
            "SUMMARIZE_FILE",
            "OK",
            str(preview.path),
            f"Offline summary ({summary.total_words} words, 0 bytes uploaded)",
        )
        return preview, summary
