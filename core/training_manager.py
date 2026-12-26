"""Controlled fine-tuning dataset preparation & honest eligibility checker (Stage 7).

HONEST REALITY CHECK:
- Ordinary SQLite memory & feedback do NOT modify model weights!
- Google AI Studio consumer/free-tier Gemini keys generally do NOT include free
  hosted model fine-tuning (supervised fine-tuning is primarily hosted on paid
  Google Cloud Vertex AI projects with billing, IAM & quotas).
- Therefore, this module:
    1) Builds, validates, deduplicates & secret-scrubs JSONL training/eval datasets
       strictly from user-APPROVED feedback examples.
    2) NEVER submits any paid training job automatically!
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from core.feedback import FeedbackEntry, FeedbackStore
from core.memory import contains_sensitive_secret


@dataclass(frozen=True)
class DatasetReport:
    train_path: Path
    eval_path: Path
    total_approved: int
    exported_train: int
    exported_eval: int
    skipped_duplicates: int
    skipped_secrets: int
    skipped_empty: int


def get_fine_tuning_eligibility_note() -> str:
    return (
        "Gemini Fine-Tuning Status (Honest Check):\n"
        "• Free Google AI Studio API keys par hosted supervised fine-tuning typically "
        "available nahi hai (Google ne consumer fine-tuning ko Vertex AI paid cloud par move kiya hai).\n"
        "• Local GPU na hone ke kaaran (Intel HD Graphics, 8 GB RAM) is laptop par LLM weights train "
        "karna practical nahi hai.\n"
        "• Best ₹0 Alternative (already active in JARVIS!): Persistent Approved Memory + "
        "Document Q&A Retrieval + Approved Feedback Corrections!\n"
        "• Agar future me Vertex AI / OpenAI paid account lein, to niche se clean, validated, "
        "secret-scrubbed JSONL dataset export karke use kar sakte hain."
    )


def validate_training_example(record: dict) -> bool:
    contents = record.get("contents")
    if not isinstance(contents, list) or len(contents) != 2:
        return False
    u, m = contents[0], contents[1]
    if u.get("role") != "user" or m.get("role") != "model":
        return False
    u_text = str(((u.get("parts") or [{}])[0]).get("text") or "").strip()
    m_text = str(((m.get("parts") or [{}])[0]).get("text") or "").strip()
    return bool(u_text and m_text)


def export_verified_jsonl(
    feedback_store: FeedbackStore,
    output_dir: str | Path,
    eval_ratio: float = 0.2,
) -> DatasetReport:
    """Export ONLY approved feedback corrections into validated train/eval JSONL files."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    train_path = out / "jarvis_train.jsonl"
    eval_path = out / "jarvis_eval.jsonl"

    approved: list[FeedbackEntry] = feedback_store.list_entries("approved")
    seen_q: set[str] = set()
    clean_records: list[dict] = []
    skipped_dups = 0
    skipped_secrets = 0
    skipped_empty = 0

    for entry in approved:
        q = (entry.question or "").strip()
        a = (entry.correction or (entry.answer if entry.rating == "up" else "")).strip()
        if not q or not a:
            skipped_empty += 1
            continue
        if contains_sensitive_secret(q) or contains_sensitive_secret(a):
            skipped_secrets += 1
            continue
        norm_q = " ".join(q.lower().split())
        if norm_q in seen_q:
            skipped_dups += 1
            continue
        seen_q.add(norm_q)

        rec = {
            "contents": [
                {"role": "user", "parts": [{"text": q}]},
                {"role": "model", "parts": [{"text": a}]},
            ]
        }
        if validate_training_example(rec):
            clean_records.append(rec)
        else:
            skipped_empty += 1

    # Deterministic held-out split (keep at least 1 eval record when >= 2 examples exist).
    if len(clean_records) >= 2:
        eval_count = max(1, int(round(len(clean_records) * eval_ratio)))
        eval_records = clean_records[:eval_count]
        train_records = clean_records[eval_count:]
    else:
        train_records = clean_records
        eval_records = []

    train_path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in train_records) + ("\n" if train_records else ""),
        encoding="utf-8",
    )
    eval_path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in eval_records) + ("\n" if eval_records else ""),
        encoding="utf-8",
    )

    return DatasetReport(
        train_path=train_path,
        eval_path=eval_path,
        total_approved=len(approved),
        exported_train=len(train_records),
        exported_eval=len(eval_records),
        skipped_duplicates=skipped_dups,
        skipped_secrets=skipped_secrets,
        skipped_empty=skipped_empty,
    )
