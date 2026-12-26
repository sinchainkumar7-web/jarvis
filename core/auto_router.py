"""Smart Auto Online/Offline Router & Built-in Offline Chat Fallback.

HOW IT DECIDES (zero fake magic, 100% honest labels):
1. File/system/math/time/greeting tasks ALWAYS stay LOCAL (0 bytes uploaded!).
2. If user's strict Offline Mode toggle is ON -> internet is strictly BLOCKED.
3. For general chat when internet IS up -> routes to configured ONLINE AI (streaming).
4. If internet is DOWN (or drops mid-request):
   a) Auto-switches to local Ollama (127.0.0.1:11434) if running with a model.
   b) Otherwise replies honestly via built-in offline helpers (greetings, time/date,
      safe AST calculator, file commands, and clear offline status).
"""

from __future__ import annotations

import ast
import operator
import re
import socket
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from core.offline_manager import OllamaStatus, detect_ollama_status

# Short TTL cache so online checks add ~0ms delay between consecutive messages.
_NET_CACHE_LOCK = threading.Lock()
_NET_CACHE_VAL: bool = False
_NET_CACHE_TS: float = 0.0
_NET_CACHE_TTL_SEC = 10.0

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}


@dataclass(frozen=True)
class OfflineReply:
    text: str
    model_label: str = "Offline Assistant (No LLM)"


def has_internet(timeout: float = 1.0, force_refresh: bool = False) -> bool:
    """Fast TCP check to verify real internet reachability (cached 10s)."""
    global _NET_CACHE_VAL, _NET_CACHE_TS
    now = time.monotonic()
    with _NET_CACHE_LOCK:
        if not force_refresh and (now - _NET_CACHE_TS) < _NET_CACHE_TTL_SEC:
            return _NET_CACHE_VAL

    reachable = False
    for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53)):
        try:
            with socket.create_connection((host, port), timeout=timeout):
                reachable = True
                break
        except OSError:
            continue

    with _NET_CACHE_LOCK:
        _NET_CACHE_VAL = reachable
        _NET_CACHE_TS = now
    return reachable


def _safe_eval_math(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _safe_eval_math(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _safe_eval_math(node.left)
        right = _safe_eval_math(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise ValueError("Exponent too large")
        return float(_BIN_OPS[type(node.op)](left, right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return float(_UNARY_OPS[type(node.op)](_safe_eval_math(node.operand)))
    raise ValueError("Not simple arithmetic")


def try_offline_quick_reply(user_text: str) -> Optional[OfflineReply]:
    """Handle common local queries (math, time, date, greetings) with 0 internet."""
    raw = (user_text or "").strip()
    if not raw:
        return None
    lower = raw.lower().strip(" ?!.,")

    # 1. Safe offline arithmetic (e.g. "25 * 4 + 12" or "calc 50 / 2")
    math_candidate = re.sub(r"^(calc|calculate|hisab)\s+", "", lower).strip()
    if re.fullmatch(r"[\d\s+\-*/%.()]+", math_candidate) and any(op in math_candidate for op in "+-*/%"):
        try:
            tree = ast.parse(math_candidate, mode="eval")
            val = _safe_eval_math(tree)
            disp = str(int(val)) if val.is_integer() else f"{val:.6g}"
            return OfflineReply(
                text=f"[LOCAL CALCULATOR — OFFLINE]\n{math_candidate} = {disp}",
                model_label="Offline Calculator (No LLM)",
            )
        except Exception:  # noqa: BLE001
            pass

    # 2. Time / Date queries
    if any(k in lower for k in ("time kya", "what time", "kitne baje", "samay", "current time")):
        now = datetime.now()
        return OfflineReply(
            text=f"[LOCAL CLOCK — OFFLINE]\nAbhi time hua hai: {now.strftime('%I:%M %p')} ({now.strftime('%d %B %Y')})",
            model_label="Offline Clock (No LLM)",
        )
    if any(k in lower for k in ("aaj ki date", "today date", "aaj kya tarikh", "tarikh", "what date", "aaj ka din")):
        now = datetime.now()
        return OfflineReply(
            text=f"[LOCAL CLOCK — OFFLINE]\nAaj ki date: {now.strftime('%A, %d %B %Y')}",
            model_label="Offline Clock (No LLM)",
        )

    # 3. Friendly offline greetings
    if lower in {
        "hi", "hello", "hey", "namaste", "namaskar", "hii", "helo",
        "good morning", "good evening", "good night", "kaise ho", "kya haal hai",
        "namaste jarvis", "hello jarvis", "hi jarvis", "hey jarvis",
    }:
        return OfflineReply(
            text=(
                "Namaste! Main JARVIS hoon — abhi **OFFLINE** mode me chal raha hoon.\n"
                "Internet na hone par bhi main ye kaam kar sakta hoon:\n"
                "• Files: `list files`, `search <word>`, `summarize <file>`\n"
                "• Quick tools: `time kya hua`, `aaj ki date`, `25 * 4 + 12`\n"
                "• System: `status`, `audit`, `madad`\n"
                "*(Deep conversation offline karne ke liye Ollama local model D: drive par install karein.)*"
            ),
            model_label="Offline Assistant (No LLM)",
        )

    return None


def build_offline_unavailable_reply(user_text: str, ollama_status: Optional[OllamaStatus] = None) -> OfflineReply:
    """Honest, helpful reply when internet is down AND no local Ollama model is running."""
    quick = try_offline_quick_reply(user_text)
    if quick is not None:
        return quick

    status_note = ""
    if ollama_status is not None:
        status_note = f"\nLocal AI status: {ollama_status.summary}\n"

    return OfflineReply(
        text=(
            "[AUTO-ROUTED TO OFFLINE — Internet unavailable]\n"
            "Abhi internet connected nahi hai, isliye cloud AI call skip kar di gayi hai "
            "(zero crash, zero hidden upload).\n"
            f"{status_note}\n"
            "Offline me abhi ye commands use kar sakte hain:\n"
            "• `list files` / `search <word>` / `summarize <file>`\n"
            "• `time kya hua` / `aaj ki date` / `25 * 4 + 12`\n"
            "• `status` / `audit` / `madad`\n\n"
            "Full offline AI chat ke liye `⚙ Settings` → `Offline AI Setup (D:)` se chhota Ollama model (`qwen2.5:0.5b`) lagayein."
        ),
        model_label="Offline Fallback (No LLM)",
    )


def find_local_ollama_model() -> Optional[str]:
    """Return the first installed local Ollama model name if server is running."""
    status = detect_ollama_status(timeout=1.2)
    if status.server_running and status.models:
        return status.models[0].name
    return None
