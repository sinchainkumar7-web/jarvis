"""Modular declarative Skill System for JARVIS (SKILL.md format).

Unlike Python Plugins (subprocess code), Skills are pure, safe Markdown
instruction packs with lightweight YAML-style frontmatter:

    ---
    id: study_helper
    name: Study & Exam Helper
    version: 1.0.0
    publisher: Built-in
    description: Explains topics simply and creates quick quizzes.
    triggers: exam, quiz, notes, padhai, samjhao
    ---
    Instructions for how JARVIS should answer when this skill triggers...

SECURITY GUARANTEES:
- Pure declarative text — ZERO arbitrary code execution.
- Rejects path traversal, invalid skill IDs, and secret/API-key patterns.
- Injects at most 2 matching skills per turn to keep responses fast & concise.
- Built-in reviewed skills can run immediately; newly imported/custom skills
  start DISABLED until the user explicitly enables them in the Admin Vault.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from core.database import Database
from security.audit_log import AuditLogger
from security.error_logger import redact_secrets

SETTING_ENABLED_SKILLS = "enabled_skills_json"
SETTING_SKILLS_SEEDED = "skills_builtin_seeded"
MAX_SKILL_BYTES = 32 * 1024
MAX_INJECTED_SKILLS = 2
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")
_SECRET_RE = re.compile(
    r"(AQ\.[A-Za-z0-9._\-]{8,}|AIza[A-Za-z0-9_\-]{12,}|sk-[A-Za-z0-9_\-]{10,}|"
    r"gsk_[A-Za-z0-9_\-]{10,}|password\s*[:=]\s*\S+|api[_-]?key\s*[:=]\s*\S+)",
    re.IGNORECASE,
)


class SkillError(Exception):
    """User-friendly error raised on invalid, unsafe, or missing skills."""


@dataclass(frozen=True)
class Skill:
    skill_id: str
    name: str
    version: str
    publisher: str
    description: str
    triggers: tuple[str, ...]
    instructions: str
    skill_file: Path
    enabled: bool = False
    builtin: bool = False


def _validate_skill_id(skill_id: str) -> str:
    clean = (skill_id or "").strip().lower()
    if not _ID_RE.match(clean):
        raise SkillError(
            "Invalid skill ID. Sirf lowercase letters, numbers, '-' ya '_' (2-49 chars) allowed hain."
        )
    return clean


def _parse_skill_md(text: str, folder_id: str) -> dict[str, object]:
    """Parse lightweight --- frontmatter --- + Markdown body."""
    raw = (text or "").replace("\r\n", "\n")
    meta: dict[str, str] = {}
    body = raw.strip()

    if raw.startswith("---\n"):
        end_idx = raw.find("\n---\n", 4)
        if end_idx == -1 and raw.endswith("\n---"):
            end_idx = len(raw) - 4
        if end_idx != -1:
            header = raw[4:end_idx]
            body = raw[end_idx + 5 :].strip() if end_idx + 5 <= len(raw) else ""
            for line in header.splitlines():
                if ":" not in line:
                    continue
                k, v = line.split(":", 1)
                meta[k.strip().lower()] = v.strip()

    skill_id = _validate_skill_id(meta.get("id") or folder_id)
    raw_triggers = meta.get("triggers", "")
    triggers = tuple(
        t.strip().lower() for t in raw_triggers.split(",") if t.strip()
    )
    publisher = meta.get("publisher") or "Custom"
    return {
        "skill_id": skill_id,
        "name": (meta.get("name") or skill_id.replace("_", " ").title())[:80],
        "version": (meta.get("version") or "1.0.0")[:20],
        "publisher": publisher[:60],
        "description": (meta.get("description") or "")[:240],
        "triggers": triggers,
        "instructions": body[:6000],
        "builtin": publisher.strip().lower() == "built-in",
    }


def _render_skill_md(
    skill_id: str,
    name: str,
    version: str,
    publisher: str,
    description: str,
    triggers: list[str] | tuple[str, ...],
    instructions: str,
) -> str:
    trig_line = ", ".join(t.strip().lower() for t in triggers if t.strip())
    return (
        "---\n"
        f"id: {skill_id}\n"
        f"name: {name.strip()}\n"
        f"version: {version.strip() or '1.0.0'}\n"
        f"publisher: {publisher.strip() or 'Custom'}\n"
        f"description: {description.strip()}\n"
        f"triggers: {trig_line}\n"
        "---\n\n"
        f"{instructions.strip()}\n"
    )


class SkillManager:
    """Discovers, validates, persists, matches, and manages declarative SKILL.md packs."""

    def __init__(
        self,
        skills_root: str | Path,
        db: Database,
        audit: Optional[AuditLogger] = None,
    ) -> None:
        self.skills_root = Path(skills_root)
        self.skills_root.mkdir(parents=True, exist_ok=True)
        self.db = db
        self.audit = audit
        self._seed_builtins_once()

    def _get_enabled_ids(self) -> set[str]:
        raw = self.db.get_setting(SETTING_ENABLED_SKILLS, "[]")
        try:
            items = json.loads(raw)
        except ValueError:
            return set()
        return {str(x).strip().lower() for x in items if isinstance(x, str)}

    def _save_enabled_ids(self, ids: set[str]) -> None:
        self.db.set_setting(SETTING_ENABLED_SKILLS, json.dumps(sorted(ids)))

    def _seed_builtins_once(self) -> None:
        """Auto-enable reviewed built-in starter skills on first run only."""
        if self.db.get_setting(SETTING_SKILLS_SEEDED, "0") == "1":
            return
        ids = self._get_enabled_ids()
        for child in sorted(self.skills_root.iterdir()):
            if not child.is_dir():
                continue
            skill_file = child / "SKILL.md"
            if not skill_file.is_file():
                continue
            try:
                parsed = _parse_skill_md(skill_file.read_text(encoding="utf-8"), child.name)
                if parsed["builtin"]:
                    ids.add(str(parsed["skill_id"]))
            except (OSError, SkillError):
                continue
        self._save_enabled_ids(ids)
        self.db.set_setting(SETTING_SKILLS_SEEDED, "1")

    def _audit(self, action: str, status: str, target: str, detail: str = "") -> None:
        if self.audit is not None:
            safe_detail = redact_secrets(detail)[:200]
            self.audit.record(action, status, target, safe_detail)

    def list_skills(self) -> list[Skill]:
        enabled_ids = self._get_enabled_ids()
        skills: list[Skill] = []
        root_resolved = self.skills_root.resolve()
        for child in sorted(self.skills_root.iterdir()):
            if not child.is_dir():
                continue
            skill_file = (child / "SKILL.md").resolve()
            try:
                skill_file.relative_to(root_resolved)
            except ValueError:
                continue
            if not skill_file.is_file():
                continue
            try:
                raw = skill_file.read_bytes()[:MAX_SKILL_BYTES].decode("utf-8", errors="replace")
                parsed = _parse_skill_md(raw, child.name)
            except (OSError, SkillError):
                continue
            sid = str(parsed["skill_id"])
            skills.append(
                Skill(
                    skill_id=sid,
                    name=str(parsed["name"]),
                    version=str(parsed["version"]),
                    publisher=str(parsed["publisher"]),
                    description=str(parsed["description"]),
                    triggers=tuple(parsed["triggers"]),  # type: ignore[arg-type]
                    instructions=str(parsed["instructions"]),
                    skill_file=skill_file,
                    enabled=sid in enabled_ids,
                    builtin=bool(parsed["builtin"]),
                )
            )
        return skills

    def get_skill(self, skill_id: str) -> Skill:
        target = (skill_id or "").strip().lower()
        for skill in self.list_skills():
            if skill.skill_id == target:
                return skill
        raise SkillError(f"Skill '{skill_id}' nahi mili.")

    def set_enabled(self, skill_id: str, enabled: bool) -> Skill:
        skill = self.get_skill(skill_id)
        ids = self._get_enabled_ids()
        if enabled:
            ids.add(skill.skill_id)
        else:
            ids.discard(skill.skill_id)
        self._save_enabled_ids(ids)
        self._audit("SKILL_TOGGLE", "OK", skill.skill_id, f"enabled={enabled}")
        return self.get_skill(skill.skill_id)

    def save_skill(
        self,
        skill_id: str,
        name: str,
        description: str,
        triggers: list[str] | tuple[str, ...],
        instructions: str,
        version: str = "1.0.0",
        publisher: str = "Custom",
        enable_immediately: bool = False,
    ) -> Skill:
        sid = _validate_skill_id(skill_id)
        clean_name = (name or "").strip()
        clean_desc = (description or "").strip()
        clean_instr = (instructions or "").strip()
        if not clean_name:
            raise SkillError("Skill ka naam khali nahi ho sakta.")
        if not clean_instr:
            raise SkillError("Skill instructions khali nahi ho sakti.")
        if _SECRET_RE.search(clean_instr) or _SECRET_RE.search(clean_desc):
            self._audit("SKILL_SAVE", "BLOCKED", sid, "Secret pattern detected")
            raise SkillError("Security block: Skill me API key, password ya token save nahi kar sakte!")

        clean_triggers = [t.strip().lower() for t in triggers if t.strip()]
        if not clean_triggers:
            raise SkillError("Kam se kam 1 trigger keyword daalein (e.g. exam, quiz).")

        skill_dir = (self.skills_root / sid).resolve()
        try:
            skill_dir.relative_to(self.skills_root.resolve())
        except ValueError as exc:
            raise SkillError("Security block: Unsafe skill folder path.") from exc

        skill_dir.mkdir(parents=True, exist_ok=True)
        md_text = _render_skill_md(
            skill_id=sid,
            name=clean_name,
            version=version,
            publisher=publisher,
            description=clean_desc,
            triggers=clean_triggers,
            instructions=clean_instr,
        )
        encoded = md_text.encode("utf-8")
        if len(encoded) > MAX_SKILL_BYTES:
            raise SkillError(f"Skill size limit ({MAX_SKILL_BYTES // 1024} KB) se zyada hai.")
        (skill_dir / "SKILL.md").write_bytes(encoded)

        if enable_immediately:
            ids = self._get_enabled_ids()
            ids.add(sid)
            self._save_enabled_ids(ids)

        self._audit("SKILL_SAVE", "OK", sid, f"name={clean_name}, triggers={len(clean_triggers)}")
        return self.get_skill(sid)

    def delete_skill(self, skill_id: str) -> None:
        skill = self.get_skill(skill_id)
        skill_dir = skill.skill_file.parent.resolve()
        try:
            skill_dir.relative_to(self.skills_root.resolve())
        except ValueError as exc:
            raise SkillError("Security block: Cannot delete outside skills folder.") from exc
        shutil.rmtree(skill_dir)
        ids = self._get_enabled_ids()
        ids.discard(skill.skill_id)
        self._save_enabled_ids(ids)
        self._audit("SKILL_DELETE", "OK", skill.skill_id, "Removed skill folder")

    def match_skills(self, user_text: str, max_results: int = MAX_INJECTED_SKILLS) -> list[Skill]:
        """Return enabled skills whose trigger keywords match user_text (ranked by hits)."""
        low = " ".join((user_text or "").lower().replace("?", " ").replace("!", " ").replace(",", " ").split())
        if not low:
            return []
        scored: list[tuple[int, Skill]] = []
        for skill in self.list_skills():
            if not skill.enabled or not skill.triggers:
                continue
            hits = sum(1 for trig in skill.triggers if trig and trig in low)
            if hits > 0:
                scored.append((hits, skill))
        scored.sort(key=lambda pair: (-pair[0], pair[1].skill_id))
        return [pair[1] for pair in scored[:max_results]]

    def format_for_prompt(self, user_text: str) -> tuple[str, list[str]]:
        """Build a concise system-prompt block from matching enabled skills."""
        matched = self.match_skills(user_text)
        if not matched:
            return "", []
        blocks = [
            "ACTIVE JARVIS SKILLS (follow these guidance rules honestly; never fabricate capabilities):"
        ]
        names: list[str] = []
        for sk in matched:
            blocks.append(f"[Skill: {sk.name}]\n{sk.instructions}")
            names.append(sk.name)
        return "\n\n".join(blocks), names
