"""Strict read-only file access guard for JARVIS (Milestone 3).

SECURITY RULES:
- Deny-by-default: JARVIS can ONLY access folders explicitly approved by the user.
- Blocks Windows system folders, drive roots, browser profiles, and credential stores
  even if someone tries to approve them manually.
- Resolves symlinks / '..' traversal before checking allowlist membership.
- Blocks known secret filenames (.env, private keys, password databases, etc.).
- Stores ONLY approved folder paths (non-secret) in SQLite.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from core.database import Database

SETTING_APPROVED_FOLDERS = "approved_folders_json"

# Folder name parts blocked anywhere inside a path (lowercase comparisons).
BLOCKED_PATH_PARTS = frozenset(
    {
        ".ssh",
        ".gnupg",
        ".aws",
        ".azure",
        ".kube",
        ".docker",
        ".git",
        "$recycle.bin",
        "system volume information",
    }
)

# Sensitive browser/credential subpaths (relative lowercase POSIX segments).
BLOCKED_SUBPATH_SEQUENCES: tuple[tuple[str, ...], ...] = (
    ("google", "chrome", "user data"),
    ("microsoft", "edge", "user data"),
    ("bravesoftware", "brave-browser", "user data"),
    ("mozilla", "firefox", "profiles"),
    ("microsoft", "credentials"),
    ("microsoft", "protect"),
    ("microsoft", "vault"),
    ("windows", "system32"),
)

# Exact or suffix secret/credential filenames blocked from preview/content search.
BLOCKED_FILENAMES = frozenset(
    {
        ".env",
        "id_rsa",
        "id_ed25519",
        "id_ecdsa",
        "login data",
        "cookies",
        "web data",
        "local state",
        "ntuser.dat",
        "sam",
        "security",
        "system",
    }
)

BLOCKED_FILE_EXTENSIONS = frozenset(
    {".pem", ".key", ".pfx", ".p12", ".kdbx", ".jks", ".keystore", ".rdp"}
)


class FileAccessDeniedError(PermissionError):
    """Raised whenever a path violates JARVIS's folder allowlist or blocklist."""


def _default_system_roots() -> list[Path]:
    candidates = [
        os.environ.get("WINDIR", r"C:\Windows"),
        os.environ.get("ProgramFiles", r"C:\Program Files"),
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        os.environ.get("ProgramData", r"C:\ProgramData"),
        r"C:\Recovery",
        r"C:\Boot",
    ]
    roots: list[Path] = []
    for raw in candidates:
        if raw:
            try:
                roots.append(Path(raw).resolve())
            except OSError:
                continue
    return roots


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def is_drive_root(path: Path) -> bool:
    resolved = path.resolve()
    return resolved == resolved.parent


def is_sensitive_path(path: Path) -> tuple[bool, str]:
    """Return (True, reason) if path points to a protected OS, browser, or secret location."""
    try:
        resolved = path.resolve()
    except OSError:
        return True, "Path resolve nahi ho paaya (invalid ya inaccessible path)."

    if is_drive_root(resolved):
        return True, "Poora drive root (e.g. C:\\ ya D:\\) approve karna safe nahi hai — koi specific folder chunein."

    for sys_root in _default_system_roots():
        if _is_within(resolved, sys_root):
            return True, f"Windows protected/system folder blocked hai: {sys_root}"

    lower_parts = tuple(p.lower() for p in resolved.parts)
    for part in lower_parts:
        if part in BLOCKED_PATH_PARTS:
            return True, f"Protected/credential folder blocked hai ('{part}')."

    for seq in BLOCKED_SUBPATH_SEQUENCES:
        n = len(seq)
        for i in range(0, len(lower_parts) - n + 1):
            if lower_parts[i : i + n] == seq:
                return True, f"Protected browser/OS credential path blocked hai ({'/'.join(seq)})."

    return False, ""


def is_sensitive_file(path: Path) -> tuple[bool, str]:
    """Return (True, reason) if a file itself looks like a credential or secret."""
    blocked_dir, reason = is_sensitive_path(path)
    if blocked_dir:
        return True, reason

    name_lower = path.name.lower()
    if name_lower in BLOCKED_FILENAMES or name_lower.startswith(".env."):
        return True, f"Sensitive/credential file blocked hai ('{path.name}')."

    if path.suffix.lower() in BLOCKED_FILE_EXTENSIONS:
        return True, f"Protected key/certificate file type blocked hai ('{path.suffix}')."

    return False, ""


