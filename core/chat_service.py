"""High-level chat orchestration service (UI-independent)."""

from __future__ import annotations

import threading
from typing import Callable, Optional

from core.auto_router import (
    build_offline_unavailable_reply,
    find_local_ollama_model,
    has_internet,
    try_offline_quick_reply,
)
from core.config import ProviderConfig
from core.database import Conversation, Database, Message
from core.feedback import FeedbackStore
from core.local_commands import LocalCommandRouter
from core.memory import MemoryStore
from core.offline_manager import OLLAMA_OPENAI_URL, detect_ollama_status
from core.provider_client import ChatResponse, ProviderError, RequestCancelledError, send_chat
from core.skill_manager import SkillManager
from core.skill_router import ActionResult, SkillRouter

SYSTEM_PROMPT = (
    "You are JARVIS, a fast, voice-first, security-conscious personal AI assistant "
    "running on the user's Windows PC. Respond naturally in the user's language "
    "(Hindi, Hinglish, or English). Keep replies concise (1 to 3 clear spoken-friendly sentences) "
    "unless the user asks for details, because your responses are read aloud. Be completely honest "
    "about what you can and cannot do. Never pretend an online model is running offline."
)

MAX_HISTORY_MESSAGES = 10


def build_title_from_text(text: str, max_len: int = 40) -> str:
    single_line = " ".join((text or "").strip().split())
    if not single_line:
        return "New Chat"
    if len(single_line) <= max_len:
        return single_line
    return single_line[: max_len - 1].rstrip() + "…"


