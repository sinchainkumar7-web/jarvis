"""Background QThread workers so the desktop UI never freezes."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QThread, Signal

from core.chat_service import ChatService
from core.config import ProviderConfig
from core.file_manager import ReadOnlyFileManager
from core.local_commands import LocalCommandRouter
from core.offline_manager import detect_ollama_status
from core.voice_service import PushToTalkSTTService, VoiceError
from core.web_search import search_with_gemini_grounding
from core.provider_client import (
    ProviderError,
    RequestCancelledError,
    check_endpoint_reachable,
    fetch_available_models,
    send_vision_question,
    test_provider_connection,
)
from core.skill_router import SkillRouter


class ChatWorker(QThread):
    """Runs an AI provider request off the UI thread with request-ID safety & Stop."""

    chunk_received = Signal(int, str)
    succeeded = Signal(int, object)  # (request_id, core.database.Message)
    failed = Signal(int, str)
    cancelled = Signal(int, str)

    def __init__(
        self,
        service: ChatService,
        conversation_id: int,
        payload: list[dict[str, str]],
        config: ProviderConfig,
        api_key: Optional[str],
        stop_event: threading.Event,
        offline_mode: bool = False,
        local_router: Optional[LocalCommandRouter] = None,
        request_id: int = 0,
    ) -> None:
        super().__init__()
        self._service = service
        self._conversation_id = conversation_id
        self._payload = payload
        self._config = config
        self._api_key = api_key
        self._stop_event = stop_event
        self._offline_mode = offline_mode
        self._local_router = local_router
        self._request_id = request_id

    def run(self) -> None:
        rid = self._request_id
        try:
            message = self._service.complete_assistant_turn(
                conversation_id=self._conversation_id,
                payload=self._payload,
                config=self._config,
                api_key=self._api_key,
                stop_event=self._stop_event,
                offline_mode=self._offline_mode,
                local_router=self._local_router,
                on_chunk=lambda piece: self.chunk_received.emit(rid, piece),
                auto_route=True,
            )
        except RequestCancelledError as exc:
            self.cancelled.emit(rid, str(exc))
        except ProviderError as exc:
            self.failed.emit(rid, str(exc))
        except Exception as exc:  # noqa: BLE001 - safe UI boundary
            self.failed.emit(rid, f"Unexpected error: {exc.__class__.__name__}")
        else:
            self.succeeded.emit(rid, message)


class ConnectivityWorker(QThread):
    """Performs an explicit reachability check when the user asks for it."""

    finished_check = Signal(object)  # core.provider_client.ReachabilityResult

    def __init__(self, base_url: str) -> None:
        super().__init__()
        self._base_url = base_url

    def run(self) -> None:
        result = check_endpoint_reachable(self._base_url)
        self.finished_check.emit(result)


class ConnectionTestWorker(QThread):
    """Runs a minimal /chat/completions verification test off the UI thread."""

    finished_test = Signal(object)  # core.provider_client.ConnectionTestResult

    def __init__(self, config: ProviderConfig, api_key: Optional[str]) -> None:
        super().__init__()
        self._config = config
        self._api_key = api_key

    def run(self) -> None:
        result = test_provider_connection(config=self._config, api_key=self._api_key)
        self.finished_test.emit(result)


class FetchModelsWorker(QThread):
    """Fetches live model IDs from the configured provider off the UI thread."""

    succeeded = Signal(list)
    failed = Signal(str)

    def __init__(self, config: ProviderConfig, api_key: Optional[str]) -> None:
        super().__init__()
        self._config = config
        self._api_key = api_key

    def run(self) -> None:
        try:
            models = fetch_available_models(config=self._config, api_key=self._api_key)
        except ProviderError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"Unexpected error: {exc.__class__.__name__}")
        else:
            self.succeeded.emit(models)


class WebSearchWorker(QThread):
    """Runs optional Gemini Google Search grounding off the UI thread."""

    succeeded = Signal(int, object)  # (request_id, GroundedWebResult)
    failed = Signal(int, str)

    def __init__(
        self,
        query: str,
        api_key: Optional[str],
        model: str,
        offline_mode: bool,
        request_id: int,
    ) -> None:
        super().__init__()
        self._query = query
        self._api_key = api_key
        self._model = model
        self._offline_mode = offline_mode
        self._request_id = request_id

    def run(self) -> None:
        try:
            result = search_with_gemini_grounding(
                query=self._query,
                api_key=self._api_key,
                model=self._model,
                offline_mode=self._offline_mode,
            )
        except ProviderError as exc:
            self.failed.emit(self._request_id, str(exc))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(self._request_id, f"Web Search error: {exc.__class__.__name__}")
        else:
            self.succeeded.emit(self._request_id, result)


class FileSearchWorker(QThread):
    """Runs read-only local file search off the UI thread with Stop cancellation."""

    finished_search = Signal(list)  # list[core.file_manager.FileEntry]
    failed = Signal(str)

    def __init__(
        self,
        manager: ReadOnlyFileManager,
        query: str,
        search_content: bool,
        folder_filter: Optional[Path],
        stop_event: threading.Event,
    ) -> None:
        super().__init__()
        self._manager = manager
        self._query = query
        self._search_content = search_content
        self._folder_filter = folder_filter
        self._stop_event = stop_event

    def run(self) -> None:
        try:
            entries = self._manager.search_files(
                query=self._query,
                search_content=self._search_content,
                folder_filter=self._folder_filter,
                stop_event=self._stop_event,
            )
        except Exception as exc:  # noqa: BLE001 - safe UI boundary
            self.failed.emit(str(exc))
        else:
            self.finished_search.emit(entries)


class OllamaDetectWorker(QThread):
    """Checks local Ollama installation & downloaded models off the UI thread."""

    finished_detect = Signal(object)  # core.offline_manager.OllamaStatus

    def run(self) -> None:
        status = detect_ollama_status()
        self.finished_detect.emit(status)


class VisionWorker(QThread):
    """Analyzes a single user-captured JPEG snapshot off the GUI thread."""

    succeeded = Signal(int, object)  # (request_id, ChatResponse)
    failed = Signal(int, str)
    cancelled = Signal(int, str)

    def __init__(
        self,
        config: ProviderConfig,
        image_jpeg: bytes,
        prompt: str,
        api_key: Optional[str],
        stop_event: threading.Event,
        request_id: int = 0,
    ) -> None:
        super().__init__()
        self._config = config
        self._image_jpeg = image_jpeg
        self._prompt = prompt
        self._api_key = api_key
        self._stop_event = stop_event
        self._request_id = request_id

    def run(self) -> None:
        rid = self._request_id
        try:
            resp = send_vision_question(
                config=self._config,
                image_jpeg_bytes=self._image_jpeg,
                prompt=self._prompt,
                api_key=self._api_key,
                stop_event=self._stop_event,
            )
        except RequestCancelledError as exc:
            self.cancelled.emit(rid, str(exc))
        except ProviderError as exc:
            self.failed.emit(rid, str(exc))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(rid, f"Camera error: {exc.__class__.__name__}")
        else:
            self.succeeded.emit(rid, resp)


class SkillRouteWorker(QThread):
    """Maps natural-language requests to registered SkillRouter actions off UI thread."""

    routed = Signal(int, object, str, int, object, object)  # (rid, RouteDecision, raw_text, conv_id, payload, cfg)

    def __init__(
        self,
        router: SkillRouter,
        user_text: str,
        config: ProviderConfig,
        api_key: Optional[str],
        offline_mode: bool,
        request_id: int,
        conv_id: int,
        payload: list[dict[str, str]],
    ) -> None:
        super().__init__()
        self._router = router
        self._user_text = user_text
        self._config = config
        self._api_key = api_key
        self._offline_mode = offline_mode
        self._request_id = request_id
        self._conv_id = conv_id
        self._payload = payload

    def run(self) -> None:
        decision = self._router.route(
            self._user_text,
            config=self._config,
            api_key=self._api_key,
            offline_mode=self._offline_mode,
        )
        self.routed.emit(
            self._request_id,
            decision,
            self._user_text,
            self._conv_id,
            self._payload,
            self._config,
        )


class SkillExecuteWorker(QThread):
    """Executes an already-validated/confirmed SkillRouter action off the GUI thread."""

    finished_exec = Signal(int, int, object)  # (request_id, conv_id, ActionResult)

    def __init__(
        self,
        router: SkillRouter,
        decision,
        confirmed: bool,
        pin_verified: bool,
        audit,
        request_id: int,
        conv_id: int,
    ) -> None:
        super().__init__()
        self._router = router
        self._decision = decision
        self._confirmed = confirmed
        self._pin_verified = pin_verified
        self._audit = audit
        self._request_id = request_id
        self._conv_id = conv_id

    def run(self) -> None:
        result = self._router.execute(
            self._decision,
            confirmed=self._confirmed,
            pin_verified=self._pin_verified,
            audit=self._audit,
        )
        self.finished_exec.emit(self._request_id, self._conv_id, result)


class PushToTalkWorker(QThread):
    """Runs explicit user-triggered Push-to-Talk microphone recognition.

    Stays active while voice arrives; emits timed_out after 30s of silence with no speech.
    """

    level_changed = Signal(float)
    partial_text = Signal(str)
    idle_seconds_changed = Signal(int)
    recognized = Signal(str)
    timed_out = Signal()
    failed = Signal(str)

    def __init__(
        self,
        stt: PushToTalkSTTService,
        stop_event: threading.Event,
        mic_enabled: bool = True,
        idle_timeout_seconds: float = 30.0,
    ) -> None:
        super().__init__()
        self._stt = stt
        self._stop_event = stop_event
        self._mic_enabled = mic_enabled
        self._idle_timeout_seconds = idle_timeout_seconds

    def run(self) -> None:
        did_timeout = False

        def _mark_timeout() -> None:
            nonlocal did_timeout
            did_timeout = True

        try:
            text = self._stt.listen_once(
                stop_event=self._stop_event,
                idle_timeout_seconds=self._idle_timeout_seconds,
                on_level=self.level_changed.emit,
                on_partial=self.partial_text.emit,
                on_idle_remaining=self.idle_seconds_changed.emit,
                on_silence_timeout=_mark_timeout,
                mic_enabled=self._mic_enabled,
            )
        except VoiceError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"Voice error: {exc.__class__.__name__}")
        else:
            if did_timeout and not text:
                self.timed_out.emit()
            else:
                self.recognized.emit(text)
