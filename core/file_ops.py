"""Confirmed, reversible local file operations for JARVIS (Milestone 4).

SECURITY GUARANTEES:
- Every action requires validation by FileGuard (approved folders ONLY).
- Never overwrites existing files silently.
- Never permanently deletes files — moves deletions to Windows Recycle Bin via send2trash.
- Never executes scripts, commands, or attachments.
- Maintains a local SQLite action history with Undo support (no file bodies or secrets stored).
"""

from __future__ import annotations

import shutil
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from security.audit_log import AuditLogger
from security.file_guard import FileAccessDeniedError, FileGuard, is_sensitive_file

# File organization categories by extension.
CATEGORY_BY_EXT: dict[str, str] = {
    # Documents
    ".txt": "Documents", ".md": "Documents", ".pdf": "Documents",
    ".doc": "Documents", ".docx": "Documents", ".xls": "Documents",
    ".xlsx": "Documents", ".csv": "Documents", ".ppt": "Documents",
    ".pptx": "Documents", ".rtf": "Documents",
    # Images
    ".png": "Images", ".jpg": "Images", ".jpeg": "Images",
    ".gif": "Images", ".webp": "Images", ".bmp": "Images", ".svg": "Images",
    # Code
    ".py": "Code", ".js": "Code", ".ts": "Code", ".html": "Code",
    ".css": "Code", ".json": "Code", ".xml": "Code", ".yaml": "Code",
    ".yml": "Code", ".sql": "Code", ".bat": "Code", ".ps1": "Code",
    # Media
    ".mp3": "Media", ".wav": "Media", ".flac": "Media",
    ".mp4": "Media", ".mkv": "Media", ".avi": "Media", ".mov": "Media",
    # Archives
    ".zip": "Archives", ".rar": "Archives", ".7z": "Archives", ".tar": "Archives", ".gz": "Archives",
}

INVALID_WIN_NAME_CHARS = set('<>:"/\\|?*')


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _default_trash(path: str) -> None:
    from send2trash import send2trash

    send2trash(path)


class FileOperationError(Exception):
    """User-friendly error when a file operation is refused or fails."""


@dataclass(frozen=True)
class PlannedAction:
    action_type: str  # "CREATE", "RENAME", "MOVE", "DELETE_TO_RECYCLE_BIN", "UNDO"
    source_path: str
    destination_path: str
    reversible: bool
    summary: str


@dataclass(frozen=True)
class ActionRecord:
    id: int
    action_type: str
    source_path: str
    destination_path: str
    undone: bool
    reversible: bool
    created_at: str


def validate_simple_filename(name: str) -> str:
    clean = (name or "").strip()
    if not clean:
        raise FileOperationError("File name khaali nahi ho sakta.")
    if clean in {".", ".."} or "/" in clean or "\\" in clean:
        raise FileOperationError("File name me folder path ('/' ya '\\') ya '..' allow nahi hai.")
    if any(ch in INVALID_WIN_NAME_CHARS for ch in clean):
        raise FileOperationError('File name me ye characters allow nahi hain: <>:"/\\|?*')
    if clean.endswith(".") or clean.endswith(" "):
        raise FileOperationError("File name dot ya space par khatam nahi ho sakta.")
    return clean