class ChatService:
    """Connects SQLite conversation memory with the configured AI provider."""

    def __init__(
        self,
        db: Database,
        sender: Callable[..., ChatResponse] = send_chat,
        memory_store: Optional[MemoryStore] = None,
        feedback_store: Optional[FeedbackStore] = None,
        skill_manager: Optional[SkillManager] = None,
        skill_router: Optional[SkillRouter] = None,
    ) -> None:
        self.db = db
        self._sender = sender
        self.memory_store = memory_store
        self.feedback_store = feedback_store
        self.skill_manager = skill_manager
        self.skill_router = skill_router

    def route_and_run_action(
        self,
        user_text: str,
        config: Optional[ProviderConfig] = None,
        api_key: Optional[str] = None,
        offline_mode: bool = False,
        dry_run: bool = False,
        confirmed: bool = False,
        pin_verified: bool = False,
        llm_sender: Optional[Callable[..., ChatResponse]] = None,
    ) -> Optional[ActionResult]:
        """Run the integrated SkillRouter against registered JARVIS actions."""
        if self.skill_router is None:
            return None
        decision = self.skill_router.route(
            user_text,
            config=config,
            api_key=api_key,
            offline_mode=offline_mode,
            llm_sender=llm_sender,
        )
        if decision.status == "chat":
            return None
        return self.skill_router.execute(
            decision,
            dry_run=dry_run,
            confirmed=confirmed,
            pin_verified=pin_verified,
        )

    def ensure_conversation(self, conversation_id: Optional[int]) -> Conversation:
        if conversation_id is not None:
            for conv in self.db.list_conversations():
                if conv.id == conversation_id:
                    return conv
        existing = self.db.list_conversations()
        if existing:
            return existing[0]
        return self.db.create_conversation("New Chat")

    def prepare_user_turn(self, conversation_id: int, user_text: str) -> tuple[Message, list[dict[str, str]]]:
        clean = (user_text or "").strip()
        if not clean:
            raise ValueError("Khali message nahi bhej sakte.")

        existing = self.db.get_messages(conversation_id, limit=1)
        user_msg = self.db.add_message(conversation_id, role="user", content=clean)
        if not existing:
            self.db.rename_conversation(conversation_id, build_title_from_text(clean))

        history = self.db.get_messages(conversation_id, limit=MAX_HISTORY_MESSAGES)
        sys_prompt = SYSTEM_PROMPT
        if self.memory_store is not None:
            mem_ctx = self.memory_store.format_for_prompt(clean, limit=5)
            if mem_ctx:
                sys_prompt = f"{sys_prompt}\n\n{mem_ctx}"
        if self.feedback_store is not None:
            fb_ctx = self.feedback_store.format_approved_for_prompt(clean, limit=3)
            if fb_ctx:
                sys_prompt = f"{sys_prompt}\n\n{fb_ctx}"
        if self.skill_manager is not None:
            skill_ctx, _matched_names = self.skill_manager.format_for_prompt(clean)
            if skill_ctx:
                sys_prompt = f"{sys_prompt}\n\n{skill_ctx}"
        payload: list[dict[str, str]] = [{"role": "system", "content": sys_prompt}]
        for msg in history:
            if msg.role in {"user", "assistant"}:
                payload.append({"role": msg.role, "content": msg.content})
        return user_msg, payload

    def complete_assistant_turn(
        self,
        conversation_id: int,
        payload: list[dict[str, str]],
        config: ProviderConfig,
        api_key: Optional[str] = None,
        stop_event: Optional[threading.Event] = None,
        offline_mode: bool = False,
        local_router: Optional[LocalCommandRouter] = None,
        on_chunk: Optional[Callable[[str], None]] = None,
        auto_route: bool = False,
        internet_check: Callable[[], bool] = has_internet,
        ollama_model_finder: Callable[[], Optional[str]] = find_local_ollama_model,
    ) -> Message:
        last_user = next(
            (m["content"] for m in reversed(payload) if m.get("role") == "user"),
            "",
        )

        # 1. Explicit local file/system commands ALWAYS stay local (0 bytes uploaded!).
        if local_router is not None and payload:
            local_res = local_router.try_handle(last_user, offline_mode=offline_mode)
            if local_res is not None:
                if stop_event is not None and stop_event.is_set():
                    raise RequestCancelledError("Emergency Stop se local command cancel hua.")
                return self.db.add_message(
                    conversation_id=conversation_id,
                    role="assistant",
                    content=local_res.text,
                    provider="Built-in Offline Tools",
                    model=local_res.model_label,
                    mode=local_res.mode,
                )

        # 1b. Integrated local alias shortcut via SkillRouter (0 ms, works offline!).
        if self.skill_router is not None and last_user:
            alias_decision = self.skill_router.route(last_user, offline_mode=True)
            if alias_decision.status == "matched" and alias_decision.source == "alias":
                res = self.skill_router.execute(alias_decision)
                return self.db.add_message(
                    conversation_id=conversation_id,
                    role="assistant",
                    content=res.message,
                    provider="Skill Router (Alias)",
                    model=res.action_id,
                    mode="LOCAL",
                )

        # 2. Local clock / simple calculator ALWAYS runs offline (instant, 0 bytes uploaded!).
        if auto_route:
            quick = try_offline_quick_reply(last_user)
            if quick is not None and ("CALCULATOR" in quick.text or "LOCAL CLOCK" in quick.text):
                return self.db.add_message(
                    conversation_id=conversation_id,
                    role="assistant",
                    content=quick.text,
                    provider="Built-in Offline Tools",
                    model=quick.model_label,
                    mode="LOCAL",
                )

        # Helper to run local Ollama or honest offline fallback without crashing.
        def _offline_fallback() -> Message:
            local_model = ollama_model_finder()
            if local_model:
                local_cfg = ProviderConfig(
                    provider_id="ollama_local",
                    name="Ollama (Local Offline)",
                    base_url=OLLAMA_OPENAI_URL,
                    model=local_model,
                    requires_api_key=False,
                )
                kwargs = {
                    "config": local_cfg,
                    "messages": payload,
                    "api_key": None,
                    "stop_event": stop_event,
                }
                if on_chunk is not None:
                    kwargs["on_chunk"] = on_chunk
                resp = self._sender(**kwargs)
                return self.db.add_message(
                    conversation_id=conversation_id,
                    role="assistant",
                    content=resp.text,
                    provider=resp.provider,
                    model=resp.model,
                    mode="LOCAL",
                )
            fallback = build_offline_unavailable_reply(
                last_user, ollama_status=detect_ollama_status(timeout=0.8) if not offline_mode else None
            )
            return self.db.add_message(
                conversation_id=conversation_id,
                role="assistant",
                content=fallback.text,
                provider="Built-in Offline Fallback",
                model=fallback.model_label,
                mode="LOCAL",
            )

        # 3. Strict Offline Mode toggle -> NEVER touch internet!
        if offline_mode and not config.is_local:
            if auto_route:
                return _offline_fallback()
            raise ProviderError(
                "Offline Mode ON hai — online AI provider par message upload NAHI kiya gaya.\n"
                "• Offline tools use karne ke liye type karein: help, list files, search <word>, summarize <file>\n"
                "• Ya local AI model (Ollama on D:) setup karein ('⚙ Settings' -> 'Offline AI Setup (D:)').\n"
                "• Cloud AI use karne ke liye upar 'Offline Mode' button OFF karein."
            )

        # 4. Smart Auto-Routing: if no internet, seamlessly switch to offline LLM/fallback!
        if auto_route and not config.is_local and not internet_check():
            return _offline_fallback()

        # 5. Send to configured provider (with automatic offline fallback if network drops mid-call).
        try:
            if on_chunk is not None:
                response = self._sender(
                    config=config,
                    messages=payload,
                    api_key=api_key,
                    stop_event=stop_event,
                    on_chunk=on_chunk,
                )
            else:
                response = self._sender(
                    config=config,
                    messages=payload,
                    api_key=api_key,
                    stop_event=stop_event,
                )
        except ProviderError:
            if auto_route and not config.is_local and not internet_check():
                return _offline_fallback()
            raise

        if stop_event is not None and stop_event.is_set():
            raise RequestCancelledError("Emergency Stop se response save nahi kiya gaya.")
        return self.db.add_message(
            conversation_id=conversation_id,
            role="assistant",
            content=response.text,
            provider=response.provider,
            model=response.model,
            mode=response.mode,
        )
