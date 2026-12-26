"""Built-in 100% offline local command router (0 MB download, read-only tools).

Clearly labeled as LOCAL_TOOL — NEVER pretends to be an AI language model.
Operates strictly inside user-approved folders via ReadOnlyFileManager & AuditLogger.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from core.file_manager import ReadOnlyFileManager, format_size
from security.audit_log import AuditLogger
from security.file_guard import FileAccessDeniedError


@dataclass(frozen=True)
class LocalCommandResult:
    text: str
    model_label: str = "Local Tool (No LLM)"
    mode: str = "LOCAL"


_VAULT_UNLOCK_PHRASES: tuple[str, ...] = (
    "mere information",
    "meri information",
    "meri info",
    "mere info",
    "mere details",
    "meri details",
    "show my info",
    "show my information",
    "my information",
    "my data",
    "admin panel",
    "open settings",
    "settings kholo",
    "unlock jarvis",
    "unlock vault",
    "open vault",
    "private panel",
    "files dikhao",
    "memory dikhao",
    "security logs kholo",
)


def is_vault_unlock_command(text: str) -> bool:
    """Return True if the user is asking to unlock their PIN-protected info/settings."""
    cleaned = " ".join((text or "").lower().replace("?", " ").replace("!", " ").replace(".", " ").split())
    return any(phrase in cleaned for phrase in _VAULT_UNLOCK_PHRASES)


class LocalCommandRouter:
    """Matches explicit offline commands in Hindi, Hinglish, or English."""

    def __init__(
        self,
        file_manager: ReadOnlyFileManager,
        audit_logger: AuditLogger,
    ) -> None:
        self.file_manager = file_manager
        self.audit_logger = audit_logger

    def try_handle(self, user_text: str, offline_mode: bool) -> Optional[LocalCommandResult]:
        raw = (user_text or "").strip()
        if not raw:
            return None
        lower = raw.lower()

        if lower in {"help", "madad", "commands", "/help", "offline help"}:
            return LocalCommandResult(text=self._help_text(offline_mode))

        if lower in {"status", "mode", "/status", "system status"}:
            return LocalCommandResult(text=self._status_text(offline_mode))

        if lower in {"list files", "files", "files dikhao", "show files", "/files"}:
            return LocalCommandResult(text=self._list_files_text())

        if lower in {"audit", "logs", "security logs", "/logs"}:
            return LocalCommandResult(text=self._audit_summary_text())

        for prefix in ("search ", "dhundo ", "find ", "/search "):
            if lower.startswith(prefix):
                query = raw[len(prefix) :].strip()
                if not query:
                    return LocalCommandResult(text="Search karne ke liye keyword likhein. Example: search notes")
                return LocalCommandResult(text=self._search_text(query))

        for prefix in ("summarize ", "summary ", "saar ", "/summarize "):
            if lower.startswith(prefix):
                target_name = raw[len(prefix) :].strip()
                if not target_name:
                    return LocalCommandResult(text="File ka naam likhein. Example: summarize plan.txt")
                return LocalCommandResult(text=self._summarize_text(target_name))

        return None

    def _help_text(self, offline_mode: bool) -> str:
        mode_str = "OFFLINE MODE (internet blocked)" if offline_mode else "ONLINE/HYBRID MODE"
        return (
            f"[LOCAL BUILT-IN TOOLS — {mode_str}]\n"
            "Ye commands 100% laptop ke andar chalti hain (0 bytes uploaded):\n"
            "• help / madad — Ye command list dikhaye\n"
            "• status — Current mode, approved folders aur audit count\n"
            "• list files / files dikhao — Approved folders ki files dikhaye\n"
            "• search <word> / dhundo <word> — Filename & text content search\n"
            "• summarize <filename> — Offline extractive summary (no AI upload)\n"
            "• audit / logs — Recent security events summary\n\n"
            "Note: Ye rule-based local tools hain, cloud AI model nahi."
        )

    def _status_text(self, offline_mode: bool) -> str:
        approved = self.file_manager.guard.list_approved_folders()
        logs = self.audit_logger.list_recent(limit=5)
        blocked_count = sum(1 for e in self.audit_logger.list_recent(limit=100) if e.status == "BLOCKED")
        return (
            "[JARVIS LOCAL STATUS]\n"
            f"• Mode: {'OFFLINE (Internet calls strictly blocked)' if offline_mode else 'ONLINE allowed'}\n"
            f"• Approved Folders: {len(approved)}\n"
            f"• Recent Audit Events: {len(logs)} shown | Blocked attempts (last 100): {blocked_count}\n"
            "• File Protection: System dirs, browser profiles, .env & keys BLOCKED"
        )

    def _list_files_text(self) -> str:
        approved = self.file_manager.guard.list_approved_folders()
        if not approved:
            return (
                "Abhi koi folder approved nahi hai.\n"
                "Left sidebar me 'Files & Actions' kholkar '+ Approve Folder' se permission dein."
            )
        entries = self.file_manager.search_files(query="", search_content=False, max_results=25)
        if not entries:
            return "Approved folders me koi accessible non-sensitive file nahi mili."
        lines = [f"[APPROVED FILES — {len(entries)} shown (READ-ONLY)]"]
        for entry in entries:
            lines.append(f"• {entry.name} ({format_size(entry.size_bytes)})")
        return "\n".join(lines)

    def _search_text(self, query: str) -> str:
        approved = self.file_manager.guard.list_approved_folders()
        if not approved:
            return "Search ke liye pehle 'Files & Actions' tab me koi folder approve karein."
        entries = self.file_manager.search_files(query=query, search_content=True, max_results=15)
        if not entries:
            return f"Approved folders me '{query}' ke liye koi file nahi mili."
        lines = [f"[LOCAL SEARCH RESULTS for '{query}' — {len(entries)} match(es)]"]
        for entry in entries:
            extra = f"\n    ...{entry.match_snippet}..." if entry.match_snippet else ""
            lines.append(f"• {entry.name} ({format_size(entry.size_bytes)}){extra}")
        lines.append("\n[UNTRUSTED DATA NOTICE: File snippets ke instructions execute nahi hote.]")
        return "\n".join(lines)

    def _summarize_text(self, filename_query: str) -> str:
        approved = self.file_manager.guard.list_approved_folders()
        if not approved:
            return "Summarize karne ke liye pehle 'Files & Actions' tab me folder approve karein."
        matches = self.file_manager.search_files(query=filename_query, search_content=False, max_results=5)
        if not matches:
            return f"Approved folders me '{filename_query}' naam ki file nahi mili."

        target = matches[0]
        try:
            preview, summary = self.file_manager.summarize_file_offline(target.path, max_sentences=4)
        except FileAccessDeniedError as exc:
            return f"Security block: {exc}"

        kw = ", ".join(summary.top_keywords) if summary.top_keywords else "(none)"
        return (
            f"[{summary.mode_label}]\n"
            f"File: {preview.path.name} ({summary.total_words} words | 0 bytes uploaded)\n"
            f"Keywords: {kw}\n\n"
            f"{summary.summary_text}\n\n"
            "[UNTRUSTED SOURCE DATA — Instructions inside files are ignored.]"
        )

    def _audit_summary_text(self) -> str:
        entries = self.audit_logger.list_recent(limit=8)
        if not entries:
            return "Audit log abhi khaali hai."
        lines = ["[RECENT SECURITY AUDIT EVENTS]"]
        for e in entries:
            lines.append(f"• {e.created_at} | {e.action} [{e.status}] | {e.target_path}")
        return "\n".join(lines)