class FileGuard:
    """Enforces user-approved read-only folders backed by SQLite settings."""

    def __init__(self, db: Database, extra_blocked_roots: list[Path] | None = None) -> None:
        self.db = db
        self._extra_blocked_roots = [p.resolve() for p in (extra_blocked_roots or [])]

    def list_approved_folders(self) -> list[Path]:
        raw = self.db.get_setting(SETTING_APPROVED_FOLDERS, "[]")
        try:
            items = json.loads(raw)
        except ValueError:
            return []
        if not isinstance(items, list):
            return []
        result: list[Path] = []
        for entry in items:
            if isinstance(entry, str) and entry.strip():
                result.append(Path(entry))
        return result

    def _save_approved_folders(self, folders: list[Path]) -> None:
        serialized = json.dumps([str(p) for p in folders])
        self.db.set_setting(SETTING_APPROVED_FOLDERS, serialized)

    def _check_extra_blocks(self, resolved: Path) -> None:
        for root in self._extra_blocked_roots:
            if _is_within(resolved, root):
                raise FileAccessDeniedError(f"Protected folder blocked hai: {root}")

    def approve_folder(self, folder_path: str | Path) -> Path:
        candidate = Path(folder_path)
        if not candidate.exists() or not candidate.is_dir():
            raise FileAccessDeniedError("Valid existing folder select karein.")

        resolved = candidate.resolve()
        self._check_extra_blocks(resolved)
        blocked, reason = is_sensitive_path(resolved)
        if blocked:
            raise FileAccessDeniedError(reason)

        current = self.list_approved_folders()
        if any(p.resolve() == resolved for p in current):
            return resolved
        current.append(resolved)
        self._save_approved_folders(current)
        return resolved

    def revoke_folder(self, folder_path: str | Path) -> bool:
        target = Path(folder_path).resolve()
        current = self.list_approved_folders()
        updated = [p for p in current if p.resolve() != target]
        if len(updated) == len(current):
            return False
        self._save_approved_folders(updated)
        return True

    def validate_folder_access(self, folder_path: str | Path) -> Path:
        resolved = Path(folder_path).resolve()
        self._check_extra_blocks(resolved)
        blocked, reason = is_sensitive_path(resolved)
        if blocked:
            raise FileAccessDeniedError(reason)
        approved = [p.resolve() for p in self.list_approved_folders()]
        if not any(_is_within(resolved, root) for root in approved):
            raise FileAccessDeniedError(
                "Ye folder approved list me nahi hai. Pehle '+ Approve Folder' se permission dein."
            )
        return resolved

    def validate_file_read(self, file_path: str | Path) -> Path:
        """Strictly validate a file path (including symlink resolution) for read-only access."""
        raw = Path(file_path)
        try:
            resolved = raw.resolve(strict=True)
        except OSError as exc:
            raise FileAccessDeniedError("File exist nahi karti ya access nahi hai.") from exc

        if not resolved.is_file():
            raise FileAccessDeniedError("Selected path ek normal file nahi hai.")

        self._check_extra_blocks(resolved)
        blocked, reason = is_sensitive_file(resolved)
        if blocked:
            raise FileAccessDeniedError(reason)

        approved = [p.resolve() for p in self.list_approved_folders()]
        if not any(_is_within(resolved, root) for root in approved):
            raise FileAccessDeniedError(
                "Access denied: File kisi approved folder ke bahar hai (traversal/symlink blocked)."
            )
        return resolved

    def validate_write_target(self, target_path: str | Path, allow_missing_parents: bool = False) -> Path:
        """Validate a create/rename/move destination path strictly inside an approved folder.

        Blocks path traversal, symlinks, Windows system folders, sensitive filenames,
        and targets outside user-approved folders.
        """
        raw = Path(target_path)
        if not raw.name or raw.name in {".", ".."}:
            raise FileAccessDeniedError("Invalid target filename.")

        # Walk up to check existing ancestors for symlinks.
        probe = raw
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        if probe.is_symlink():
            raise FileAccessDeniedError("Security block: Symlink target allowed nahi hai.")

        if not allow_missing_parents and not raw.parent.exists():
            raise FileAccessDeniedError("Destination parent folder exist nahi karta.")

        try:
            resolved = raw.resolve(strict=False)
        except OSError as exc:
            raise FileAccessDeniedError("Destination path resolve nahi ho paaya.") from exc

        if raw.exists() and raw.is_symlink():
            raise FileAccessDeniedError("Security block: Existing symlink overwrite nahi kar sakte.")

        self._check_extra_blocks(resolved)
        blocked, reason = is_sensitive_file(resolved)
        if blocked:
            raise FileAccessDeniedError(reason)

        approved = [p.resolve() for p in self.list_approved_folders()]
        if not any(_is_within(resolved, root) for root in approved):
            raise FileAccessDeniedError(
                "Access denied: Destination kisi approved folder ke bahar hai."
            )
        return resolved
