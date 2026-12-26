"""Sync desktop skills/*/SKILL.md packs into mobile_apk/www/skills_bundle.json.

Ensures Windows JARVIS and Android JARVIS use the exact same declarative skills
without duplicating Markdown files by hand or exposing any secrets.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.skill_manager import MAX_SKILL_BYTES, _parse_skill_md  # noqa: E402

SKILLS_DIR = ROOT / "skills"
OUT_FILE = ROOT / "mobile_apk" / "www" / "skills_bundle.json"


def sync_skills() -> int:
    items: list[dict] = []
    if SKILLS_DIR.is_dir():
        for child in sorted(SKILLS_DIR.iterdir()):
            if not child.is_dir():
                continue
            skill_file = child / "SKILL.md"
            if not skill_file.is_file():
                continue
            raw = skill_file.read_bytes()[:MAX_SKILL_BYTES].decode("utf-8", errors="replace")
            parsed = _parse_skill_md(raw, child.name)
            items.append(
                {
                    "id": str(parsed["skill_id"]),
                    "name": str(parsed["name"]),
                    "version": str(parsed["version"]),
                    "publisher": str(parsed["publisher"]),
                    "description": str(parsed["description"]),
                    "triggers": list(parsed["triggers"]),
                    "instructions": str(parsed["instructions"]),
                    "builtin": bool(parsed["builtin"]),
                }
            )
    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(json.dumps({"skills": items}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"SYNCED_SKILLS: {len(items)} -> {OUT_FILE}")
    return len(items)


if __name__ == "__main__":
    sync_skills()
