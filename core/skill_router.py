"""Reusable, permission-gated Skill & Action Router for JARVIS.

ARCHITECTURE & SECURITY GUARANTEES:
- Maintains a strict registry of skills and explicitly registered Python actions
  (NEVER executes arbitrary AI-generated shell commands, eval, or exec).
- Maps varied natural-language phrases (Hindi / Hinglish / English) to the same
  action using the existing AI provider (`core.provider_client.send_chat`).
- Supports optional user-defined local aliases stored in SQLite (`skill_aliases`
  table inside `data/jarvis.db`) for instant 0 ms / offline shortcuts — without
  requiring aliases for every phrase.
- Strictly validates action names, unknown arguments, required arguments, exact
  parameter types (rejecting bool as int!), allowed choices, and permissions
  (`SAFE_READ`, `CONFIRM`, `PIN_REQUIRED`) BEFORE execution.
- Rejects unsupported or ambiguous actions honestly instead of faking success.
- Includes `dry_run=True` preview mode that validates and previews without running.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from core.config import ProviderConfig
from core.database import Database
from core.file_manager import ReadOnlyFileManager
from core.memory import MemoryStore
from core.provider_client import ChatResponse, ProviderError, send_chat
from security.audit_log import AuditLogger

PERMISSION_LEVELS = frozenset({"SAFE_READ", "CONFIRM", "PIN_REQUIRED"})
_VALID_PARAM_TYPES = {"str": str, "int": int, "float": (int, float), "bool": bool}
_ACTION_ID_RE = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")


class SkillRouterError(ValueError):
    """Raised when registering invalid actions or aliases."""


@dataclass(frozen=True)
class ParamSpec:
    name: str
    param_type: str  # "str", "int", "float", "bool"
    required: bool = False
    description: str = ""
    choices: tuple[Any, ...] = ()


@dataclass(frozen=True)
class ActionSpec:
    action_id: str  # e.g. "files.search"
    skill_id: str  # e.g. "files"
    description: str
    params: tuple[ParamSpec, ...] = ()
    permission: str = "SAFE_READ"  # "SAFE_READ" | "CONFIRM" | "PIN_REQUIRED"
    handler: Optional[Callable[..., Any]] = None


@dataclass(frozen=True)
class RouteDecision:
    status: str  # "matched" | "chat" | "ambiguous" | "unsupported" | "invalid_args" | "error"
    action_id: str = ""
    skill_id: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    permission: str = "SAFE_READ"
    reason: str = ""
    candidates: tuple[str, ...] = ()
    source: str = "none"  # "alias" | "llm" | "none"


@dataclass(frozen=True)
class ActionResult:
    ok: bool
    status: str  # "executed" | "dry_run" | "permission_required" | "unsupported" | "invalid_args" | "ambiguous" | "chat" | "error"
    action_id: str
    message: str
    data: Any = None
    dry_run: bool = False
    permission: str = "SAFE_READ"


@dataclass(frozen=True)
class SkillAlias:
    phrase: str
    action_id: str
    default_params: dict[str, Any]


def _normalize_phrase(text: str) -> str:
    cleaned = re.sub(r"[?!.,;:\"'()]+", " ", (text or "").lower())
    return " ".join(cleaned.split())


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse strict JSON from an LLM response (handles optional ```json fences)."""
    cleaned = (raw_text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    try:
        parsed = json.loads(cleaned)
    except ValueError:
        # Try extracting the outermost {...} object only.
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end <= start:
            raise ValueError("LLM response did not contain a JSON object.")
        parsed = json.loads(cleaned[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("Router JSON root must be an object.")
    return parsed


class SkillRouter:
    """Registry, local alias store, NL LLM mapper, validator, and executor."""

    def __init__(self, db_path: Optional[str | Path] = None) -> None:
        self._actions: dict[str, ActionSpec] = {}
        self.db_path: Optional[Path] = Path(db_path) if db_path is not None else None
        if self.db_path is not None:
            if str(self.db_path) != ":memory:":
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._init_alias_table()

    # ---------- SQLite Local Alias Store ----------

    def _connect(self) -> sqlite3.Connection:
        assert self.db_path is not None
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_alias_table(self) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS skill_aliases (
                    phrase TEXT PRIMARY KEY,
                    action_id TEXT NOT NULL,
                    default_params_json TEXT NOT NULL DEFAULT '{}'
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

    def add_alias(
        self,
        phrase: str,
        action_id: str,
        default_params: Optional[dict[str, Any]] = None,
    ) -> SkillAlias:
        if self.db_path is None:
            raise SkillRouterError("Local alias storage requires a SQLite db_path.")
        norm = _normalize_phrase(phrase)
        if not norm:
            raise SkillRouterError("Alias phrase khali nahi ho sakta.")
        params = dict(default_params or {})
        valid, err, normalized_params = self.validate_call(action_id, params)
        if not valid:
            raise SkillRouterError(f"Alias rejected: {err}")

        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO skill_aliases (phrase, action_id, default_params_json)
                VALUES (?, ?, ?)
                """,
                (norm, action_id, json.dumps(normalized_params)),
            )
            conn.commit()
        finally:
            conn.close()
        return SkillAlias(phrase=norm, action_id=action_id, default_params=normalized_params)

    def list_aliases(self) -> list[SkillAlias]:
        if self.db_path is None:
            return []
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT phrase, action_id, default_params_json FROM skill_aliases ORDER BY phrase"
            ).fetchall()
        finally:
            conn.close()
        items: list[SkillAlias] = []
        for row in rows:
            try:
                params = json.loads(row["default_params_json"] or "{}")
            except ValueError:
                params = {}
            if not isinstance(params, dict):
                params = {}
            items.append(SkillAlias(str(row["phrase"]), str(row["action_id"]), params))
        return items

    def remove_alias(self, phrase: str) -> bool:
        if self.db_path is None:
            return False
        norm = _normalize_phrase(phrase)
        conn = self._connect()
        try:
            cur = conn.execute("DELETE FROM skill_aliases WHERE phrase = ?", (norm,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def _lookup_alias(self, user_text: str) -> Optional[SkillAlias]:
        if self.db_path is None:
            return None
        norm = _normalize_phrase(user_text)
        if not norm:
            return None
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT phrase, action_id, default_params_json FROM skill_aliases WHERE phrase = ?",
                (norm,),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        try:
            params = json.loads(row["default_params_json"] or "{}")
        except ValueError:
            params = {}
        return SkillAlias(str(row["phrase"]), str(row["action_id"]), params if isinstance(params, dict) else {})

    # ---------- Action Registry & Validation ----------

    def register(self, spec: ActionSpec) -> None:
        if not _ACTION_ID_RE.match(spec.action_id):
            raise SkillRouterError(f"Invalid action_id '{spec.action_id}' (expected 'skill.action').")
        if spec.permission not in PERMISSION_LEVELS:
            raise SkillRouterError(f"Invalid permission '{spec.permission}'.")
        for p in spec.params:
            if p.param_type not in _VALID_PARAM_TYPES:
                raise SkillRouterError(f"Unsupported param_type '{p.param_type}' on '{spec.action_id}.{p.name}'.")
        self._actions[spec.action_id] = spec

    def list_actions(self) -> list[ActionSpec]:
        return [self._actions[k] for k in sorted(self._actions)]

    def get_action(self, action_id: str) -> Optional[ActionSpec]:
        return self._actions.get((action_id or "").strip())

    def validate_call(
        self,
        action_id: str,
        raw_params: Optional[dict[str, Any]] = None,
    ) -> tuple[bool, str, dict[str, Any]]:
        """Validate action existence, unknown args, required args, exact types & choices."""
        spec = self.get_action(action_id)
        if spec is None:
            return False, f"Action '{action_id}' supported/registered nahi hai.", {}

        params_in = raw_params if isinstance(raw_params, dict) else {}
        if raw_params is not None and not isinstance(raw_params, dict):
            return False, "Action parameters JSON object (dict) hona chahiye.", {}

        param_map = {p.name: p for p in spec.params}
        unknown = sorted(k for k in params_in if k not in param_map)
        if unknown:
            return False, f"Unknown parameter(s) for '{action_id}': {', '.join(unknown)}.", {}

        validated: dict[str, Any] = {}
        for p in spec.params:
            if p.name not in params_in or params_in[p.name] is None:
                if p.required:
                    return False, f"Required parameter missing: '{p.name}' ({p.param_type}).", {}
                continue
            val = params_in[p.name]
            expected = _VALID_PARAM_TYPES[p.param_type]
            # Strict check: Python treats bool as subclass of int!
            if p.param_type in {"int", "float"} and isinstance(val, bool):
                return False, f"Parameter '{p.name}' must be {p.param_type}, not bool.", {}
            if not isinstance(val, expected):
                return False, f"Parameter '{p.name}' must be {p.param_type}, got {type(val).__name__}.", {}
            if p.param_type == "str":
                val = val.strip()
                if p.required and not val:
                    return False, f"Required string parameter '{p.name}' khali nahi ho sakta.", {}
            if p.param_type == "float":
                val = float(val)
            if p.choices and val not in p.choices:
                return False, f"Parameter '{p.name}' must be one of {list(p.choices)}, got {val!r}.", {}
            validated[p.name] = val

        return True, "", validated

    # ---------- Natural-Language Routing ----------

    def _build_routing_prompt(self, user_text: str) -> list[dict[str, str]]:
        catalog = []
        for spec in self.list_actions():
            catalog.append(
                {
                    "action_id": spec.action_id,
                    "skill_id": spec.skill_id,
                    "description": spec.description,
                    "permission": spec.permission,
                    "params": [
                        {
                            "name": p.name,
                            "type": p.param_type,
                            "required": p.required,
                            "description": p.description,
                            **({"choices": list(p.choices)} if p.choices else {}),
                        }
                        for p in spec.params
                    ],
                }
            )
        sys_msg = (
            "You are JARVIS's strict JSON Skill Router. Map the user's request (Hindi, Hinglish, or English) "
            "to EXACTLY ONE registered action below, or return chat/ambiguous/unsupported.\n"
            "RULES:\n"
            "- Output ONLY raw JSON (no markdown commentary).\n"
            "- NEVER invent action IDs that are not in the registry.\n"
            "- NEVER generate shell commands.\n"
            "- If the user asks for a computer action that is NOT in the registry (e.g. shutdown PC, send WhatsApp), "
            'return {"status":"unsupported","action_id":"","params":{},"candidates":[],"reason":"..."}.\n'
            "- If the user request could match 2+ actions equally, "
            'return {"status":"ambiguous","action_id":"","params":{},"candidates":["a.b","c.d"],"reason":"..."}.\n'
            "- If the user is just chatting/asking a general question, "
            'return {"status":"chat","action_id":"","params":{},"candidates":[],"reason":"general chat"}.\n'
            "- If clearly matched, "
            'return {"status":"matched","action_id":"...","params":{...},"candidates":[],"reason":"..."}.\n\n'
            f"REGISTERED ACTIONS:\n{json.dumps(catalog, ensure_ascii=False)}"
        )
        return [
            {"role": "system", "content": sys_msg},
            {"role": "user", "content": user_text},
        ]

    def route(
        self,
        user_text: str,
        *,
        config: Optional[ProviderConfig] = None,
        api_key: Optional[str] = None,
        offline_mode: bool = False,
        llm_sender: Optional[Callable[..., ChatResponse]] = None,
    ) -> RouteDecision:
        """Route user text via local alias first, then existing AI provider."""
        raw = (user_text or "").strip()
        if not raw:
            return RouteDecision(status="error", reason="Khali request route nahi kar sakte.")

        # 1. Exact local user-defined alias (0 ms, works offline!)
        alias = self._lookup_alias(raw)
        if alias is not None:
            valid, err, clean_params = self.validate_call(alias.action_id, alias.default_params)
            if not valid:
                return RouteDecision(
                    status="invalid_args",
                    action_id=alias.action_id,
                    reason=f"Alias '{alias.phrase}' invalid: {err}",
                    source="alias",
                )
            spec = self.get_action(alias.action_id)
            assert spec is not None
            return RouteDecision(
                status="matched",
                action_id=spec.action_id,
                skill_id=spec.skill_id,
                params=clean_params,
                permission=spec.permission,
                reason=f"Matched local alias '{alias.phrase}'",
                source="alias",
            )

        # 2. If offline or no provider configured, skip LLM cleanly.
        sender = llm_sender or send_chat
        if config is None or (offline_mode and not config.is_local and llm_sender is None):
            return RouteDecision(
                status="chat",
                reason="No active AI provider for NL skill routing (alias check only).",
                source="none",
            )

        # 3. Map natural language using the existing AI provider.
        messages = self._build_routing_prompt(raw)
        try:
            resp = sender(config=config, messages=messages, api_key=api_key, timeout=12.0)
            data = _extract_json_object(resp.text)
        except (ProviderError, ValueError, KeyError, TypeError) as exc:
            return RouteDecision(
                status="error",
                reason=f"Skill router AI parse error: {exc}",
                source="llm",
            )

        status = str(data.get("status") or "").strip().lower()
        reason = str(data.get("reason") or "").strip()
        candidates_raw = data.get("candidates") or []
        candidates = tuple(str(c) for c in candidates_raw if isinstance(c, str))

        if status == "chat":
            return RouteDecision(status="chat", reason=reason, source="llm")
        if status == "unsupported":
            return RouteDecision(
                status="unsupported",
                action_id=str(data.get("action_id") or ""),
                reason=reason or "Ye action abhi supported nahi hai.",
                candidates=candidates,
                source="llm",
            )
        if status == "ambiguous":
            return RouteDecision(
                status="ambiguous",
                reason=reason or "Request ambiguous hai — please clear specify karein.",
                candidates=candidates,
                source="llm",
            )
        if status != "matched":
            return RouteDecision(
                status="unsupported",
                reason=reason or f"Unknown router status '{status}'.",
                source="llm",
            )

        action_id = str(data.get("action_id") or "").strip()
        spec = self.get_action(action_id)
        if spec is None:
            return RouteDecision(
                status="unsupported",
                action_id=action_id,
                reason=f"Action '{action_id}' supported/registered nahi hai.",
                source="llm",
            )

        valid, err, clean_params = self.validate_call(action_id, data.get("params"))
        if not valid:
            return RouteDecision(
                status="invalid_args",
                action_id=action_id,
                skill_id=spec.skill_id,
                permission=spec.permission,
                reason=err,
                source="llm",
            )

        return RouteDecision(
            status="matched",
            action_id=spec.action_id,
            skill_id=spec.skill_id,
            params=clean_params,
            permission=spec.permission,
            reason=reason or f"Matched '{spec.action_id}' via AI provider.",
            source="llm",
        )

    # ---------- Safe Execution & Dry-Run ----------

    def execute(
        self,
        decision: RouteDecision,
        *,
        dry_run: bool = False,
        confirmed: bool = False,
        pin_verified: bool = False,
        audit: Optional[AuditLogger] = None,
    ) -> ActionResult:
        """Validate permissions & execute registered action (or preview in dry-run)."""
        if decision.status != "matched":
            return ActionResult(
                ok=(decision.status == "chat"),
                status=decision.status,
                action_id=decision.action_id,
                message=decision.reason or f"Cannot execute decision with status '{decision.status}'.",
                data={"candidates": list(decision.candidates)} if decision.candidates else None,
                dry_run=dry_run,
                permission=decision.permission,
            )

        valid, err, clean_params = self.validate_call(decision.action_id, decision.params)
        if not valid:
            if audit is not None:
                audit.record("SKILL_ACTION", "BLOCKED", decision.action_id, err)
            return ActionResult(
                ok=False,
                status="invalid_args",
                action_id=decision.action_id,
                message=err,
                dry_run=dry_run,
            )

        spec = self.get_action(decision.action_id)
        assert spec is not None

        if dry_run:
            preview = (
                f"[DRY-RUN] Action '{spec.action_id}' ({spec.permission}) would run "
                f"with params={json.dumps(clean_params, ensure_ascii=False)}."
            )
            return ActionResult(
                ok=True,
                status="dry_run",
                action_id=spec.action_id,
                message=preview,
                data={"skill_id": spec.skill_id, "params": clean_params, "permission": spec.permission},
                dry_run=True,
                permission=spec.permission,
            )

        # Enforce permission gate BEFORE running any handler!
        if spec.permission == "CONFIRM" and not confirmed:
            if audit is not None:
                audit.record("SKILL_ACTION", "BLOCKED", spec.action_id, "Confirmation required")
            return ActionResult(
                ok=False,
                status="permission_required",
                action_id=spec.action_id,
                message=f"Action '{spec.action_id}' ke liye explicit user confirmation zaroori hai.",
                permission=spec.permission,
            )
        if spec.permission == "PIN_REQUIRED" and not (confirmed and pin_verified):
            if audit is not None:
                audit.record("SKILL_ACTION", "BLOCKED", spec.action_id, "PIN + confirmation required")
            return ActionResult(
                ok=False,
                status="permission_required",
                action_id=spec.action_id,
                message=f"Action '{spec.action_id}' ke liye confirmation aur sahi PIN zaroori hai.",
                permission=spec.permission,
            )

        if spec.handler is None:
            return ActionResult(
                ok=False,
                status="unsupported",
                action_id=spec.action_id,
                message=f"Action '{spec.action_id}' ka handler abhi attach nahi hai.",
                permission=spec.permission,
            )

        try:
            output = spec.handler(**clean_params)
        except Exception as exc:  # noqa: BLE001
            if audit is not None:
                audit.record("SKILL_ACTION", "ERROR", spec.action_id, exc.__class__.__name__)
            return ActionResult(
                ok=False,
                status="error",
                action_id=spec.action_id,
                message=f"Action '{spec.action_id}' fail hui: {exc}",
                permission=spec.permission,
            )

        if audit is not None:
            audit.record("SKILL_ACTION", "OK", spec.action_id, f"source={decision.source}")
        if isinstance(output, ActionResult):
            return output
        return ActionResult(
            ok=True,
            status="executed",
            action_id=spec.action_id,
            message=str(output),
            data=output,
            permission=spec.permission,
        )


def build_default_skill_router(
    db: Database,
    file_manager: ReadOnlyFileManager,
    audit_logger: Optional[AuditLogger] = None,
    memory_store: Optional[MemoryStore] = None,
) -> SkillRouter:
    """Create the integrated JARVIS SkillRouter wired to real existing modules."""
    router = SkillRouter(db_path=db.db_path)

    def _get_time() -> str:
        now = datetime.now()
        return f"Abhi time hai {now.strftime('%I:%M %p')}, aur date hai {now.strftime('%A, %d %B %Y')}."

    def _get_status() -> str:
        folders = len(file_manager.guard.list_approved_folders())
        recent = len(audit_logger.list_recent(limit=50)) if audit_logger is not None else 0
        return f"Approved folders: {folders}. Recent audit events: {recent}."

    def _list_files() -> str:
        entries = file_manager.search_files(query="", search_content=False)
        if not entries:
            return "Approved folders me abhi koi file nahi mili."
        names = [e.name for e in entries[:15]]
        return f"{len(entries)} files mili: " + ", ".join(names)

    def _search_files(query: str) -> str:
        entries = file_manager.search_files(query=query, search_content=True)
        if not entries:
            return f"'{query}' ke liye approved folders me koi file nahi mili."
        names = [e.name for e in entries[:10]]
        return f"'{query}' match hua ({len(entries)}): " + ", ".join(names)

    def _summarize_file(filename: str) -> str:
        entries = file_manager.search_files(query=filename, search_content=False)
        exact = next((e for e in entries if e.name.lower() == filename.lower()), None)
        target = exact or (entries[0] if entries else None)
        if target is None:
            return f"File '{filename}' approved folders me nahi mili."
        _preview, summary = file_manager.summarize_file_offline(target.path)
        return f"{target.name}: {summary.summary_text}"

    def _search_memory(query: str) -> str:
        if memory_store is None:
            return "Memory store available nahi hai."
        items = memory_store.list_memories(search=query, approved_only=True)
        if not items:
            return f"'{query}' ke liye koi saved memory nahi mili."
        return "; ".join(it.content for it in items[:5])

    router.register(
        ActionSpec(
            action_id="system.get_time",
            skill_id="system",
            description="Return current local date and time.",
            permission="SAFE_READ",
            handler=_get_time,
        )
    )
    router.register(
        ActionSpec(
            action_id="system.get_status",
            skill_id="system",
            description="Return approved folder count and recent audit log count.",
            permission="SAFE_READ",
            handler=_get_status,
        )
    )
    router.register(
        ActionSpec(
            action_id="files.list",
            skill_id="files",
            description="List files inside user-approved folders (read-only).",
            permission="SAFE_READ",
            handler=_list_files,
        )
    )
    router.register(
        ActionSpec(
            action_id="files.search",
            skill_id="files",
            description="Search filenames and text content inside user-approved folders.",
            params=(ParamSpec("query", "str", required=True, description="Search keyword"),),
            permission="SAFE_READ",
            handler=_search_files,
        )
    )
    router.register(
        ActionSpec(
            action_id="files.summarize",
            skill_id="files",
            description="Create an offline extractive summary of a file inside approved folders.",
            params=(ParamSpec("filename", "str", required=True, description="Target filename"),),
            permission="SAFE_READ",
            handler=_summarize_file,
        )
    )
    router.register(
        ActionSpec(
            action_id="memory.search",
            skill_id="memory",
            description="Search user-approved saved local memories.",
            params=(ParamSpec("query", "str", required=True, description="Memory search keyword"),),
            permission="SAFE_READ",
            handler=_search_memory,
        )
    )
    router.register(
        ActionSpec(
            action_id="vault.unlock",
            skill_id="security",
            description="Request unlocking the PIN-protected private Admin Vault tabs and Settings.",
            permission="PIN_REQUIRED",
            handler=lambda: "PIN_UNLOCK_READY",
        )
    )

    from core.computer_control import register_computer_use_actions
    from core.computer_use_adapter import ComputerUseAdapter

    adapter = ComputerUseAdapter(
        file_guard=file_manager.guard,
        audit_logger=audit_logger,
    )
    register_computer_use_actions(router, adapter=adapter)
    return router