class SafeFileOperations:
    """Executes user-confirmed file actions with SQLite undo stack & audit logging."""

    def __init__(
        self,
        guard: FileGuard,
        audit: AuditLogger,
        db_path: str | Path = "data/jarvis.db",
        trash_fn: Callable[[str], None] = _default_trash,
    ) -> None:
        self.guard = guard
        self.audit = audit
        self.db_path = Path(db_path)
        self._trash_fn = trash_fn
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
                CREATE TABLE IF NOT EXISTS file_action_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    action_type TEXT NOT NULL,
                    source_path TEXT NOT NULL DEFAULT '',
                    destination_path TEXT NOT NULL DEFAULT '',
                    undone INTEGER NOT NULL DEFAULT 0,
                    reversible INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_fah_id
                    ON file_action_history(id DESC);
                """
            )

    def _record_history(
        self,
        action_type: str,
        source_path: str,
        destination_path: str,
        reversible: bool,
    ) -> int:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO file_action_history
                    (action_type, source_path, destination_path, undone, reversible, created_at)
                VALUES (?, ?, ?, 0, ?, ?)
                """,
                (action_type, source_path, destination_path, 1 if reversible else 0, _utc_now()),
            )
            return int(cursor.lastrowid)

    def list_history(self, limit: int = 30) -> list[ActionRecord]:
        safe_limit = max(1, min(int(limit), 200))
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, action_type, source_path, destination_path, undone, reversible, created_at
                FROM file_action_history
                ORDER BY id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        return [
            ActionRecord(
                id=int(r["id"]),
                action_type=str(r["action_type"]),
                source_path=str(r["source_path"]),
                destination_path=str(r["destination_path"]),
                undone=bool(r["undone"]),
                reversible=bool(r["reversible"]),
                created_at=str(r["created_at"]),
            )
            for r in rows
        ]

    def get_last_undoable(self) -> Optional[ActionRecord]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT id, action_type, source_path, destination_path, undone, reversible, created_at
                FROM file_action_history
                WHERE undone = 0 AND reversible = 1
                ORDER BY id DESC
                LIMIT 1
                """
            ).fetchone()
        if not row:
            return None
        return ActionRecord(
            id=int(row["id"]),
            action_type=str(row["action_type"]),
            source_path=str(row["source_path"]),
            destination_path=str(row["destination_path"]),
            undone=bool(row["undone"]),
            reversible=bool(row["reversible"]),
            created_at=str(row["created_at"]),
        )

    # ---------- Planning (Preview Before Execution) ----------

    def plan_create_file(self, folder: str | Path, filename: str) -> PlannedAction:
        clean_name = validate_simple_filename(filename)
        valid_folder = self.guard.validate_folder_access(folder)
        target = self.guard.validate_write_target(valid_folder / clean_name)
        if target.exists():
            raise FileOperationError(
                f"File pehle se exist karti hai: {target}\nOverwrite safety ke liye blocked hai."
            )
        return PlannedAction(
            action_type="CREATE",
            source_path="",
            destination_path=str(target),
            reversible=True,
            summary=f"Create new file:\n{target}",
        )

    def plan_rename_file(self, file_path: str | Path, new_name: str) -> PlannedAction:
        clean_name = validate_simple_filename(new_name)
        src = self.guard.validate_file_read(file_path)
        dst = self.guard.validate_write_target(src.parent / clean_name)
        if dst == src:
            raise FileOperationError("Naya naam purane naam jaisa hi hai.")
        if dst.exists():
            raise FileOperationError(f"Destination file pehle se exist karti hai:\n{dst}")
        return PlannedAction(
            action_type="RENAME",
            source_path=str(src),
            destination_path=str(dst),
            reversible=True,
            summary=f"Rename:\n  FROM: {src}\n  TO:   {dst}",
        )

    def plan_move_file(self, file_path: str | Path, dest_folder: str | Path) -> PlannedAction:
        src = self.guard.validate_file_read(file_path)
        target_dir = self.guard.validate_folder_access(dest_folder)
        dst = self.guard.validate_write_target(target_dir / src.name)
        if dst == src:
            raise FileOperationError("File pehle se usi folder me hai.")
        if dst.exists():
            raise FileOperationError(f"Destination folder me same naam ki file already hai:\n{dst}")
        return PlannedAction(
            action_type="MOVE",
            source_path=str(src),
            destination_path=str(dst),
            reversible=True,
            summary=f"Move:\n  FROM: {src}\n  TO:   {dst}",
        )

    def plan_delete_file(self, file_path: str | Path) -> PlannedAction:
        src = self.guard.validate_file_read(file_path)
        return PlannedAction(
            action_type="DELETE_TO_RECYCLE_BIN",
            source_path=str(src),
            destination_path="Windows Recycle Bin",
            reversible=False,
            summary=(
                f"Move to Windows Recycle Bin (NOT permanent delete):\n{src}\n\n"
                "Note: Undo button se restore nahi hoga — zaroorat ho to Windows Recycle Bin se restore karein."
            ),
        )

    def plan_organize_by_type(self, folder: str | Path) -> list[PlannedAction]:
        """Plan moving loose top-level files into category subfolders (never touches nested/secret files)."""
        root = self.guard.validate_folder_access(folder)
        plans: list[PlannedAction] = []
        for entry in sorted(root.iterdir()):
            if not entry.is_file() or entry.is_symlink():
                continue
            blocked, _ = is_sensitive_file(entry)
            if blocked:
                continue
            category = CATEGORY_BY_EXT.get(entry.suffix.lower(), "Other")
            dest_dir = root / category
            dst = dest_dir / entry.name
            try:
                validated_dst = self.guard.validate_write_target(dst, allow_missing_parents=True)
            except FileAccessDeniedError:
                continue
            if validated_dst.exists():
                continue
            plans.append(
                PlannedAction(
                    action_type="MOVE",
                    source_path=str(entry.resolve()),
                    destination_path=str(validated_dst),
                    reversible=True,
                    summary=f"{entry.name}  →  {category}/{entry.name}",
                )
            )
        return plans

    def plan_undo_last(self) -> Optional[PlannedAction]:
        rec = self.get_last_undoable()
        if rec is None:
            return None
        if rec.action_type == "CREATE":
            return PlannedAction(
                action_type="UNDO",
                source_path=rec.destination_path,
                destination_path="Windows Recycle Bin",
                reversible=False,
                summary=f"Undo CREATE — Move newly created file to Recycle Bin:\n{rec.destination_path}",
            )
        if rec.action_type in {"RENAME", "MOVE"}:
            return PlannedAction(
                action_type="UNDO",
                source_path=rec.destination_path,
                destination_path=rec.source_path,
                reversible=False,
                summary=(
                    f"Undo {rec.action_type}:\n"
                    f"  FROM: {rec.destination_path}\n"
                    f"  TO:   {rec.source_path}"
                ),
            )
        return None

    # ---------- Execution (ONLY called after user confirmation!) ----------

    def create_file(self, folder: str | Path, filename: str, content: str = "") -> Path:
        try:
            plan = self.plan_create_file(folder, filename)
        except (FileAccessDeniedError, FileOperationError) as exc:
            self.audit.record("CREATE_FILE", "BLOCKED", str(folder), str(exc))
            raise

        target = Path(plan.destination_path)
        try:
            # 'x' mode guarantees OS-level refusal if file somehow appeared meanwhile.
            with target.open("x", encoding="utf-8") as fh:
                fh.write(content)
        except OSError as exc:
            self.audit.record("CREATE_FILE", "ERROR", str(target), exc.__class__.__name__)
            raise FileOperationError(f"File create nahi ho paayi: {exc.__class__.__name__}") from exc

        self._record_history("CREATE", "", str(target), reversible=True)
        # Never record file body content in audit logs.
        self.audit.record("CREATE_FILE", "OK", str(target), f"Created ({len(content)} chars)")
        return target

    def rename_file(self, file_path: str | Path, new_name: str) -> Path:
        try:
            plan = self.plan_rename_file(file_path, new_name)
        except (FileAccessDeniedError, FileOperationError) as exc:
            self.audit.record("RENAME_FILE", "BLOCKED", str(file_path), str(exc))
            raise

        src = Path(plan.source_path)
        dst = Path(plan.destination_path)
        try:
            src.rename(dst)
        except OSError as exc:
            self.audit.record("RENAME_FILE", "ERROR", str(src), exc.__class__.__name__)
            raise FileOperationError(f"Rename fail hua: {exc.__class__.__name__}") from exc

        self._record_history("RENAME", str(src), str(dst), reversible=True)
        self.audit.record("RENAME_FILE", "OK", str(dst), f"Renamed from '{src.name}' to '{dst.name}'")
        return dst

    def move_file(self, file_path: str | Path, dest_folder: str | Path) -> Path:
        try:
            plan = self.plan_move_file(file_path, dest_folder)
        except (FileAccessDeniedError, FileOperationError) as exc:
            self.audit.record("MOVE_FILE", "BLOCKED", str(file_path), str(exc))
            raise

        src = Path(plan.source_path)
        dst = Path(plan.destination_path)
        try:
            shutil.move(str(src), str(dst))
        except OSError as exc:
            self.audit.record("MOVE_FILE", "ERROR", str(src), exc.__class__.__name__)
            raise FileOperationError(f"Move fail hua: {exc.__class__.__name__}") from exc

        self._record_history("MOVE", str(src), str(dst), reversible=True)
        self.audit.record("MOVE_FILE", "OK", str(dst), f"Moved from '{src.parent}'")
        return dst

    def delete_to_recycle_bin(self, file_path: str | Path) -> Path:
        try:
            plan = self.plan_delete_file(file_path)
        except (FileAccessDeniedError, FileOperationError) as exc:
            self.audit.record("DELETE_FILE", "BLOCKED", str(file_path), str(exc))
            raise

        src = Path(plan.source_path)
        try:
            self._trash_fn(str(src))
        except Exception as exc:  # noqa: BLE001
            self.audit.record("DELETE_FILE", "ERROR", str(src), exc.__class__.__name__)
            raise FileOperationError(
                f"Recycle Bin move fail hua: {exc.__class__.__name__}. Permanent delete NAHI kiya gaya."
            ) from exc

        self._record_history("DELETE_TO_RECYCLE_BIN", str(src), "Recycle Bin", reversible=False)
        self.audit.record("DELETE_FILE", "OK", str(src), "Moved to Windows Recycle Bin")
        return src

    def execute_organize_plan(
        self,
        plans: list[PlannedAction],
        stop_event: Optional[threading.Event] = None,
    ) -> int:
        """Execute a previously previewed & user-confirmed organize plan."""
        moved = 0
        for plan in plans:
            if stop_event is not None and stop_event.is_set():
                self.audit.record("ORGANIZE_FOLDER", "CANCELLED", "", f"Stopped after {moved} moves")
                break
            src = self.guard.validate_file_read(plan.source_path)
            dst = self.guard.validate_write_target(plan.destination_path, allow_missing_parents=True)
            if dst.exists():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            self._record_history("MOVE", str(src), str(dst), reversible=True)
            self.audit.record("ORGANIZE_MOVE", "OK", str(dst), f"Organized from '{src.parent.name}'")
            moved += 1
        return moved

    def undo_last(self) -> str:
        rec = self.get_last_undoable()
        if rec is None:
            raise FileOperationError("Undo karne ke liye koi recent reversible action nahi hai.")

        try:
            if rec.action_type == "CREATE":
                target = self.guard.validate_file_read(rec.destination_path)
                self._trash_fn(str(target))
                msg = f"Undo complete: Created file '{target.name}' Recycle Bin me bhej di gayi."
            elif rec.action_type in {"RENAME", "MOVE"}:
                cur = self.guard.validate_file_read(rec.destination_path)
                orig = self.guard.validate_write_target(rec.source_path, allow_missing_parents=True)
                if orig.exists():
                    raise FileOperationError(f"Undo blocked: Original path par already file hai:\n{orig}")
                orig.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(cur), str(orig))
                msg = f"Undo complete: '{cur.name}' wapas '{orig}' par restore ho gayi."
            else:
                raise FileOperationError(f"Action '{rec.action_type}' undo support nahi karta.")
        except (FileAccessDeniedError, FileOperationError) as exc:
            self.audit.record("UNDO", "BLOCKED", rec.destination_path, str(exc))
            raise
        except Exception as exc:  # noqa: BLE001
            self.audit.record("UNDO", "ERROR", rec.destination_path, exc.__class__.__name__)
            raise FileOperationError(f"Undo fail hua: {exc.__class__.__name__}") from exc

        with self._connect() as conn:
            conn.execute("UPDATE file_action_history SET undone = 1 WHERE id = ?", (rec.id,))
        self.audit.record("UNDO", "OK", rec.source_path or rec.destination_path, f"Undid {rec.action_type}")
        return msg
