"""Sandboxed subprocess plugin manager for JARVIS (Milestone 9).

SECURITY GUARANTEES & HONEST LIMITATION:
- Plugins start DISABLED by default — user MUST inspect permissions & source before enabling.
- Never auto-installs or auto-executes plugins recommended by an AI model.
- Validates manifest fields & rejects path traversal in 'entry'.
- Executes enabled plugins in a separate subprocess with:
    * minimal scrubbed environment (no API keys or user tokens leaked!)
    * hard execution timeout (default 5.0 seconds)
    * strict JSON stdin/stdout contract
- HONEST LIMITATION: A Python subprocess isolates crashes, timeouts, and env secrets,
  NOT a full OS virtual machine or kernel sandbox. Only enable plugins you trust/reviewed!
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from core.database import Database
from security.audit_log import AuditLogger
from security.file_guard import FileGuard

SETTING_ENABLED_PLUGINS = "enabled_plugins_json"
ALLOWED_PERMISSIONS = frozenset({"files:read_approved", "network:declared"})
MAX_PLUGIN_SOURCE_BYTES = 128 * 1024
DEFAULT_TIMEOUT_SEC = 5.0


class PluginError(Exception):
    """User-friendly error raised on invalid, disabled, or failing plugins."""


@dataclass(frozen=True)
class PluginManifest:
    plugin_id: str
    name: str
    version: str
    publisher: str
    description: str
    entry_file: Path
    plugin_dir: Path
    permissions: tuple[str, ...]
    sample_input: str = ""
    enabled: bool = False


def _scrubbed_env() -> dict[str, str]:
    """Pass only minimal OS runtime vars — strip any API keys/tokens from env."""
    keep = ("SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "PYTHONIOENCODING")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _load_manifest(plugin_dir: Path, enabled_ids: set[str]) -> PluginManifest:
    manifest_path = plugin_dir / "manifest.json"
    if not manifest_path.is_file():
        raise PluginError(f"manifest.json nahi mila in {plugin_dir}")

    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PluginError(f"Invalid manifest.json: {exc.__class__.__name__}") from exc

    plugin_id = str(data.get("id") or "").strip().lower()
    if not plugin_id or any(ch not in "abcdefghijklmnopqrstuvwxyz0123456789_-" for ch in plugin_id):
        raise PluginError(f"Invalid plugin id: '{plugin_id}'")

    entry_rel = str(data.get("entry") or "").strip()
    if not entry_rel or "/" in entry_rel or "\\" in entry_rel or ".." in entry_rel:
        raise PluginError(f"Unsafe plugin entry path: '{entry_rel}'")

    entry_path = (plugin_dir / entry_rel).resolve()
    try:
        entry_path.relative_to(plugin_dir.resolve())
    except ValueError as exc:
        raise PluginError("Security block: Plugin entry path escapes plugin folder.") from exc

    if not entry_path.is_file() or entry_path.suffix.lower() != ".py":
        raise PluginError(f"Plugin entry must be an existing .py file: '{entry_rel}'")

    raw_perms = data.get("permissions") or []
    if not isinstance(raw_perms, list):
        raise PluginError("Manifest 'permissions' list hona chahiye.")
    perms = tuple(str(p).strip() for p in raw_perms if str(p).strip())

    return PluginManifest(
        plugin_id=plugin_id,
        name=str(data.get("name") or plugin_id).strip()[:80],
        version=str(data.get("version") or "0.0.0").strip()[:20],
        publisher=str(data.get("publisher") or "Unknown").strip()[:80],
        description=str(data.get("description") or "").strip()[:300],
        entry_file=entry_path,
        plugin_dir=plugin_dir.resolve(),
        permissions=perms,
        sample_input=str(data.get("sample_input") or "")[:120],
        enabled=plugin_id in enabled_ids,
    )


class PluginManager:
    """Discovers, manages permissions, and executes local plugins in subprocesses."""

    def __init__(
        self,
        plugins_root: str | Path,
        db: Database,
        audit: AuditLogger,
        file_guard: Optional[FileGuard] = None,
        python_exe: Optional[str] = None,
    ) -> None:
        self.plugins_root = Path(plugins_root)
        self.plugins_root.mkdir(parents=True, exist_ok=True)
        self.db = db
        self.audit = audit
        self.file_guard = file_guard
        if python_exe is not None:
            self.python_exe = python_exe
        elif getattr(sys, "frozen", False):
            # When running from PyInstaller JARVIS.exe, sys.executable is the GUI EXE!
            self.python_exe = shutil.which("python") or shutil.which("py") or ""
        else:
            self.python_exe = sys.executable

    def _get_enabled_ids(self) -> set[str]:
        raw = self.db.get_setting(SETTING_ENABLED_PLUGINS, "[]")
        try:
            items = json.loads(raw)
        except ValueError:
            return set()
        return {str(x).strip().lower() for x in items if isinstance(x, str)}

    def _save_enabled_ids(self, enabled_ids: set[str]) -> None:
        self.db.set_setting(SETTING_ENABLED_PLUGINS, json.dumps(sorted(enabled_ids)))

    def list_plugins(self) -> list[PluginManifest]:
        enabled_ids = self._get_enabled_ids()
        plugins: list[PluginManifest] = []
        for child in sorted(self.plugins_root.iterdir()):
            if not child.is_dir():
                continue
            try:
                plugins.append(_load_manifest(child, enabled_ids))
            except PluginError:
                continue
        return plugins

    def get_plugin(self, plugin_id: str) -> PluginManifest:
        target = (plugin_id or "").strip().lower()
        for plugin in self.list_plugins():
            if plugin.plugin_id == target:
                return plugin
        raise PluginError(f"Plugin '{plugin_id}' nahi mila.")

    def read_source(self, plugin_id: str) -> str:
        plugin = self.get_plugin(plugin_id)
        try:
            raw = plugin.entry_file.read_bytes()[:MAX_PLUGIN_SOURCE_BYTES]
            return raw.decode("utf-8", errors="replace")
        except OSError as exc:
            raise PluginError(f"Source read fail hua: {exc.__class__.__name__}") from exc

    def set_enabled(self, plugin_id: str, enabled: bool) -> PluginManifest:
        plugin = self.get_plugin(plugin_id)
        ids = self._get_enabled_ids()
        if enabled:
            unknown = [p for p in plugin.permissions if p not in ALLOWED_PERMISSIONS]
            if unknown:
                self.audit.record("PLUGIN_ENABLE", "BLOCKED", plugin.plugin_id, f"Unknown perms: {unknown}")
                raise PluginError(f"Plugin blocked: unsupported permissions requested: {unknown}")
            ids.add(plugin.plugin_id)
        else:
            ids.discard(plugin.plugin_id)
        self._save_enabled_ids(ids)
        self.audit.record(
            "PLUGIN_ENABLE" if enabled else "PLUGIN_DISABLE",
            "OK",
            plugin.plugin_id,
            f"v{plugin.version} perms={list(plugin.permissions)}",
        )
        return self.get_plugin(plugin.plugin_id)

    def install_from_folder(self, source_folder: str | Path) -> PluginManifest:
        """Copy a validated plugin folder into plugins/ (ALWAYS starts DISABLED)."""
        src = Path(source_folder).resolve()
        if not src.is_dir():
            raise PluginError("Valid plugin folder select karein (jisme manifest.json ho).")
        manifest = _load_manifest(src, set())
        dest = (self.plugins_root / manifest.plugin_id).resolve()
        if dest.exists():
            raise PluginError(f"Plugin '{manifest.plugin_id}' pehle se installed hai. Pehle remove karein.")
        shutil.copytree(src, dest)
        self.audit.record(
            "PLUGIN_ADD",
            "OK",
            manifest.plugin_id,
            f"Added DISABLED (v{manifest.version}, publisher={manifest.publisher})",
        )
        return _load_manifest(dest, self._get_enabled_ids())

    def remove_plugin(self, plugin_id: str) -> None:
        plugin = self.get_plugin(plugin_id)
        ids = self._get_enabled_ids()
        ids.discard(plugin.plugin_id)
        self._save_enabled_ids(ids)
        shutil.rmtree(plugin.plugin_dir)
        self.audit.record("PLUGIN_REMOVE", "OK", plugin.plugin_id, f"Removed v{plugin.version}")

    def run_plugin(
        self,
        plugin_id: str,
        user_input: str = "",
        timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    ) -> str:
        plugin = self.get_plugin(plugin_id)
        if not plugin.enabled:
            self.audit.record("PLUGIN_RUN", "BLOCKED", plugin.plugin_id, "Plugin is disabled")
            raise PluginError(
                f"Plugin '{plugin.name}' disabled hai. Pehle permissions & source check karke 'Enable' karein."
            )

        approved_dirs: list[str] = []
        if "files:read_approved" in plugin.permissions and self.file_guard is not None:
            approved_dirs = [str(p) for p in self.file_guard.list_approved_folders()]

        req_payload = json.dumps(
            {
                "action": "run",
                "input": str(user_input or ""),
                "permissions": list(plugin.permissions),
                "approved_folders": approved_dirs,
            }
        )

        if not self.python_exe:
            self.audit.record("PLUGIN_RUN", "BLOCKED", plugin.plugin_id, "Python runtime not found on PATH")
            raise PluginError(
                "Plugin chalane ke liye system par Python (PATH par) zaroori hai. "
                "Source mode ya Python install karke try karein."
            )

        try:
            proc = subprocess.run(
                [self.python_exe, str(plugin.entry_file)],
                input=req_payload,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                cwd=str(plugin.plugin_dir),
                env=_scrubbed_env(),
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            self.audit.record("PLUGIN_RUN", "BLOCKED", plugin.plugin_id, f"Timeout after {timeout_sec}s")
            raise PluginError(f"Plugin '{plugin.name}' timeout ho gaya ({timeout_sec}s limit) — forcefully stopped.") from exc
        except OSError as exc:
            self.audit.record("PLUGIN_RUN", "ERROR", plugin.plugin_id, exc.__class__.__name__)
            raise PluginError(f"Plugin launch error: {exc.__class__.__name__}") from exc

        raw_out = (proc.stdout or "").strip()
        try:
            parsed = json.loads(raw_out)
        except ValueError:
            self.audit.record("PLUGIN_RUN", "ERROR", plugin.plugin_id, f"Invalid JSON (rc={proc.returncode})")
            raise PluginError("Plugin ne valid JSON response nahi bheja.")

        if not parsed.get("ok"):
            err = str(parsed.get("error") or "Plugin returned error.")
            self.audit.record("PLUGIN_RUN", "ERROR", plugin.plugin_id, err[:160])
            raise PluginError(err)

        output = str(parsed.get("output") or "")
        self.audit.record("PLUGIN_RUN", "OK", plugin.plugin_id, f"Completed ({len(output)} chars)")
        return output
