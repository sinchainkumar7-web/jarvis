"""Main PySide6 window for JARVIS (Milestone 2).

Includes:
- Conversation sidebar backed by local SQLite
- Configurable OpenAI-compatible provider panel
- Windows Credential Manager API-key storage (via security.secret_store)
- Endpoint reachability check AND real minimal connection test
- Honest ONLINE / LOCAL / OFFLINE status badge
- Always-visible Emergency Stop button
- Clean dark JARVIS-inspired chat panel
"""

from __future__ import annotations

import html
import os
import threading
from datetime import datetime
from typing import Optional

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QCloseEvent, QKeyEvent
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from pathlib import Path
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.chat_service import ChatService
from core.config import (
    PRESET_BY_ID,
    PRESET_PROVIDERS,
    ProviderConfig,
    detect_is_local,
    get_default_provider_config,
)
from core.database import Database, Message
from core.document_search import DocumentIndex
from core.feedback import FeedbackError, FeedbackStore
from core.file_manager import ReadOnlyFileManager
from core.file_ops import SafeFileOperations
from core.lip_sync import build_text_lip_sync_envelope
from core.local_commands import LocalCommandRouter, is_vault_unlock_command
from core.memory import MemoryStore
from core.offline_manager import (
    OFFLINE_CAPABILITIES,
    OLLAMA_OPENAI_URL,
    ONLINE_ONLY_FEATURES,
    RECOMMENDED_MODEL_SPECS,
    OllamaStatus,
    get_d_drive_setup_instructions,
    verify_offline_readiness,
)
from core.paths import get_app_root
from core.plugin_manager import PluginManager
from core.provider_client import ConnectionTestResult, ReachabilityResult
from core.skill_manager import SkillManager
from core.skill_router import build_default_skill_router
from core.tts_adapter import NaturalTTSAdapter, VoiceSettings
from core.voice_service import LocalTTSService, PushToTalkSTTService
from security.audit_log import AuditLogger
from security.auth_manager import AuthManager
from security.file_guard import FileGuard
from security.secret_store import SecretStore, SecretStoreError
from ui.avatar_home import AvatarHomeStage
from ui.avatar_widget import TalkingAvatarWidget
from ui.feedback_panel import FeedbackPanel
from ui.files_panel import FilesPanel, SecurityLogsPanel, prompt_auth_if_pin_set
from ui.hud_artwork import (
    BlueprintArmorBustWidget,
    MiniRadarDialWidget,
    SegmentedGaugeDialWidget,
)
from ui.memory_panel import MemoryPanel
from ui.plugins_panel import PluginsPanel
from ui.skills_panel import SkillsPanel
from ui.voice_hud import VoiceCommandCenter, _get_disk_free_gb, _get_real_ram_percent
from ui.voice_settings_panel import VoiceSettingsPanel
from ui.widgets import ArcReactorWidget, TypingIndicatorWidget, animate_fade_in
from ui.workers import (
    ChatWorker,
    ConnectionTestWorker,
    ConnectivityWorker,
    FetchModelsWorker,
    OllamaDetectWorker,
    PushToTalkWorker,
    SkillExecuteWorker,
    SkillRouteWorker,
    VisionWorker,
    WebSearchWorker,
)

SETTING_PROVIDER_ID = "provider_id"
SETTING_BASE_URL = "provider_base_url"
SETTING_MODEL = "provider_model"
SETTING_OFFLINE_MODE = "offline_mode"
SETTING_VOICE_ENABLED = "voice_tts_enabled"
SETTING_AUTO_CONFIRM_SAFE = "auto_confirm_safe_actions"

# Explicit low-risk allowlisted actions that can skip the confirmation popup when enabled.
# PIN_REQUIRED actions and destructive file operations ALWAYS keep confirmation/PIN!
_AUTO_CONFIRM_SAFE_ACTION_IDS = frozenset(
    {
        "apps.open",
        "browser.open_url",
        "browser.youtube_play",
        "browser.google_search",
        "windows.focus_window",
        "input.type_text",
    }
)


class ChatInputBox(QTextEdit):
    """Multi-line input box where Enter sends and Shift+Enter adds a newline."""

    send_requested = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            event.accept()
            self.send_requested.emit()
            return
        super().keyPressEvent(event)


class MainWindow(QMainWindow):
    _tts_state_signal = Signal(bool)
    _play_mp3_signal = Signal(str, float)
    _stop_mp3_signal = Signal()

    def __init__(
        self,
        db: Database,
        secret_store: Optional[SecretStore] = None,
        file_manager: Optional[ReadOnlyFileManager] = None,
        audit_logger: Optional[AuditLogger] = None,
        file_ops: Optional[SafeFileOperations] = None,
        tts_service: Optional[LocalTTSService] = None,
        stt_service: Optional[PushToTalkSTTService] = None,
        auth_manager: Optional[AuthManager] = None,
        plugin_manager: Optional[PluginManager] = None,
    ) -> None:
        super().__init__()
        self.db = db
        self.secret_store = secret_store or SecretStore()
        self.audit_logger = audit_logger or AuditLogger(db.db_path)
        self.auth_manager = auth_manager or AuthManager(self.db, self.secret_store, self.audit_logger)
        guard = file_manager.guard if file_manager is not None else FileGuard(db)
        self.file_manager = file_manager or ReadOnlyFileManager(guard, self.audit_logger)
        self.file_ops = file_ops or SafeFileOperations(guard, self.audit_logger, db_path=db.db_path)
        default_plugins_dir = get_app_root() / "plugins"
        self.plugin_manager = plugin_manager or PluginManager(
            default_plugins_dir, self.db, self.audit_logger, file_guard=guard
        )
        self.local_router = LocalCommandRouter(self.file_manager, self.audit_logger)
        self.memory_store = MemoryStore(db.db_path)
        self.feedback_store = FeedbackStore(db.db_path)
        self.doc_index = DocumentIndex(guard, self.audit_logger, db_path=db.db_path)
        self.skill_manager = SkillManager(
            get_app_root() / "skills", self.db, self.audit_logger
        )
        self.skill_router = build_default_skill_router(
            db=self.db,
            file_manager=self.file_manager,
            audit_logger=self.audit_logger,
            memory_store=self.memory_store,
        )
        self.chat_service = ChatService(
            db,
            memory_store=self.memory_store,
            feedback_store=self.feedback_store,
            skill_manager=self.skill_manager,
            skill_router=self.skill_router,
        )
        self.current_conversation_id: Optional[int] = None
        self._stop_event = threading.Event()
        self._ptt_stop_event = threading.Event()
        self._chat_worker: Optional[ChatWorker] = None
        self._check_worker: Optional[ConnectivityWorker] = None
        self._conn_test_worker: Optional[ConnectionTestWorker] = None
        self._fetch_models_worker: Optional[FetchModelsWorker] = None
        self._ollama_worker: Optional[OllamaDetectWorker] = None
        self._ptt_worker: Optional[PushToTalkWorker] = None
        self._vision_worker: Optional[VisionWorker] = None
        self._route_worker: Optional[SkillRouteWorker] = None
        self._exec_worker: Optional[SkillExecuteWorker] = None
        self._offline_mode = self.db.get_setting(SETTING_OFFLINE_MODE, "0") == "1"
        self._auto_confirm_safe = self.db.get_setting(SETTING_AUTO_CONFIRM_SAFE, "1") == "1"
        self._web_search_enabled = False
        self._web_worker: Optional[WebSearchWorker] = None
        self._voice_enabled = True  # Always speak replies aloud (even when typed!)
        self._admin_unlocked = False  # Settings, Files, Memory, Logs, Feedback stay HIDDEN until PIN verified!
        self._tts_state_signal.connect(self._on_tts_speaking_changed)
        self._play_mp3_signal.connect(self._on_play_mp3)
        self._stop_mp3_signal.connect(self._on_stop_mp3)
        self._audio_output = QAudioOutput(self)
        self._media_player = QMediaPlayer(self)
        self._media_player.setAudioOutput(self._audio_output)
        self._media_player.mediaStatusChanged.connect(self._on_media_status_changed)
        self._voice_settings = self._load_voice_settings()
        self.tts_service = tts_service or NaturalTTSAdapter(
            settings=self._voice_settings,
            on_speaking_changed=self._tts_state_signal.emit,
            on_play_file=self._play_mp3_signal.emit,
            on_stop_audio=self._stop_mp3_signal.emit,
        )
        self.tts_service.set_muted(False)
        self.stt_service = stt_service or PushToTalkSTTService()
        self._typing_container: Optional[QWidget] = None
        self._streaming_container: Optional[QWidget] = None
        self._streaming_label: Optional[QLabel] = None
        self._streaming_text: str = ""
        self._welcome_orb: Optional[ArcReactorWidget] = None
        self._welcome_bust: Optional[BlueprintArmorBustWidget] = None
        self._welcome_gauge: Optional[SegmentedGaugeDialWidget] = None
        self._welcome_clock_lbl: Optional[QLabel] = None
        self._welcome_date_lbl: Optional[QLabel] = None
        self._welcome_day_lbl: Optional[QLabel] = None
        self._welcome_month_lbl: Optional[QLabel] = None
        self._welcome_stats_lbl: Optional[QLabel] = None
        self._welcome_hud_timer = QTimer(self)
        self._welcome_hud_timer.setInterval(2000)
        self._welcome_hud_timer.timeout.connect(self._refresh_welcome_hud_telemetry)
        self._settings_anim: Optional[QPropertyAnimation] = None
        self._is_busy = False
        self._active_request_id = 0
        self._retiring_workers: list[ChatWorker] = []
        self._request_watchdog = QTimer(self)
        self._request_watchdog.setSingleShot(True)
        self._request_watchdog.setInterval(22000)  # Hard 22s ceiling: infinite loading impossible!
        self._request_watchdog.timeout.connect(self._on_request_watchdog_timeout)

        self.setWindowTitle("JARVIS — Personal Voice AI Assistant")
        self.resize(1100, 720)
        self.setMinimumSize(880, 600)

        self._build_ui()
        self._load_saved_provider_settings()
        self._refresh_key_status()
        self._refresh_conversations(select_latest=True)
        self._apply_admin_lock_ui()
        self._switch_page(7)  # Start on clean centered speaking 2D Avatar screen!
        self._update_status_badge_from_config()

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        main_layout = QHBoxLayout(root)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # ---- Left Sidebar ----
        self.sidebar_widget = QWidget()
        sidebar = self.sidebar_widget
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(250)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(14, 16, 14, 14)
        side_layout.setSpacing(10)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        self.core_orb = ArcReactorWidget(size=54)
        brand_row.addWidget(self.core_orb)

        brand_text_col = QVBoxLayout()
        brand_text_col.setSpacing(2)
        brand = QLabel("J.A.R.V.I.S.")
        brand.setObjectName("brandTitle")
        brand_sub = QLabel("v1.0 · Secure Local & Cloud")
        brand_sub.setObjectName("brandSub")
        brand_text_col.addWidget(brand)
        brand_text_col.addWidget(brand_sub)
        brand_text_col.addStretch()
        brand_row.addLayout(brand_text_col, stretch=1)
        side_layout.addLayout(brand_row)

        # Navigation tabs (ONLY visible after user says/types "mere information do" + enters correct PIN!)
        self.nav_home_btn = QPushButton("▸  AVATAR HOME")
        self.nav_home_btn.setProperty("navBtn", True)
        self.nav_home_btn.setCheckable(True)
        self.nav_home_btn.setChecked(True)
        self.nav_home_btn.clicked.connect(lambda: self._switch_page(7))
        side_layout.addWidget(self.nav_home_btn)

        self.nav_chat_btn = QPushButton("▸  CHAT HISTORY")
        self.nav_chat_btn.setProperty("navBtn", True)
        self.nav_chat_btn.setCheckable(True)
        self.nav_chat_btn.clicked.connect(lambda: self._switch_page(0))
        self.nav_chat_btn.setVisible(False)
        side_layout.addWidget(self.nav_chat_btn)

        self.nav_files_btn = QPushButton("▸  FILES & OPS")
        self.nav_files_btn.setProperty("navBtn", True)
        self.nav_files_btn.setCheckable(True)
        self.nav_files_btn.clicked.connect(lambda: self._switch_page(1))
        side_layout.addWidget(self.nav_files_btn)

        self.nav_logs_btn = QPushButton("▸  SECURITY LOGS")
        self.nav_logs_btn.setProperty("navBtn", True)
        self.nav_logs_btn.setCheckable(True)
        self.nav_logs_btn.clicked.connect(lambda: self._switch_page(2))
        side_layout.addWidget(self.nav_logs_btn)

        self.nav_plugins_btn = QPushButton("▸  EXTENSIONS")
        self.nav_plugins_btn.setProperty("navBtn", True)
        self.nav_plugins_btn.setCheckable(True)
        self.nav_plugins_btn.clicked.connect(lambda: self._switch_page(4))
        side_layout.addWidget(self.nav_plugins_btn)

        self.nav_skills_btn = QPushButton("▸  SKILLS")
        self.nav_skills_btn.setProperty("navBtn", True)
        self.nav_skills_btn.setCheckable(True)
        self.nav_skills_btn.clicked.connect(lambda: self._switch_page(8))
        side_layout.addWidget(self.nav_skills_btn)

        self.nav_voice_cfg_btn = QPushButton("▸  VOICE")
        self.nav_voice_cfg_btn.setProperty("navBtn", True)
        self.nav_voice_cfg_btn.setCheckable(True)
        self.nav_voice_cfg_btn.clicked.connect(lambda: self._switch_page(9))
        side_layout.addWidget(self.nav_voice_cfg_btn)

        self.nav_memory_btn = QPushButton("▸  MEMORY VAULT")
        self.nav_memory_btn.setProperty("navBtn", True)
        self.nav_memory_btn.setCheckable(True)
        self.nav_memory_btn.clicked.connect(lambda: self._switch_page(5))
        side_layout.addWidget(self.nav_memory_btn)

        self.nav_feedback_btn = QPushButton("▸  FEEDBACK")
        self.nav_feedback_btn.setProperty("navBtn", True)
        self.nav_feedback_btn.setCheckable(True)
        self.nav_feedback_btn.clicked.connect(lambda: self._switch_page(6))
        side_layout.addWidget(self.nav_feedback_btn)

        new_chat_btn = QPushButton("+  New Chat")
        new_chat_btn.setObjectName("primaryBtn")
        new_chat_btn.clicked.connect(self._on_new_chat)
        side_layout.addWidget(new_chat_btn)

        history_header = QHBoxLayout()
        hist_lbl = QLabel("CONVERSATIONS")
        hist_lbl.setObjectName("sectionLabel")
        delete_btn = QPushButton("Delete")
        delete_btn.setObjectName("dangerIconBtn")
        delete_btn.setToolTip("Delete selected conversation")
        delete_btn.clicked.connect(self._on_delete_conversation)
        history_header.addWidget(hist_lbl)
        history_header.addStretch()
        history_header.addWidget(delete_btn)
        side_layout.addLayout(history_header)

        self.conv_list = QListWidget()
        self.conv_list.currentItemChanged.connect(self._on_conversation_selected)
        side_layout.addWidget(self.conv_list, stretch=1)

        roadmap_lbl = QLabel("UPCOMING MILESTONES")
        roadmap_lbl.setObjectName("sectionLabel")
        side_layout.addWidget(roadmap_lbl)

        roadmap_box = QLabel(
            "ALL 10 MILESTONES DONE\n"
            "• Chat, Vault & Safe Files\n"
            "• Offline Mode & Commands\n"
            "• Voice HUD & 2D Avatar\n"
            "• PIN Auth & Audit Logs\n"
            "• Sandboxed Plugins\n"
            "• Launcher, Docs & Recovery"
        )
        roadmap_box.setObjectName("roadmapBox")
        roadmap_box.setWordWrap(True)
        side_layout.addWidget(roadmap_box)

        main_layout.addWidget(sidebar)

        # ---- Right Workspace Area ----
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        # Top Bar
        self.top_bar_widget = QWidget()
        top_bar = self.top_bar_widget
        top_bar.setObjectName("topBar")
        top_layout = QHBoxLayout(top_bar)
        top_layout.setContentsMargins(16, 10, 16, 10)
        top_layout.setSpacing(10)

        self.chat_title_lbl = QLabel("J.A.R.V.I.S.")
        self.chat_title_lbl.setObjectName("chatTitle")
        top_layout.addWidget(self.chat_title_lbl, stretch=1)

        self.status_badge = QLabel("OFFLINE")
        self.status_badge.setObjectName("statusBadge")
        self.status_badge.setProperty("state", "offline")
        top_layout.addWidget(self.status_badge)

        self.offline_toggle_btn = QPushButton("Offline Mode")
        self.offline_toggle_btn.setCheckable(True)
        self.offline_toggle_btn.setChecked(self._offline_mode)
        self.offline_toggle_btn.setToolTip(
            "ON: Blocks ALL internet AI calls (0 bytes uploaded). Uses local tools & local Ollama only."
        )
        self.offline_toggle_btn.toggled.connect(self._on_toggle_offline_mode)
        top_layout.addWidget(self.offline_toggle_btn)

        self.web_search_btn = QPushButton("Web Search")
        self.web_search_btn.setCheckable(True)
        self.web_search_btn.setChecked(False)
        self.web_search_btn.setToolTip(
            "Optional Google Search grounding via Gemini (OFF by default; blocked in Offline Mode)"
        )
        self.web_search_btn.toggled.connect(self._on_toggle_web_search)
        top_layout.addWidget(self.web_search_btn)

        self.voice_toggle_btn = QPushButton("Voice ON" if self._voice_enabled else "Muted")
        self.voice_toggle_btn.setCheckable(True)
        self.voice_toggle_btn.setChecked(self._voice_enabled)
        self.voice_toggle_btn.setToolTip("Toggle offline Windows Text-to-Speech replies")
        self.voice_toggle_btn.toggled.connect(self._on_toggle_voice)
        top_layout.addWidget(self.voice_toggle_btn)

        self.settings_toggle_btn = QPushButton("⚙ Settings")
        self.settings_toggle_btn.setToolTip("Open AI key & advanced connection settings")
        self.settings_toggle_btn.setCheckable(True)
        self.settings_toggle_btn.setChecked(False)
        self.settings_toggle_btn.toggled.connect(self._on_toggle_settings)
        top_layout.addWidget(self.settings_toggle_btn)

        self.lock_vault_btn = QPushButton("Lock & Hide")
        self.lock_vault_btn.setObjectName("amberBtn")
        self.lock_vault_btn.setToolTip("Lock and hide all private tabs & settings")
        self.lock_vault_btn.clicked.connect(lambda: self._set_admin_unlocked(False))
        top_layout.addWidget(self.lock_vault_btn)

        self.stop_btn = QPushButton("STOP")
        self.stop_btn.setObjectName("stopBtn")
        self.stop_btn.setToolTip("Emergency Stop — cancel active AI request immediately")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._on_emergency_stop)
        top_layout.addWidget(self.stop_btn)

        right_layout.addWidget(top_bar)

        # Collapsible Settings Panel (HIDDEN by default so normal users see a clean JARVIS UI!)
        self.settings_panel = QWidget()
        self.settings_panel.setObjectName("settingsPanel")
        settings_outer = QVBoxLayout(self.settings_panel)
        settings_outer.setContentsMargins(16, 12, 16, 12)
        settings_outer.setSpacing(8)

        settings_header = QLabel("AI CONNECTION SETTINGS (ADVANCED)")
        settings_header.setObjectName("settingsTitle")
        settings_outer.addWidget(settings_header)

        form = QFormLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(6)

        self.provider_combo = QComboBox()
        for preset in PRESET_PROVIDERS:
            self.provider_combo.addItem(preset.name, preset.provider_id)
        self.provider_combo.currentIndexChanged.connect(self._on_preset_changed)
        form.addRow("AI Provider:", self.provider_combo)

        self.base_url_edit = QLineEdit()
        self.base_url_edit.setPlaceholderText("e.g. https://openrouter.ai/api/v1")
        self.base_url_edit.textChanged.connect(self._update_status_badge_from_config)
        form.addRow("Base URL:", self.base_url_edit)

        model_row = QHBoxLayout()
        self.model_edit = QLineEdit()
        self.model_edit.setPlaceholderText("e.g. google/gemma-4-26b-a4b-it:free")
        model_row.addWidget(self.model_edit, stretch=1)
        self.fetch_models_btn = QPushButton("Fetch Models")
        self.fetch_models_btn.setToolTip("Load live model IDs straight from your configured provider")
        self.fetch_models_btn.clicked.connect(self._on_fetch_models)
        model_row.addWidget(self.fetch_models_btn)
        form.addRow("Model Name:", model_row)

        key_row = QHBoxLayout()
        self.api_key_edit = QLineEdit()
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_edit.setPlaceholderText(
            "Enter API key to save securely in Windows Credential Manager"
        )
        key_row.addWidget(self.api_key_edit, stretch=1)

        self.save_key_btn = QPushButton("Save Key")
        self.save_key_btn.setObjectName("primaryBtn")
        self.save_key_btn.clicked.connect(self._on_save_api_key)
        key_row.addWidget(self.save_key_btn)

        self.remove_key_btn = QPushButton("Remove Key")
        self.remove_key_btn.setObjectName("dangerIconBtn")
        self.remove_key_btn.clicked.connect(self._on_remove_api_key)
        key_row.addWidget(self.remove_key_btn)

        form.addRow("API Key Vault:", key_row)

        settings_outer.addLayout(form)

        self.security_note_lbl = QLabel("Checking Windows Credential Manager...")
        self.security_note_lbl.setObjectName("warningNote")
        self.security_note_lbl.setWordWrap(True)
        settings_outer.addWidget(self.security_note_lbl)

        actions_row = QHBoxLayout()
        self.offline_info_btn = QPushButton("Offline AI Setup (D:)")
        self.offline_info_btn.clicked.connect(self._on_check_local_ollama)
        actions_row.addWidget(self.offline_info_btn)

        actions_row.addStretch()

        self.check_btn = QPushButton("Check Endpoint")
        self.check_btn.clicked.connect(self._on_check_endpoint)
        actions_row.addWidget(self.check_btn)

        self.test_conn_btn = QPushButton("Test Connection")
        self.test_conn_btn.clicked.connect(self._on_test_connection)
        actions_row.addWidget(self.test_conn_btn)

        self.save_settings_btn = QPushButton("Save Settings")
        self.save_settings_btn.setObjectName("primaryBtn")
        self.save_settings_btn.clicked.connect(self._on_save_provider_settings)
        actions_row.addWidget(self.save_settings_btn)

        self.auto_confirm_chk = QCheckBox(
            "Skip confirmation popup for safe actions (YouTube, Google, allowlisted apps, focus & typing)"
        )
        self.auto_confirm_chk.setChecked(self._auto_confirm_safe)
        self.auto_confirm_chk.setStyleSheet("color: #cbd5e1; font-size: 11px;")
        self.auto_confirm_chk.toggled.connect(self._on_toggle_auto_confirm_safe)
        settings_outer.addWidget(self.auto_confirm_chk)

        settings_outer.addLayout(actions_row)
        self.settings_panel.setMaximumHeight(16777215)
        self.settings_panel.setVisible(False)
        right_layout.addWidget(self.settings_panel)

        # Stacked Main Content Pages: 0=Chat, 1=Files (Read-Only), 2=Security Logs
        self.page_stack = QStackedWidget()

        chat_page = QWidget()
        chat_page_layout = QVBoxLayout(chat_page)
        chat_page_layout.setContentsMargins(0, 0, 0, 0)
        chat_page_layout.setSpacing(0)

        # Compact collapsible 2D Talking Avatar strip (auto-appears while speaking; hideable anytime!)
        self.chat_avatar_strip = QFrame()
        self.chat_avatar_strip.setStyleSheet(
            "background-color: #0b0e13; border-bottom: 1px solid #2b3542;"
        )
        av_lay = QHBoxLayout(self.chat_avatar_strip)
        av_lay.setContentsMargins(16, 8, 16, 8)
        av_lay.setSpacing(14)
        self.chat_avatar = TalkingAvatarWidget(size=96)
        self.chat_avatar.setFixedSize(96, 96)
        av_lay.addWidget(self.chat_avatar)
        av_info = QVBoxLayout()
        av_title = QLabel("J.A.R.V.I.S. · FICTIONAL 2D HOLOGRAPHIC AVATAR")
        av_title.setStyleSheet("color: #22f5b4; font-size: 11px; font-weight: 800; letter-spacing: 1px;")
        av_sub = QLabel("Offline lip-sync active while speaking. Click Hide to minimize.")
        av_sub.setStyleSheet("color: #7dd3fc; font-size: 11px;")
        av_info.addWidget(av_title)
        av_info.addWidget(av_sub)
        av_info.addStretch()
        av_lay.addLayout(av_info, stretch=1)
        self.hide_avatar_btn = QPushButton("Hide Avatar")
        self.hide_avatar_btn.clicked.connect(lambda: self.chat_avatar_strip.setVisible(False))
        av_lay.addWidget(self.hide_avatar_btn)
        self.chat_avatar_strip.setVisible(False)
        chat_page_layout.addWidget(self.chat_avatar_strip)

        # Scrollable Chat Area
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_content = QWidget()
        self.scroll_content.setObjectName("chatScrollContent")
        self.chat_layout = QVBoxLayout(self.scroll_content)
        self.chat_layout.setContentsMargins(20, 16, 20, 16)
        self.chat_layout.setSpacing(10)
        self.chat_layout.addStretch()
        self.scroll_area.setWidget(self.scroll_content)
        chat_page_layout.addWidget(self.scroll_area, stretch=1)

        # Composer Bar
        composer = QWidget()
        composer.setObjectName("composerBar")
        comp_layout = QHBoxLayout(composer)
        comp_layout.setContentsMargins(16, 12, 16, 12)
        comp_layout.setSpacing(10)

        self.ptt_btn = QPushButton("Speak")
        self.ptt_btn.setToolTip(
            "Push-to-Talk (offline Vosk). Click to listen, click again to stop. Text is NEVER auto-sent."
        )
        self.ptt_btn.setCheckable(True)
        self.ptt_btn.setFixedSize(82, 62)
        self.ptt_btn.clicked.connect(self._on_toggle_ptt)
        comp_layout.addWidget(self.ptt_btn)

        self.input_box = ChatInputBox()
        self.input_box.setPlaceholderText(
            "Hindi, Hinglish ya English me message likhein... (Enter = Send, Shift+Enter = New line)"
        )
        self.input_box.setFixedHeight(62)
        self.input_box.send_requested.connect(self._on_send_message)
        comp_layout.addWidget(self.input_box, stretch=1)

        self.send_btn = QPushButton("Send")
        self.send_btn.setObjectName("primaryBtn")
        self.send_btn.setFixedSize(96, 62)
        self.send_btn.clicked.connect(self._on_send_message)
        comp_layout.addWidget(self.send_btn)

        chat_page_layout.addWidget(composer)
        self.page_stack.addWidget(chat_page)

        # Page 1: File Manager & Confirmed Safe Operations
        self.files_panel = FilesPanel(
            self.file_manager,
            file_ops=self.file_ops,
            auth_manager=self.auth_manager,
            doc_index=self.doc_index,
        )
        self.files_panel.status_changed.connect(self._set_badge)
        self.page_stack.addWidget(self.files_panel)

        # Page 2: Security Audit Logs & Auth Controls
        self.logs_panel = SecurityLogsPanel(
            self.audit_logger,
            auth_manager=self.auth_manager,
            file_manager=self.file_manager,
        )
        self.page_stack.addWidget(self.logs_panel)
        self.files_panel.audit_changed.connect(self.logs_panel.refresh)

        # Page 3: Full-screen Immersive Voice Command Center HUD (replaces Chat on 'Speak')
        self.voice_hud = VoiceCommandCenter()
        self.voice_hud.back_to_chat_requested.connect(self._exit_voice_hud)
        self.voice_hud.toggle_mic_requested.connect(self._toggle_mic_inside_hud)
        self.voice_hud.send_transcript_requested.connect(self._send_text_message)
        self.voice_hud.emergency_stop_requested.connect(self._on_emergency_stop)
        self.page_stack.addWidget(self.voice_hud)

        # Page 4: Extensions & Sandboxed Plugins Manager
        self.plugins_panel = PluginsPanel(self.plugin_manager, auth_manager=self.auth_manager)
        self.plugins_panel.audit_changed.connect(self.logs_panel.refresh)
        self.page_stack.addWidget(self.plugins_panel)

        # Page 5: Persistent Personal Memory Manager
        self.memory_panel = MemoryPanel(self.memory_store)
        self.memory_panel.audit_changed.connect(self.logs_panel.refresh)
        self.page_stack.addWidget(self.memory_panel)

        # Page 6: Feedback & Controlled Learning Queue
        self.feedback_panel = FeedbackPanel(self.feedback_store)
        self.page_stack.addWidget(self.feedback_panel)

        # Page 7: DEFAULT CLEAN HOME — Centered Speaking 2D Avatar (NO clutter!)
        self.avatar_home = AvatarHomeStage()
        self.avatar_home.send_command_requested.connect(self._send_text_message)
        self.avatar_home.toggle_mic_requested.connect(self._on_home_toggle_mic)
        self.avatar_home.snapshot_requested.connect(self._on_camera_snapshot)
        self.page_stack.addWidget(self.avatar_home)

        # Page 8: Declarative Skill System Manager (SKILL.md)
        self.skills_panel = SkillsPanel(self.skill_manager)
        self.skills_panel.audit_changed.connect(self.logs_panel.refresh)
        self.page_stack.addWidget(self.skills_panel)

        # Page 9: Natural Female Voice Settings (Hindi & English)
        self.voice_settings_panel = VoiceSettingsPanel(self._voice_settings)
        self.voice_settings_panel.settings_saved.connect(self._on_save_voice_settings)
        self.voice_settings_panel.preview_requested.connect(self._on_preview_voice)
        self.voice_settings_panel.stop_requested.connect(self.tts_service.stop)
        self.page_stack.addWidget(self.voice_settings_panel)

        right_layout.addWidget(self.page_stack, stretch=1)
        main_layout.addWidget(right, stretch=1)

    def _apply_admin_lock_ui(self) -> None:
        """Show ONLY clean centered 2D Avatar unless PIN-verified Admin Vault is unlocked."""
        unlocked = self._admin_unlocked
        self.sidebar_widget.setVisible(unlocked)
        self.offline_toggle_btn.setVisible(unlocked)
        self.web_search_btn.setVisible(unlocked)
        self.voice_toggle_btn.setVisible(unlocked)
        self.settings_toggle_btn.setVisible(unlocked)
        self.lock_vault_btn.setVisible(unlocked)
        if not unlocked:
            self.settings_panel.setVisible(False)
            self.settings_toggle_btn.setChecked(False)

    def _set_admin_unlocked(self, unlocked: bool) -> None:
        self._admin_unlocked = bool(unlocked)
        self._apply_admin_lock_ui()
        if unlocked:
            self.chat_title_lbl.setText("J.A.R.V.I.S.  ·  ADMIN VAULT UNLOCKED")
            msg = "Access granted. Aapke Files, Memory, Feedback, Security Logs aur Settings unlock ho gaye hain."
            self.avatar_home.set_caption(msg)
            self._switch_page(1)  # Open Files/Info view right away!
            self._speak_now(msg)
        else:
            self.chat_title_lbl.setText("J.A.R.V.I.S.")
            self._switch_page(7)
            msg = "Admin vault lock ho gaya. Sab private options hide kar diye gaye hain."
            self.avatar_home.set_caption(msg)
            self._speak_now(msg)

    def _prompt_unlock_admin_vault(self) -> None:
        """Ask for PIN (or set up a new PIN on first use) before showing hidden tabs."""
        if not self.auth_manager.has_pin():
            new_pin, ok = QInputDialog.getText(
                self,
                "Set Secret PIN",
                "Pehli baar setup: Apna 4 se 10 digits ka secret PIN banayein\n"
                "(Ye PIN aapke Windows Credential Manager me hashed store hoga):",
                QLineEdit.EchoMode.Password,
            )
            if not ok or not new_pin.strip():
                msg = "PIN setup cancel ho gaya. Private options locked hi rahenge."
                self.avatar_home.set_caption(msg)
                self._speak_now(msg)
                return
            try:
                self.auth_manager.set_pin(new_pin.strip())
            except Exception as exc:  # noqa: BLE001
                msg = f"PIN set nahi ho paaya: {exc}"
                self.avatar_home.set_caption(msg)
                self._speak_now(msg)
                return
            self._set_admin_unlocked(True)
            return

        rem = self.auth_manager.remaining_lockout_seconds()
        if rem > 0:
            msg = f"Bahut zyada galat PIN attempts. {rem} seconds baad try karein."
            self.avatar_home.set_caption(msg)
            self._speak_now(msg)
            return

        pin, ok = QInputDialog.getText(
            self,
            "JARVIS Security PIN",
            "Apni private information aur settings dekhne ke liye PIN daalein:",
            QLineEdit.EchoMode.Password,
        )
        if not ok or not pin:
            msg = "PIN cancel kiya gaya. Private information locked hai."
            self.avatar_home.set_caption(msg)
            self._speak_now(msg)
            return

        if self.auth_manager.verify_pin(pin.strip(), "ADMIN_VAULT_UNLOCK"):
            self._set_admin_unlocked(True)
        else:
            msg = "Galat PIN. Access denied."
            self.avatar_home.set_caption(msg)
            self.avatar_home.set_voice_state("error", "ACCESS DENIED")
            self._set_badge("error", "ACCESS DENIED")
            self._speak_now(msg)

    def _speak_now(self, text: str) -> None:
        clean = (text or "").strip()
        if not clean:
            return
        env = build_text_lip_sync_envelope(clean)
        self.avatar_home.set_lip_sync_envelope(env)
        self.chat_avatar.set_lip_sync_envelope(env)
        self.voice_hud.set_lip_sync_envelope(env)
        self.tts_service.speak(clean)

    def _load_voice_settings(self) -> VoiceSettings:
        try:
            rate = int(self.db.get_setting("tts_rate_pct", "0"))
        except ValueError:
            rate = 0
        try:
            vol = int(self.db.get_setting("tts_volume_pct", "95"))
        except ValueError:
            vol = 95
        return VoiceSettings(
            engine_mode=self.db.get_setting("tts_engine_mode", "auto") or "auto",
            hindi_voice=self.db.get_setting("tts_hindi_voice", "hi-IN-SwaraNeural") or "hi-IN-SwaraNeural",
            english_voice=self.db.get_setting("tts_english_voice", "en-IN-NeerjaNeural") or "en-IN-NeerjaNeural",
            rate_percent=max(-30, min(40, rate)),
            volume_percent=max(0, min(100, vol)),
        )

    def _on_save_voice_settings(self, settings: VoiceSettings) -> None:
        self._voice_settings = settings
        self.db.set_setting("tts_engine_mode", settings.engine_mode)
        self.db.set_setting("tts_hindi_voice", settings.hindi_voice)
        self.db.set_setting("tts_english_voice", settings.english_voice)
        self.db.set_setting("tts_rate_pct", str(settings.rate_percent))
        self.db.set_setting("tts_volume_pct", str(settings.volume_percent))
        if hasattr(self.tts_service, "update_settings"):
            self.tts_service.update_settings(settings)
        self._append_system_notice("Voice settings save ho gayi!")

    def _on_preview_voice(self, sample_text: str, voice_id: str) -> None:
        if hasattr(self.tts_service, "update_settings"):
            self.tts_service.update_settings(self.voice_settings_panel.current_settings())
        env = build_text_lip_sync_envelope(sample_text)
        self.avatar_home.set_lip_sync_envelope(env)
        if isinstance(self.tts_service, NaturalTTSAdapter):
            self.tts_service.speak(sample_text, force_voice_id=voice_id)
        else:
            self.tts_service.speak(sample_text)

    def _on_play_mp3(self, mp3_path: str, volume: float) -> None:
        try:
            self._audio_output.setVolume(max(0.0, min(1.0, volume)))
            self._media_player.setSource(QUrl.fromLocalFile(mp3_path))
            self._media_player.play()
        except Exception:  # noqa: BLE001
            if isinstance(self.tts_service, NaturalTTSAdapter):
                self.tts_service.notify_playback_finished()

    def _on_stop_mp3(self) -> None:
        try:
            self._media_player.stop()
        except Exception:  # noqa: BLE001
            pass

    def _on_media_status_changed(self, status) -> None:
        if status in (
            QMediaPlayer.MediaStatus.EndOfMedia,
            QMediaPlayer.MediaStatus.InvalidMedia,
        ):
            if isinstance(self.tts_service, NaturalTTSAdapter):
                self.tts_service.notify_playback_finished()

    def _on_home_toggle_mic(self, listening: bool) -> None:
        if not listening:
            self._ptt_stop_event.set()
            self.avatar_home.set_voice_state("idle")
            return
        self._start_ptt_session(stay_on_home=True)

    def _on_camera_snapshot(self, jpeg_bytes: bytes, question: str) -> None:
        if self._is_busy:
            return
        if self._offline_mode:
            msg = "Offline Mode ON hai — camera photo online AI par nahi bheji gayi."
            self.avatar_home.set_caption(msg)
            self._speak_now(msg)
            return
        cfg = self._current_provider_config()
        api_key = self._resolve_active_api_key(cfg.provider_id)
        if not api_key and not cfg.is_local:
            msg = "Photo analyze karne ke liye online API key set nahi hai. 'mere information do' bolkar Settings check karein."
            self.avatar_home.set_caption(msg)
            self._speak_now(msg)
            return
        prompt = question or "Is photo me kya dikh raha hai? Short aur clear Hinglish me 1-3 sentences me batayein."
        self._active_request_id += 1
        rid = self._active_request_id
        self._stop_event = threading.Event()
        self._set_busy(True)
        self._request_watchdog.start(22000)
        self.avatar_home.set_caption("Camera snapshot dekh raha hoon...")
        worker = VisionWorker(
            config=cfg,
            image_jpeg=jpeg_bytes,
            prompt=prompt,
            api_key=api_key,
            stop_event=self._stop_event,
            request_id=rid,
        )
        self._vision_worker = worker
        worker.succeeded.connect(self._on_vision_succeeded)
        worker.failed.connect(self._on_chat_failed)
        worker.cancelled.connect(self._on_chat_cancelled)
        worker.start()

    def _on_vision_succeeded(self, request_id: int, resp) -> None:
        if request_id != self._active_request_id:
            return
        self._request_watchdog.stop()
        self._set_busy(False)
        self._set_badge("online", "VISION · OK")
        self.avatar_home.set_caption(resp.text)
        self._speak_now(resp.text)

    def _switch_page(self, index: int) -> None:
        # Block access to private tabs while vault is locked!
        if not self._admin_unlocked and index in {1, 2, 4, 5, 6, 8, 9}:
            self._prompt_unlock_admin_vault()
            return
        is_voice_hud = index == 3
        self.sidebar_widget.setVisible((not is_voice_hud) and self._admin_unlocked)
        self.top_bar_widget.setVisible(not is_voice_hud)
        if is_voice_hud:
            self.settings_panel.setVisible(False)
            self.settings_toggle_btn.setChecked(False)
            self._sync_voice_hud_context()
        self.page_stack.setCurrentIndex(index)
        self.nav_home_btn.setChecked(index == 7)
        self.nav_chat_btn.setChecked(index == 0)
        self.nav_files_btn.setChecked(index == 1)
        self.nav_logs_btn.setChecked(index == 2)
        self.nav_plugins_btn.setChecked(index == 4)
        self.nav_skills_btn.setChecked(index == 8)
        self.nav_voice_cfg_btn.setChecked(index == 9)
        self.nav_memory_btn.setChecked(index == 5)
        self.nav_feedback_btn.setChecked(index == 6)
        if index == 7:
            self.chat_title_lbl.setText("J.A.R.V.I.S." if not self._admin_unlocked else "J.A.R.V.I.S. · AVATAR HOME")
            self._update_status_badge_from_config()
        elif index == 0:
            item = self.conv_list.currentItem()
            self.chat_title_lbl.setText(item.text() if item else "Chat History")
            self._update_status_badge_from_config()
        elif index == 1:
            self.chat_title_lbl.setText("Files & Confirmed Actions")
            self._set_badge("local", "LOCAL · SAFE OPS")
        elif index == 2:
            self.chat_title_lbl.setText("Security Audit Logs")
            self.logs_panel.refresh()
            self._set_badge("online", "AUDIT ACTIVE")
        elif index == 4:
            self.chat_title_lbl.setText("Extensions & Plugins")
            self.plugins_panel.refresh()
            self._set_badge("local", "PLUGINS · SANDBOXED")
        elif index == 8:
            self.chat_title_lbl.setText("JARVIS Skill System")
            self.skills_panel.refresh()
            self._set_badge("online", "SKILLS · ACTIVE")
        elif index == 9:
            self.chat_title_lbl.setText("Voice Settings (Hindi & English)")
            self._set_badge("local", "TTS · FEMALE NEURAL")
        elif index == 5:
            self.chat_title_lbl.setText("Persistent Memory")
            self.memory_panel.refresh()
            self._set_badge("local", "MEMORY · LOCAL")
        elif index == 6:
            self.chat_title_lbl.setText("Feedback & Corrections")
            self.feedback_panel.refresh()
            self._set_badge("local", "REVIEW QUEUE")

    def _sync_voice_hud_context(self) -> None:
        cfg = self._current_provider_config()
        approved = len(self.file_manager.guard.list_approved_folders())
        blocked = sum(1 for e in self.audit_logger.list_recent(limit=100) if e.status == "BLOCKED")
        mode_lbl = "OFFLINE SAFE" if self._offline_mode else cfg.mode_label
        self.voice_hud.set_context_info(
            mode_text=mode_lbl,
            model_text=cfg.model or "(none)",
            approved_folders=approved,
            blocked_events=blocked,
            voice_enabled=self._voice_enabled,
        )

    # ---------- Provider Settings ----------

    def _load_saved_provider_settings(self) -> None:
        default_cfg = get_default_provider_config()
        saved_id = self.db.get_setting(SETTING_PROVIDER_ID, default_cfg.provider_id)
        saved_url = self.db.get_setting(SETTING_BASE_URL, default_cfg.base_url)
        saved_model = self.db.get_setting(SETTING_MODEL, default_cfg.model)

        self.provider_combo.blockSignals(True)
        index = self.provider_combo.findData(saved_id)
        self.provider_combo.setCurrentIndex(index if index >= 0 else 0)
        self.provider_combo.blockSignals(False)

        self.base_url_edit.setText(saved_url)
        self.model_edit.setText(saved_model)

    def _on_toggle_settings(self, visible: bool) -> None:
        if self._settings_anim is not None:
            self._settings_anim.stop()

        target_height = max(self.settings_panel.sizeHint().height(), 180)
        current_height = self.settings_panel.height() if self.settings_panel.isVisible() else 0

        if visible:
            self.settings_panel.setVisible(True)
            self.settings_panel.setMaximumHeight(current_height)
            start_h, end_h = current_height, target_height
        else:
            self.settings_panel.setMaximumHeight(current_height)
            start_h, end_h = current_height, 0

        anim = QPropertyAnimation(self.settings_panel, b"maximumHeight", self)
        anim.setDuration(240)
        anim.setStartValue(start_h)
        anim.setEndValue(end_h)
        anim.setEasingCurve(QEasingCurve.Type.InOutCubic)

        def _after() -> None:
            if visible:
                self.settings_panel.setMaximumHeight(16777215)
            else:
                self.settings_panel.setVisible(False)
                self.settings_panel.setMaximumHeight(16777215)

        anim.finished.connect(_after)
        self._settings_anim = anim
        anim.start()

    def _current_provider_config(self) -> ProviderConfig:
        provider_id = str(self.provider_combo.currentData())
        preset = PRESET_BY_ID.get(provider_id)
        base_url = self.base_url_edit.text().strip()
        is_local = detect_is_local(base_url)
        return ProviderConfig(
            provider_id=provider_id,
            name=preset.name if preset else provider_id,
            base_url=base_url,
            model=self.model_edit.text().strip(),
            requires_api_key=False if is_local else (preset.requires_api_key if preset else True),
        )

    def _on_preset_changed(self, _index: int) -> None:
        provider_id = str(self.provider_combo.currentData())
        preset = PRESET_BY_ID.get(provider_id)
        if not preset:
            return
        if provider_id != "custom":
            self.base_url_edit.setText(preset.base_url)
            self.model_edit.setText(preset.default_model)
        self.api_key_edit.clear()
        self._refresh_key_status()
        self._update_status_badge_from_config()

    def _resolve_active_api_key(self, provider_id: str) -> Optional[str]:
        """Prefer typed key, then Windows Credential Manager, then GEMINI_API_KEY env fallback."""
        typed = self.api_key_edit.text().strip()
        if typed:
            return typed
        try:
            saved = self.secret_store.get_api_key(provider_id)
            if saved:
                return saved
        except SecretStoreError:
            pass
        if provider_id == "gemini":
            env_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
            if env_key:
                return env_key
        return None

    def _refresh_key_status(self) -> None:
        cfg = self._current_provider_config()
        is_local_no_key = cfg.is_local and not cfg.requires_api_key
        self.api_key_edit.setEnabled(not is_local_no_key)
        self.save_key_btn.setEnabled(not is_local_no_key)
        if is_local_no_key:
            self.api_key_edit.clear()
            self.api_key_edit.setPlaceholderText("Not required for local Ollama inference")
            self.security_note_lbl.setText(
                "Local server selected — API key ki zaroorat nahi hai! "
                "Recommended for 8 GB RAM: qwen2.5:0.5b (~400 MB) on D:\\JARVIS_Models\\ollama. "
                "Cloud features (Vision, Web Search) remain optional."
            )
            self.security_note_lbl.setStyleSheet("color: #38d6ff; font-size: 11px;")
            self.remove_key_btn.setEnabled(False)
            return
        self.api_key_edit.setPlaceholderText(
            "Enter API key to save securely in Windows Credential Manager"
        )
        try:
            backend = self.secret_store.backend_name()
            preview = self.secret_store.get_masked_preview(cfg.provider_id)
        except SecretStoreError as exc:
            self.security_note_lbl.setText(f"Vault warning: {exc}")
            self.security_note_lbl.setStyleSheet("color: #fca5a5; font-size: 11px;")
            self.remove_key_btn.setEnabled(False)
            return

        if preview:
            self.security_note_lbl.setText(
                f"Key safely saved in {backend} ({preview}). SQLite me store nahi hai."
            )
            self.security_note_lbl.setStyleSheet("color: #34d399; font-size: 11px;")
            self.remove_key_btn.setEnabled(True)
        else:
            self.security_note_lbl.setText(
                f"No API key saved for '{cfg.name}'. Key daalkar 'Save Key' karein ({backend})."
            )
            self.security_note_lbl.setStyleSheet("color: #fbbf24; font-size: 11px;")
            self.remove_key_btn.setEnabled(False)

    def _on_save_api_key(self) -> None:
        cfg = self._current_provider_config()
        raw_key = self.api_key_edit.text().strip()
        if not raw_key:
            self._append_system_notice("Pehle API Key box me key paste karein, phir 'Save Key' dabayein.")
            return
        try:
            masked = self.secret_store.save_api_key(cfg.provider_id, raw_key)
            backend = self.secret_store.backend_name()
        except SecretStoreError as exc:
            self._append_system_notice(str(exc))
            return
        finally:
            # Always clear the textbox immediately so secrets don't stay visible/resident.
            self.api_key_edit.clear()

        self._refresh_key_status()
        self._append_system_notice(
            f"API key safely saved in {backend} for '{cfg.name}' ({masked}). "
            "Ab 'Test Connection' dabakar verify karein."
        )

    def _on_remove_api_key(self) -> None:
        cfg = self._current_provider_config()
        answer = QMessageBox.question(
            self,
            "Remove Saved API Key",
            f"Kya aap '{cfg.name}' ki saved API key Windows Credential Manager se delete karna chahte hain?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if not prompt_auth_if_pin_set(self, self.auth_manager, "REMOVE_API_KEY"):
            self.logs_panel.refresh()
            return
        try:
            removed = self.secret_store.delete_api_key(cfg.provider_id)
        except SecretStoreError as exc:
            self._append_system_notice(str(exc))
            return
        self._refresh_key_status()
        if removed:
            self._append_system_notice(f"Saved API key for '{cfg.name}' delete kar di gayi.")
        else:
            self._append_system_notice(f"'{cfg.name}' ke liye koi saved key nahi thi.")

    def _on_save_provider_settings(self) -> None:
        cfg = self._current_provider_config()
        # Only non-secret fields are ever saved to SQLite.
        self.db.set_setting(SETTING_PROVIDER_ID, cfg.provider_id)
        self.db.set_setting(SETTING_BASE_URL, cfg.base_url)
        self.db.set_setting(SETTING_MODEL, cfg.model)
        self._refresh_key_status()
        self._set_badge(
            "local" if cfg.is_local else "online",
            f"SAVED · {cfg.mode_label}",
        )
        self._append_system_notice(
            f"Provider settings save ho gayi ({cfg.name}, {cfg.mode_label}). "
            "API key alag se Windows Credential Manager me save hoti hai."
        )

    def _on_test_connection(self) -> None:
        if self._conn_test_worker is not None and self._conn_test_worker.isRunning():
            return
        cfg = self._current_provider_config()
        api_key = self._resolve_active_api_key(cfg.provider_id)
        self.test_conn_btn.setEnabled(False)
        self._set_badge("busy", "TESTING...")
        self._conn_test_worker = ConnectionTestWorker(cfg, api_key)
        self._conn_test_worker.finished_test.connect(self._on_test_connection_done)
        self._conn_test_worker.start()

    def _on_fetch_models(self) -> None:
        if self._fetch_models_worker is not None and self._fetch_models_worker.isRunning():
            return
        cfg = self._current_provider_config()
        api_key = self._resolve_active_api_key(cfg.provider_id)
        self.fetch_models_btn.setEnabled(False)
        self._set_badge("busy", "FETCHING MODELS...")
        self._fetch_models_worker = FetchModelsWorker(cfg, api_key)
        self._fetch_models_worker.succeeded.connect(self._on_fetch_models_ok)
        self._fetch_models_worker.failed.connect(self._on_fetch_models_failed)
        self._fetch_models_worker.start()

    def _on_fetch_models_ok(self, models: list[str]) -> None:
        self.fetch_models_btn.setEnabled(True)
        self._update_status_badge_from_config()
        chosen, ok = QInputDialog.getItem(
            self,
            "Select Live Model",
            f"Found {len(models)} live model(s) — choose one:",
            models,
            0,
            False,
        )
        if ok and chosen:
            self.model_edit.setText(chosen)
            self._on_save_provider_settings()
            self._append_system_notice(f"Model updated to '{chosen}' & saved! Ab 'Test Connection' dabayein.")

    def _on_fetch_models_failed(self, err: str) -> None:
        self.fetch_models_btn.setEnabled(True)
        self._set_badge("error", "FETCH ERROR")
        self._append_system_notice(f"Fetch Models error: {err}")

    def _on_test_connection_done(self, result: ConnectionTestResult) -> None:
        self.test_conn_btn.setEnabled(True)
        if result.ok:
            state = "local" if result.is_local else "online"
            mode_lbl = "LOCAL" if result.is_local else "ONLINE"
            self._set_badge(state, f"VERIFIED · {mode_lbl}")
        elif result.status == "OFFLINE":
            self._set_badge("offline", "OFFLINE")
        elif result.status == "RATE_LIMITED":
            self._set_badge("busy", "RATE LIMITED")
        else:
            self._set_badge("error", result.status.replace("_", " "))
        self._append_system_notice(result.summary)

    def _on_check_endpoint(self) -> None:
        if self._check_worker is not None and self._check_worker.isRunning():
            return
        url = self.base_url_edit.text().strip()
        self.check_btn.setEnabled(False)
        self._set_badge("busy", "CHECKING...")
        self._check_worker = ConnectivityWorker(url)
        self._check_worker.finished_check.connect(self._on_check_done)
        self._check_worker.start()

    def _on_check_done(self, result: ReachabilityResult) -> None:
        self.check_btn.setEnabled(True)
        if result.reachable:
            state = "local" if result.is_local else "online"
            label = "LOCAL READY" if result.is_local else "ONLINE REACHABLE"
        else:
            state = "offline"
            label = "OFFLINE / UNREACHABLE"
        self._set_badge(state, label)
        self._append_system_notice(result.summary)

    def _set_badge(self, state: str, text: str) -> None:
        self.status_badge.setText(text)
        self.status_badge.setProperty("state", state)
        self.status_badge.style().unpolish(self.status_badge)
        self.status_badge.style().polish(self.status_badge)
        # Sync the animated core orbs & armor bust reactor with real assistant status!
        self.core_orb.set_state(state)
        if self._welcome_orb is not None:
            self._welcome_orb.set_state(state)
        if self._welcome_bust is not None:
            self._welcome_bust.set_state(state)

    def _on_toggle_auto_confirm_safe(self, enabled: bool) -> None:
        self._auto_confirm_safe = bool(enabled)
        self.db.set_setting(SETTING_AUTO_CONFIRM_SAFE, "1" if self._auto_confirm_safe else "0")

    def _on_toggle_offline_mode(self, enabled: bool) -> None:
        self._offline_mode = bool(enabled)
        self.db.set_setting(SETTING_OFFLINE_MODE, "1" if self._offline_mode else "0")
        self._update_status_badge_from_config()
        if self._offline_mode:
            self._append_system_notice(
                "Offline Mode ON — saari online/cloud AI calls strictly BLOCKED hain (0 bytes upload). "
                "Local commands try karein: help, list files, search <word>, summarize <file>."
            )
        else:
            self._append_system_notice(
                "Offline Mode OFF — configured online AI provider aur local tools dono available hain."
            )

    def _on_check_local_ollama(self) -> None:
        if self._ollama_worker is not None and self._ollama_worker.isRunning():
            return
        self.offline_info_btn.setEnabled(False)
        self._set_badge("busy", "SCANNING LOCAL...")
        self._ollama_worker = OllamaDetectWorker()
        self._ollama_worker.finished_detect.connect(self._on_ollama_detected)
        self._ollama_worker.start()

    def _on_ollama_detected(self, status: OllamaStatus) -> None:
        self.offline_info_btn.setEnabled(True)
        self._update_status_badge_from_config()

        available_txt = "\n".join(f"  ✓ {item}" for item in OFFLINE_CAPABILITIES)
        unavailable_txt = "\n".join(f"  ✕ {item}" for item in ONLINE_ONLY_FEATURES)
        spec_lines = "\n".join(
            f"  • {s.name} ({s.download_size}, min {s.min_free_ram_gb:.1f} GB free RAM / {s.min_disk_gb:.1f} GB disk) — {s.notes}"
            for s in RECOMMENDED_MODEL_SPECS
        )
        vosk_ok = bool(self.stt_service.resolve_model_dir())
        report = verify_offline_readiness(status, vosk_ready=vosk_ok, tts_ready=True, db_ready=True)
        comp_txt = "\n".join(
            f"  {'[PASS]' if ok else '[NOT READY]'} {name}" for name, ok in report.components.items()
        )

        if status.models:
            model_lines = "\n".join(f"  • {m.name} ({m.size_mb} MB)" for m in status.models)
            first_model = status.models[0].name
            answer = QMessageBox.question(
                self,
                "Local Offline AI Ready",
                f"{status.summary}\n\n"
                f"Offline Readiness Check:\n{comp_txt}\n\n"
                f"Detected Local Models:\n{model_lines}\n\n"
                f"Kya aap '{first_model}' ({OLLAMA_OPENAI_URL}) par switch karna chahte hain?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer == QMessageBox.StandardButton.Yes:
                idx = self.provider_combo.findData("ollama_local")
                if idx >= 0:
                    self.provider_combo.setCurrentIndex(idx)
                self.base_url_edit.setText(OLLAMA_OPENAI_URL)
                self.model_edit.setText(first_model)
                self._on_save_provider_settings()
            return

        QMessageBox.information(
            self,
            "Offline AI Setup Guide (D: Drive)",
            f"Status: {status.summary}\n\n"
            f"Honest Offline Readiness:\n{comp_txt}\n"
            f"  → {report.summary}\n\n"
            f"Recommended Models (NO auto-download — explicit approval only):\n{spec_lines}\n\n"
            f"Available Offline RIGHT NOW:\n{available_txt}\n\n"
            f"Cloud-Optional / Online Only:\n{unavailable_txt}\n\n"
            f"Manual Setup (D: drive keeps C: free):\n{get_d_drive_setup_instructions()}",
        )

    def _update_status_badge_from_config(self) -> None:
        if self._is_busy:
            return
        if self._offline_mode:
            self._set_badge("local", "OFFLINE MODE · SAFE")
            return
        url = self.base_url_edit.text().strip()
        if not url:
            self._set_badge("offline", "NOT CONFIGURED")
        elif detect_is_local(url):
            self._set_badge("local", "LOCAL MODE (CHECK)")
        else:
            self._set_badge("online", "ONLINE MODE (CHECK)")

    # ---------- Conversation Management ----------

    def _refresh_conversations(self, select_id: Optional[int] = None, select_latest: bool = False) -> None:
        convs = self.db.list_conversations()
        if not convs:
            created = self.db.create_conversation("New Chat")
            convs = [created]

        target_id = select_id
        if target_id is None and select_latest:
            target_id = convs[0].id
        if target_id is None:
            target_id = self.current_conversation_id

        self.conv_list.blockSignals(True)
        self.conv_list.clear()
        selected_row = 0
        for row, conv in enumerate(convs):
            item = QListWidgetItem(conv.title)
            item.setData(Qt.ItemDataRole.UserRole, conv.id)
            self.conv_list.addItem(item)
            if conv.id == target_id:
                selected_row = row
        self.conv_list.setCurrentRow(selected_row)
        self.conv_list.blockSignals(False)

        chosen = self.conv_list.item(selected_row)
        if chosen is not None:
            self.current_conversation_id = int(chosen.data(Qt.ItemDataRole.UserRole))
            self.chat_title_lbl.setText(chosen.text())
            self._render_messages(self.current_conversation_id)

    def _on_new_chat(self) -> None:
        if self._is_busy:
            self._on_emergency_stop()
        conv = self.db.create_conversation("New Chat")
        self._refresh_conversations(select_id=conv.id)
        self._switch_page(0)
        self.input_box.setFocus()

    def _on_conversation_selected(self, current: Optional[QListWidgetItem], _previous: Optional[QListWidgetItem]) -> None:
        if current is None:
            return
        if self._is_busy:
            self._on_emergency_stop()
        conv_id = int(current.data(Qt.ItemDataRole.UserRole))
        self.current_conversation_id = conv_id
        self.chat_title_lbl.setText(current.text())
        self._render_messages(conv_id)
        if self.page_stack.currentIndex() != 0:
            self._switch_page(0)

    def _on_delete_conversation(self) -> None:
        if self.current_conversation_id is None:
            return
        answer = QMessageBox.question(
            self,
            "Delete Conversation",
            "Kya aap is chat history ko permanently delete karna chahte hain?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self._is_busy:
            self._on_emergency_stop()
        self.db.delete_conversation(self.current_conversation_id)
        self.current_conversation_id = None
        self._refresh_conversations(select_latest=True)

    # ---------- Chat Rendering ----------

    def _clear_chat_widgets(self) -> None:
        self._typing_container = None
        self._streaming_container = None
        self._streaming_label = None
        self._streaming_text = ""
        self._welcome_orb = None
        self._welcome_bust = None
        self._welcome_gauge = None
        self._welcome_clock_lbl = None
        self._welcome_date_lbl = None
        self._welcome_day_lbl = None
        self._welcome_month_lbl = None
        self._welcome_stats_lbl = None
        if self._welcome_hud_timer.isActive():
            self._welcome_hud_timer.stop()
        while self.chat_layout.count() > 1:
            item = self.chat_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _on_stream_chunk(self, request_id: int, chunk: str) -> None:
        if request_id != self._active_request_id or not chunk:
            return
        # Reset watchdog while tokens are actively streaming in.
        if self._request_watchdog.isActive():
            self._request_watchdog.start(25000)
        if self._streaming_container is None:
            self._hide_typing_indicator()
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            bubble = QFrame()
            bubble.setObjectName("assistantBubble")
            bubble.setMaximumWidth(660)
            bubble.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
            b_layout = QVBoxLayout(bubble)
            b_layout.setContentsMargins(12, 8, 12, 8)
            b_layout.setSpacing(4)
            meta = QLabel("JARVIS · STREAMING...")
            meta.setObjectName("bubbleMeta")
            text_lbl = QLabel("")
            text_lbl.setObjectName("bubbleText")
            text_lbl.setTextFormat(Qt.TextFormat.RichText)
            text_lbl.setWordWrap(True)
            text_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            b_layout.addWidget(meta)
            b_layout.addWidget(text_lbl)
            row.addWidget(bubble)
            row.addStretch()
            container = QWidget()
            container.setLayout(row)
            self._streaming_container = container
            self._streaming_label = text_lbl
            self._streaming_text = ""
            self.chat_layout.insertWidget(self.chat_layout.count() - 1, container)

        self._streaming_text += chunk
        if self._streaming_label is not None:
            self._streaming_label.setText(html.escape(self._streaming_text).replace("\n", "<br>"))
        self.avatar_home.set_caption(self._streaming_text)
        if self.page_stack.currentIndex() == 3:
            self.voice_hud.set_last_reply(self._streaming_text)
        self._scroll_to_bottom()

    def _clear_streaming_bubble(self) -> None:
        if self._streaming_container is not None:
            container = self._streaming_container
            self._streaming_container = None
            self._streaming_label = None
            self._streaming_text = ""
            self.chat_layout.removeWidget(container)
            container.deleteLater()

    def _show_typing_indicator(self) -> None:
        if self._typing_container is not None:
            return
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        indicator = TypingIndicatorWidget("JARVIS is thinking")
        row.addWidget(indicator)
        row.addStretch()
        container = QWidget()
        container.setLayout(row)
        self._typing_container = container
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, container)
        animate_fade_in(container, duration_ms=180)
        self._scroll_to_bottom()

    def _hide_typing_indicator(self) -> None:
        if self._typing_container is None:
            return
        container = self._typing_container
        self._typing_container = None
        self.chat_layout.removeWidget(container)
        container.deleteLater()

    def _render_messages(self, conversation_id: int) -> None:
        self._clear_chat_widgets()
        messages = self.db.get_messages(conversation_id)
        if not messages:
            self._append_welcome_card()
            return
        for msg in messages:
            self._append_message_bubble(msg)
        self._scroll_to_bottom()

    def _append_welcome_card(self) -> None:
        """Build the tactical gunmetal + amber + ice-cyan Rainmeter-style HUD stage."""
        card = QFrame()
        card.setObjectName("welcomeCard")
        outer = QVBoxLayout(card)
        outer.setContentsMargins(6, 4, 6, 4)
        outer.setSpacing(10)

        # ---- Top Telemetry Header Strip ----
        header = QFrame()
        header.setObjectName("hudHeaderBar")
        h_lay = QHBoxLayout(header)
        h_lay.setContentsMargins(14, 7, 12, 7)
        h_lay.setSpacing(12)

        left_meta = QVBoxLayout()
        left_meta.setSpacing(1)
        sec_lbl = QLabel("SECURE COMMAND DECK")
        sec_lbl.setObjectName("hudSectionTitle")
        self._welcome_date_lbl = QLabel("-- --- ----")
        self._welcome_date_lbl.setObjectName("hudClockMeta")
        left_meta.addWidget(sec_lbl)
        left_meta.addWidget(self._welcome_date_lbl)
        h_lay.addLayout(left_meta)

        h_lay.addStretch()

        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        hud_title = QLabel("J.A.R.V.I.S.")
        hud_title.setObjectName("hudTitle")
        hud_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hud_sub = QLabel("What Can I Do For You, Sir?")
        hud_sub.setObjectName("hudSubtitle")
        hud_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_col.addWidget(hud_title)
        title_col.addWidget(hud_sub)
        h_lay.addLayout(title_col)

        h_lay.addStretch()

        # Amber right-corner giant Day badge (classic Rainmeter layout)
        date_badge = QFrame()
        date_badge.setObjectName("hudDateBadge")
        db_lay = QVBoxLayout(date_badge)
        db_lay.setContentsMargins(8, 2, 8, 2)
        db_lay.setSpacing(0)
        self._welcome_day_lbl = QLabel("--")
        self._welcome_day_lbl.setObjectName("hudDayBig")
        self._welcome_day_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._welcome_month_lbl = QLabel("---")
        self._welcome_month_lbl.setObjectName("hudMonthSmall")
        self._welcome_month_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        db_lay.addWidget(self._welcome_day_lbl)
        db_lay.addWidget(self._welcome_month_lbl)
        h_lay.addWidget(date_badge)

        outer.addWidget(header)

        # ---- 3-Column Tactical HUD Stage ----
        stage = QHBoxLayout()
        stage.setSpacing(12)

        # LEFT WING: Radar schematic + Quick Nav + Thick Segmented JARVIS Ring + Live Clock
        left_wing = QVBoxLayout()
        left_wing.setSpacing(10)

        radar_panel = QFrame()
        radar_panel.setObjectName("hudPanel")
        rp_lay = QHBoxLayout(radar_panel)
        rp_lay.setContentsMargins(10, 8, 10, 8)
        rp_lay.setSpacing(10)
        radar_dial = MiniRadarDialWidget(size=84)
        rp_lay.addWidget(radar_dial)

        quick_col = QVBoxLayout()
        quick_col.setSpacing(4)
        q_title = QLabel("MODULES")
        q_title.setObjectName("hudSectionTitle")
        quick_col.addWidget(q_title)
        for btn_lbl, page_idx in (("Files", 1), ("Memory", 5), ("Plugins", 4), ("Logs", 2)):
            qb = QPushButton(btn_lbl)
            qb.setObjectName("hudQuickBtn")
            qb.clicked.connect(lambda _=False, idx=page_idx: self._switch_page(idx))
            quick_col.addWidget(qb)
        rp_lay.addLayout(quick_col, stretch=1)
        left_wing.addWidget(radar_panel)

        orb_panel = QFrame()
        orb_panel.setObjectName("hudPanel")
        op_lay = QVBoxLayout(orb_panel)
        op_lay.setContentsMargins(10, 10, 10, 8)
        op_lay.setSpacing(4)
        orb = ArcReactorWidget(size=148, show_label=True, label_text="JARVIS")
        orb.set_state(self.core_orb.current_state())
        self._welcome_orb = orb
        op_lay.addWidget(orb, alignment=Qt.AlignmentFlag.AlignCenter)

        self._welcome_clock_lbl = QLabel("--:--:--")
        self._welcome_clock_lbl.setObjectName("hudClockBig")
        self._welcome_clock_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        op_lay.addWidget(self._welcome_clock_lbl)
        left_wing.addWidget(orb_panel, stretch=1)

        left_wrap = QWidget()
        left_wrap.setFixedWidth(238)
        left_wrap.setLayout(left_wing)
        stage.addWidget(left_wrap)

        # CENTERPIECE: Original Fictional Cyber-Armor Blueprint Bust + Live Chest Reactor
        center_panel = QFrame()
        center_panel.setObjectName("hudPanel")
        cp_lay = QVBoxLayout(center_panel)
        cp_lay.setContentsMargins(8, 8, 8, 8)
        cp_lay.setSpacing(4)

        bust = BlueprintArmorBustWidget()
        bust.set_state(self.core_orb.current_state())
        self._welcome_bust = bust
        cp_lay.addWidget(bust, stretch=1)
        stage.addWidget(center_panel, stretch=1)

        # RIGHT WING: Real System Telemetry + Amber/Crimson Segmented Arc Gauge + Actions
        right_wing = QVBoxLayout()
        right_wing.setSpacing(10)

        stat_panel = QFrame()
        stat_panel.setObjectName("hudPanel")
        sp_lay = QVBoxLayout(stat_panel)
        sp_lay.setContentsMargins(12, 10, 12, 10)
        sp_lay.setSpacing(5)
        st_title = QLabel("SYSTEM TELEMETRY (LIVE)")
        st_title.setObjectName("hudSectionTitle")
        sp_lay.addWidget(st_title)

        self._welcome_stats_lbl = QLabel("Reading live metrics...")
        self._welcome_stats_lbl.setObjectName("hudMetricText")
        self._welcome_stats_lbl.setWordWrap(True)
        sp_lay.addWidget(self._welcome_stats_lbl)
        right_wing.addWidget(stat_panel)

        gauge_panel = QFrame()
        gauge_panel.setObjectName("hudPanel")
        gp_lay = QVBoxLayout(gauge_panel)
        gp_lay.setContentsMargins(10, 8, 10, 8)
        gp_lay.setSpacing(6)
        gp_title = QLabel("CORE LOAD & ACTIONS")
        gp_title.setObjectName("hudSectionTitle")
        gp_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        gp_lay.addWidget(gp_title)

        gauge = SegmentedGaugeDialWidget()
        self._welcome_gauge = gauge
        gp_lay.addWidget(gauge, alignment=Qt.AlignmentFlag.AlignCenter)

        btn_pair = QHBoxLayout()
        btn_pair.setSpacing(6)
        voice_go = QPushButton("Voice HUD")
        voice_go.setObjectName("amberBtn")
        voice_go.clicked.connect(lambda: self._on_toggle_ptt(True))
        cfg_go = QPushButton("Settings")
        cfg_go.clicked.connect(lambda: self.settings_toggle_btn.setChecked(True))
        btn_pair.addWidget(voice_go)
        btn_pair.addWidget(cfg_go)
        gp_lay.addLayout(btn_pair)
        right_wing.addWidget(gauge_panel, stretch=1)

        right_wrap = QWidget()
        right_wrap.setFixedWidth(238)
        right_wrap.setLayout(right_wing)
        stage.addWidget(right_wrap)

        outer.addLayout(stage)

        # ---- Compact Footer Prompt Line ----
        hint = QLabel(
            "Namaste! Niche Hindi, Hinglish ya English me message likhkar Enter dabayein  ·  100% real local telemetry"
        )
        hint.setObjectName("welcomeHint")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setWordWrap(True)
        outer.addWidget(hint)

        # Show tactical stage immediately at full crispness (animations run at ~25 FPS).
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, card)
        self._refresh_welcome_hud_telemetry()
        if not self._welcome_hud_timer.isActive():
            self._welcome_hud_timer.start()

    def _refresh_welcome_hud_telemetry(self) -> None:
        """Populate HUD clock, date, RAM %, disk free GB, and security counts from real data."""
        if self._welcome_clock_lbl is None:
            return
        now = datetime.now()
        self._welcome_clock_lbl.setText(now.strftime("%H:%M:%S"))
        if self._welcome_date_lbl is not None:
            self._welcome_date_lbl.setText(now.strftime("%A · %d %b %Y").upper())
        if self._welcome_day_lbl is not None:
            self._welcome_day_lbl.setText(now.strftime("%d"))
        if self._welcome_month_lbl is not None:
            self._welcome_month_lbl.setText(now.strftime("%b %Y").upper())

        ram = _get_real_ram_percent()
        if self._welcome_gauge is not None:
            self._welcome_gauge.set_percent(ram)

        if self._welcome_stats_lbl is not None:
            c_free = _get_disk_free_gb("C:\\")
            d_free = _get_disk_free_gb("D:\\")
            c_txt = f"{c_free} GB" if c_free is not None else "N/A"
            d_txt = f"{d_free} GB" if d_free is not None else "N/A"
            mode_txt = "OFFLINE SAFE" if self._offline_mode else "ONLINE / AUTO"
            try:
                folders = len(self.file_manager.guard.list_approved_folders())
            except Exception:  # noqa: BLE001
                folders = 0
            try:
                memories = len(self.memory_store.list_memories(approved_only=True))
            except Exception:  # noqa: BLE001
                memories = 0
            self._welcome_stats_lbl.setText(
                f"RAM Used:  {ram}%\n"
                f"C: Free:   {c_txt}\n"
                f"D: Free:   {d_txt}\n"
                f"Mode:      {mode_txt}\n"
                f"Folders:   {folders} approved\n"
                f"Memories:  {memories} saved"
            )

    def _append_message_bubble(self, msg: Message, animate: bool = False) -> None:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)

        bubble = QFrame()
        bubble.setObjectName("userBubble" if msg.role == "user" else "assistantBubble")
        bubble.setMaximumWidth(660)
        bubble.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        b_layout = QVBoxLayout(bubble)
        b_layout.setContentsMargins(12, 8, 12, 8)
        b_layout.setSpacing(4)

        if msg.role == "user":
            meta_text = "YOU"
        else:
            mode = msg.mode or "UNKNOWN"
            model = msg.model or "unknown-model"
            meta_text = f"JARVIS · {mode} · {model}"

        meta = QLabel(meta_text)
        meta.setObjectName("bubbleMeta")

        text_lbl = QLabel(html.escape(msg.content).replace("\n", "<br>"))
        text_lbl.setObjectName("bubbleText")
        text_lbl.setTextFormat(Qt.TextFormat.RichText)
        text_lbl.setWordWrap(True)
        text_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        b_layout.addWidget(meta)
        b_layout.addWidget(text_lbl)

        if msg.role == "assistant":
            fb_row = QHBoxLayout()
            fb_row.setSpacing(6)
            up_btn = QPushButton("👍")
            up_btn.setToolTip("Good response (saved to review queue)")
            up_btn.setFixedSize(32, 24)
            up_btn.clicked.connect(lambda _=False, m=msg: self._on_rate_message(m, "up"))
            down_btn = QPushButton("👎")
            down_btn.setToolTip("Incorrect — provide a correction")
            down_btn.setFixedSize(32, 24)
            down_btn.clicked.connect(lambda _=False, m=msg: self._on_rate_message(m, "down"))
            fb_row.addWidget(up_btn)
            fb_row.addWidget(down_btn)
            fb_row.addStretch()
            b_layout.addLayout(fb_row)

        if msg.role == "user":
            row.addStretch()
            row.addWidget(bubble)
        else:
            row.addWidget(bubble)
            row.addStretch()

        container = QWidget()
        container.setLayout(row)
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, container)
        if animate:
            animate_fade_in(container, duration_ms=220)

    def _on_rate_message(self, assistant_msg: Message, rating: str) -> None:
        # Find the preceding user question for this assistant reply.
        history = self.db.get_messages(assistant_msg.conversation_id)
        question = ""
        for idx, m in enumerate(history):
            if m.id == assistant_msg.id and idx > 0:
                for prev in reversed(history[:idx]):
                    if prev.role == "user":
                        question = prev.content
                        break
                break
        correction = ""
        if rating == "down":
            text, ok = QInputDialog.getMultiLineText(
                self,
                "Provide Correction",
                "Sahi jawab kya hona chahiye? (Review queue me save hoga — approve hone par hi use hoga):",
                "",
            )
            if not ok:
                return
            correction = text.strip()
        try:
            self.feedback_store.add_feedback(
                question=question or "(unknown question)",
                answer=assistant_msg.content,
                rating=rating,
                correction=correction,
            )
        except FeedbackError as exc:
            QMessageBox.warning(self, "Feedback Blocked", str(exc))
            return
        self.feedback_panel.refresh()
        self._append_system_notice(
            f"Feedback saved ({'👍' if rating == 'up' else '👎'}) as PENDING. "
            "'Feedback' tab me jakar review/approve karein."
        )

    def _append_system_notice(self, text: str) -> None:
        bubble = QFrame()
        bubble.setObjectName("systemBubble")
        layout = QVBoxLayout(bubble)
        layout.setContentsMargins(12, 7, 12, 7)

        lbl = QLabel(f"<b>SYSTEM:</b> {html.escape(text)}")
        lbl.setTextFormat(Qt.TextFormat.RichText)
        lbl.setWordWrap(True)
        lbl.setStyleSheet("color: #fecaca; font-size: 12px;")
        layout.addWidget(lbl)

        self.chat_layout.insertWidget(self.chat_layout.count() - 1, bubble)
        animate_fade_in(bubble, duration_ms=200)
        self._scroll_to_bottom()

    def _scroll_to_bottom(self) -> None:
        QTimer.singleShot(
            20,
            lambda: self.scroll_area.verticalScrollBar().setValue(
                self.scroll_area.verticalScrollBar().maximum()
            ),
        )

    # ---------- Send & Emergency Stop ----------

    def _set_busy(self, busy: bool) -> None:
        self._is_busy = busy
        self.send_btn.setEnabled(not busy)
        self.input_box.setEnabled(not busy)
        self.avatar_home.set_busy(busy)
        self.stop_btn.setEnabled(busy)
        if busy:
            self._set_badge("busy", "THINKING...")
            self._show_typing_indicator()
        else:
            self._hide_typing_indicator()
            self._update_status_badge_from_config()

    def _on_send_message(self) -> None:
        text = self.input_box.toPlainText().strip()
        if not text:
            return
        self.input_box.clear()
        self._send_text_message(text)

    def _send_text_message(self, raw_text: str) -> None:
        if self._is_busy:
            return
        text = (raw_text or "").strip()
        if not text:
            return

        # Secret PIN-gated command: "mere information do" / "admin panel" / "open settings"
        if is_vault_unlock_command(text):
            self._prompt_unlock_admin_vault()
            return

        self.avatar_home.set_caption(f"Soch raha hoon: \"{text}\"...")

        conv = self.chat_service.ensure_conversation(self.current_conversation_id)
        is_first_msg = not self.db.get_messages(conv.id, limit=1)
        self.current_conversation_id = conv.id
        user_msg, payload = self.chat_service.prepare_user_turn(conv.id, text)

        if is_first_msg:
            # First turn removes welcome card and updates conversation auto-title cleanly.
            self._refresh_conversations(select_id=conv.id)
        else:
            # Append only the new user bubble instead of destroying/recreating all widgets!
            self._append_message_bubble(user_msg, animate=False)
        self._scroll_to_bottom()

        cfg = self._current_provider_config()
        api_key = self._resolve_active_api_key(cfg.provider_id)

        self._active_request_id += 1
        rid = self._active_request_id
        self._stop_event = threading.Event()
        self._set_busy(True)
        self._request_watchdog.start(22000)
        if self.page_stack.currentIndex() == 3:
            self.voice_hud.set_voice_state("thinking")

        # Optional grounded Web Search path (strictly opt-in & blocked offline).
        if self._web_search_enabled and not self._offline_mode:
            gemini_key = self._resolve_active_api_key("gemini")
            gemini_model = cfg.model if cfg.provider_id == "gemini" else "gemini-3.1-flash-lite"
            web_worker = WebSearchWorker(
                query=text,
                api_key=gemini_key,
                model=gemini_model,
                offline_mode=self._offline_mode,
                request_id=rid,
            )
            self._web_worker = web_worker
            self._pending_web_conv_id = conv.id
            web_worker.succeeded.connect(self._on_web_search_succeeded)
            web_worker.failed.connect(self._on_chat_failed)
            web_worker.start()
            return

        # Natural-language Skill Router check off the UI thread (aliases + apps + browser + files).
        if not self._offline_mode and api_key or cfg.is_local:
            route_worker = SkillRouteWorker(
                router=self.skill_router,
                user_text=text,
                config=cfg,
                api_key=api_key,
                offline_mode=self._offline_mode,
                request_id=rid,
                conv_id=conv.id,
                payload=payload,
            )
            self._route_worker = route_worker
            route_worker.routed.connect(self._on_skill_routed)
            route_worker.start()
            return

        self._start_chat_worker(rid, conv.id, payload, cfg, api_key)

    def _start_chat_worker(
        self,
        rid: int,
        conv_id: int,
        payload: list[dict[str, str]],
        cfg: ProviderConfig,
        api_key: Optional[str],
    ) -> None:
        worker = ChatWorker(
            service=self.chat_service,
            conversation_id=conv_id,
            payload=payload,
            config=cfg,
            api_key=api_key,
            stop_event=self._stop_event,
            offline_mode=self._offline_mode,
            local_router=self.local_router,
            request_id=rid,
        )
        self._chat_worker = worker
        worker.chunk_received.connect(self._on_stream_chunk)
        worker.succeeded.connect(self._on_chat_succeeded)
        worker.failed.connect(self._on_chat_failed)
        worker.cancelled.connect(self._on_chat_cancelled)
        worker.finished.connect(lambda w=worker: self._cleanup_worker(w))
        worker.start()

    def _on_skill_routed(
        self,
        request_id: int,
        decision,
        raw_text: str,
        conv_id: int,
        payload: list[dict[str, str]],
        cfg: ProviderConfig,
    ) -> None:
        if request_id != self._active_request_id:
            return
        # Normal chat or transient router error -> fall straight through to streaming chat!
        if decision.status in {"chat", "error"}:
            api_key = self._resolve_active_api_key(cfg.provider_id)
            self._start_chat_worker(request_id, conv_id, payload, cfg, api_key)
            return

        self._request_watchdog.stop()
        self._set_busy(False)

        if decision.status == "matched" and decision.permission == "PIN_REQUIRED":
            if decision.action_id == "vault.unlock":
                self._prompt_unlock_admin_vault()
                return
            self._speak_now("Is action ke liye PIN verification zaroori hai.")
            return

        confirmed = False
        if decision.status == "matched" and decision.permission == "CONFIRM":
            if self._auto_confirm_safe and decision.action_id in _AUTO_CONFIRM_SAFE_ACTION_IDS:
                confirmed = True
                self.audit_logger.record(
                    "SKILL_ACTION",
                    "OK",
                    decision.action_id,
                    "auto-confirmed (safe allowlisted action)",
                )
            else:
                params_str = ", ".join(f"{k}={v!r}" for k, v in decision.params.items()) or "(none)"
                ans = QMessageBox.question(
                    self,
                    "Confirm JARVIS Action",
                    f"Kya aap ye action execute karna chahte hain?\n\n"
                    f"Action: {decision.action_id}\n"
                    f"Parameters: {params_str}\n"
                    f"Permission: {decision.permission}",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if ans != QMessageBox.StandardButton.Yes:
                    self.audit_logger.record("SKILL_ACTION", "CANCELLED", decision.action_id, "User denied confirm dialog")
                    msg = "Theek hai, action cancel kar diya gaya hai."
                    self.avatar_home.set_caption(msg)
                    self._speak_now(msg)
                    return
                confirmed = True

        # Run action handler off the Qt main thread so the UI NEVER freezes!
        self._set_busy(True)
        self._request_watchdog.start(15000)
        exec_worker = SkillExecuteWorker(
            router=self.skill_router,
            decision=decision,
            confirmed=confirmed,
            pin_verified=False,
            audit=self.audit_logger,
            request_id=request_id,
            conv_id=conv_id,
        )
        self._exec_worker = exec_worker
        exec_worker.finished_exec.connect(self._on_skill_executed)
        exec_worker.start()

    def _on_skill_executed(self, request_id: int, conv_id: int, result) -> None:
        if request_id != self._active_request_id:
            return
        self._request_watchdog.stop()
        self._set_busy(False)
        msg_obj = self.db.add_message(
            conversation_id=conv_id,
            role="assistant",
            content=result.message,
            provider="Skill Router",
            model=result.action_id or result.status,
            mode="LOCAL",
        )
        self._on_chat_succeeded(request_id, msg_obj)

    def _cleanup_worker(self, worker: ChatWorker) -> None:
        if worker in self._retiring_workers:
            self._retiring_workers.remove(worker)
        if self._chat_worker is worker:
            self._chat_worker = None
            if self._is_busy:
                self._request_watchdog.stop()
                self._set_busy(False)

    def _on_request_watchdog_timeout(self) -> None:
        if not self._is_busy:
            return
        if self._chat_worker is not None:
            self._retiring_workers.append(self._chat_worker)
        self._active_request_id += 1
        self._stop_event.set()
        self._clear_streaming_bubble()
        self._set_busy(False)
        self._set_badge("error", "TIMEOUT")
        msg = "Request timeout (22s) — infinite loading rok di gayi hai. Internet ya model check karke retry karein."
        self.avatar_home.set_voice_state("error", "TIMEOUT")
        self.avatar_home.set_caption(msg)
        if self.page_stack.currentIndex() == 3:
            self.voice_hud.set_voice_state("error", "TIMEOUT")
            self.voice_hud.set_last_reply(msg)
        self._append_system_notice(msg)
        self._speak_now("Response timeout ho gaya. Kripya dobara try karein.")

    def _on_chat_succeeded(self, request_id: int, message: Message) -> None:
        if request_id != self._active_request_id:
            return
        self._request_watchdog.stop()
        self._clear_streaming_bubble()
        self._set_busy(False)
        if message.conversation_id == self.current_conversation_id:
            self._append_message_bubble(message, animate=False)
            self._scroll_to_bottom()
        state = "local" if message.mode == "LOCAL" else "online"
        self._set_badge(state, f"{message.mode} · OK")
        self.avatar_home.set_caption(message.content)
        self.avatar_home.set_voice_state("speaking" if self._voice_enabled else "idle")
        if self.page_stack.currentIndex() == 3:
            self.voice_hud.set_last_reply(message.content)
            self.voice_hud.set_voice_state("speaking" if self._voice_enabled else "ready")
        if self._voice_enabled:
            env = build_text_lip_sync_envelope(message.content)
            self.avatar_home.set_lip_sync_envelope(env)
            self.chat_avatar.set_lip_sync_envelope(env)
            self.voice_hud.set_lip_sync_envelope(env)
            if self.page_stack.currentIndex() == 0:
                self.chat_avatar_strip.setVisible(True)
            self.tts_service.speak(message.content)

    # ---------- Voice Controls & Full-Screen Voice HUD (Milestone 6) ----------

    def _on_toggle_web_search(self, enabled: bool) -> None:
        if enabled and self._offline_mode:
            self.web_search_btn.setChecked(False)
            self._append_system_notice("Offline Mode ON hai — Web Search enable nahi ho sakta.")
            return
        self._web_search_enabled = bool(enabled)
        if enabled:
            self._append_system_notice(
                "Web Search ON (Gemini Google Search grounding). Source URLs dikhenge; web content memory me save nahi hoga."
            )

    def _on_web_search_succeeded(self, request_id: int, result) -> None:
        if request_id != self._active_request_id:
            return
        self._request_watchdog.stop()
        self._set_busy(False)
        msg = self.db.add_message(
            conversation_id=self._pending_web_conv_id,
            role="assistant",
            content=result.format_display(),
            provider="Google Search Grounding",
            model=result.model,
            mode="ONLINE_WEB",
        )
        if msg.conversation_id == self.current_conversation_id:
            self._append_message_bubble(msg, animate=False)
            self._scroll_to_bottom()
        self._set_badge("online", "WEB · OK")

    def _on_toggle_voice(self, enabled: bool) -> None:
        self._voice_enabled = bool(enabled)
        self.db.set_setting(SETTING_VOICE_ENABLED, "1" if self._voice_enabled else "0")
        self.voice_toggle_btn.setText("Voice ON" if self._voice_enabled else "Muted")
        self.tts_service.set_muted(not self._voice_enabled)
        if not self._voice_enabled:
            self.chat_avatar_strip.setVisible(False)

    def _on_tts_speaking_changed(self, speaking: bool) -> None:
        if speaking:
            self._set_badge("online", "SPEAKING...")
            self.stop_btn.setEnabled(True)
            self.chat_avatar.set_state("speaking")
            self.avatar_home.set_voice_state("speaking")
            if self.page_stack.currentIndex() == 0:
                self.chat_avatar_strip.setVisible(True)
            if self.page_stack.currentIndex() == 3:
                self.voice_hud.set_voice_state("speaking")
        elif not self._is_busy and not self.ptt_btn.isChecked():
            self.chat_avatar.set_state("idle")
            self.avatar_home.set_voice_state("idle")
            self.chat_avatar_strip.setVisible(False)
            self._update_status_badge_from_config()
            self.stop_btn.setEnabled(False)
            if self.page_stack.currentIndex() == 3:
                self.voice_hud.set_voice_state("ready")

    def _exit_voice_hud(self) -> None:
        self._ptt_stop_event.set()
        self.avatar_home.stop_camera()
        self.ptt_btn.setChecked(False)
        self.ptt_btn.setText("Speak")
        self._switch_page(7 if not self._admin_unlocked else 0)

    def _toggle_mic_inside_hud(self) -> None:
        if self._ptt_worker is not None and self._ptt_worker.isRunning():
            self._ptt_stop_event.set()
            self.voice_hud.set_voice_state("ready", "STOPPING MIC...")
        else:
            self._start_ptt_session()

    def _on_toggle_ptt(self, listening: bool) -> None:
        if not listening:
            self._ptt_stop_event.set()
            self.ptt_btn.setText("Speak")
            return
        self._switch_page(3)
        self.voice_hud.set_transcript("", final=False)
        self._start_ptt_session(stay_on_home=False)

    def _start_ptt_session(self, stay_on_home: bool = True) -> None:
        if self._ptt_worker is not None and self._ptt_worker.isRunning():
            return
        self._ptt_stop_event = threading.Event()
        self.ptt_btn.setChecked(True)
        self.ptt_btn.setText("Stop Mic")
        self.stop_btn.setEnabled(True)
        self._set_badge("error", "LISTENING...")
        self.avatar_home.set_voice_state("listening")
        self.avatar_home.set_caption("Sun raha hoon... boliye.")
        if not stay_on_home:
            self.voice_hud.set_voice_state("listening")
        self._ptt_worker = PushToTalkWorker(
            stt=self.stt_service,
            stop_event=self._ptt_stop_event,
            mic_enabled=True,
            idle_timeout_seconds=30.0,
        )
        self._ptt_worker.level_changed.connect(self.avatar_home.push_audio_level)
        self._ptt_worker.level_changed.connect(self.voice_hud.push_audio_level)
        self._ptt_worker.partial_text.connect(self._on_ptt_partial)
        self._ptt_worker.idle_seconds_changed.connect(self.voice_hud.set_idle_countdown)
        self._ptt_worker.recognized.connect(self._on_ptt_recognized)
        self._ptt_worker.timed_out.connect(self._on_ptt_silence_timeout)
        self._ptt_worker.failed.connect(self._on_ptt_failed)
        self._ptt_worker.start()

    def _on_ptt_silence_timeout(self) -> None:
        self._exit_voice_hud()
        self.avatar_home.set_voice_state("idle")
        self.avatar_home.set_caption("30 sec tak koi awaaz nahi mili — microphone band ho gaya.")
        self.stop_btn.setEnabled(self._is_busy)

    def _on_ptt_partial(self, text: str) -> None:
        if text:
            self.input_box.setPlainText(text)
            self.avatar_home.set_caption(f'Sun raha hoon: "{text}"')
            self.voice_hud.set_transcript(text, final=False)

    def _on_ptt_recognized(self, text: str) -> None:
        self.ptt_btn.setChecked(False)
        self.ptt_btn.setText("Speak")
        self.stop_btn.setEnabled(self._is_busy)
        self._update_status_badge_from_config()
        if text:
            self.input_box.setPlainText(text)
            self.voice_hud.set_transcript(text, final=True)
            self.voice_hud.set_voice_state("ready", "VOICE RECOGNIZED")
            self.avatar_home.set_caption(f'"{text}"')
            if is_vault_unlock_command(text):
                self._prompt_unlock_admin_vault()
            else:
                self._send_text_message(text)
        else:
            self.avatar_home.set_voice_state("idle")
            self.avatar_home.set_caption("Koi clear speech detect nahi hui. Dobara bolein.")
            self.voice_hud.set_transcript("", final=False)
            self.voice_hud.set_voice_state("ready", "NO SPEECH DETECTED")

    def _on_ptt_failed(self, err: str) -> None:
        self.ptt_btn.setChecked(False)
        self.ptt_btn.setText("Speak")
        self.stop_btn.setEnabled(self._is_busy)
        self._update_status_badge_from_config()
        self.avatar_home.set_voice_state("error", "MIC NOTICE")
        self.avatar_home.set_caption(err)
        self.voice_hud.set_voice_state("error", "MIC / MODEL ERROR")
        self.voice_hud.set_last_reply(err)
        self._append_system_notice(err)

    def _on_chat_failed(self, request_id: int, error_text: str) -> None:
        if request_id != self._active_request_id:
            return
        self._request_watchdog.stop()
        self._clear_streaming_bubble()
        self._set_busy(False)
        self._set_badge("error", "ERROR")
        self.avatar_home.set_voice_state("error", "ERROR")
        self.avatar_home.set_caption(error_text)
        if self.page_stack.currentIndex() == 3:
            self.voice_hud.set_voice_state("error", "ERROR")
            self.voice_hud.set_last_reply(error_text)
        self._append_system_notice(error_text)
        self._speak_now(error_text)

    def _on_chat_cancelled(self, request_id: int, info_text: str) -> None:
        if request_id != self._active_request_id:
            return
        self._request_watchdog.stop()
        self._clear_streaming_bubble()
        self._set_busy(False)
        self._set_badge("offline", "STOPPED")
        self.avatar_home.set_voice_state("idle", "EMERGENCY STOPPED")
        self.avatar_home.set_caption("Emergency Stop activated — AI, audio aur mic band ho gaye.")
        if self.page_stack.currentIndex() == 3:
            self.voice_hud.set_voice_state("ready", "STOPPED")
        self._append_system_notice(info_text)

    def _on_emergency_stop(self) -> None:
        self._request_watchdog.stop()
        self._active_request_id += 1
        if self._chat_worker is not None and self._chat_worker.isRunning():
            self._retiring_workers.append(self._chat_worker)
        self._stop_event.set()
        self._clear_streaming_bubble()
        self._ptt_stop_event.set()
        self.avatar_home.stop_camera()
        self.ptt_btn.setChecked(False)
        self.ptt_btn.setText("Speak")
        self.tts_service.stop()
        self.files_panel.stop_active_search()
        self._set_busy(False)
        self._set_badge("offline", "STOPPED")
        self.avatar_home.set_voice_state("idle", "EMERGENCY STOPPED")
        self.avatar_home.set_caption("Emergency Stop activated — AI, audio aur mic band ho gaye.")
        if self.page_stack.currentIndex() == 3:
            self.voice_hud.set_voice_state("ready", "EMERGENCY STOPPED")
        self._append_system_notice("Emergency Stop activated — AI, audio, mic aur search tasks cancel ho gaye.")

    def closeEvent(self, event: QCloseEvent) -> None:
        # Stop timers, audio, mic, active requests, file search, and clear API key box from memory.
        self._welcome_hud_timer.stop()
        self.core_orb.stop_animation()
        if self._welcome_orb is not None:
            self._welcome_orb.stop_animation()
        if self._welcome_bust is not None:
            self._welcome_bust.stop_animation()
        self._hide_typing_indicator()
        self.chat_avatar.stop_animation()
        self.avatar_home.stop_animation()
        self.voice_hud.avatar_widget.stop_animation()
        self._ptt_stop_event.set()
        self.tts_service.stop()
        self.files_panel.shutdown()
        self._stop_event.set()
        self.api_key_edit.clear()
        if self._ptt_worker is not None and self._ptt_worker.isRunning():
            self._ptt_worker.wait(1000)
        if self._chat_worker is not None and self._chat_worker.isRunning():
            self._chat_worker.wait(1000)
        if self._check_worker is not None and self._check_worker.isRunning():
            self._check_worker.wait(1000)
        if self._conn_test_worker is not None and self._conn_test_worker.isRunning():
            self._conn_test_worker.wait(1000)
        if self._fetch_models_worker is not None and self._fetch_models_worker.isRunning():
            self._fetch_models_worker.wait(1000)
        if self._web_worker is not None and self._web_worker.isRunning():
            self._web_worker.wait(1000)
        if self._ollama_worker is not None and self._ollama_worker.isRunning():
            self._ollama_worker.wait(1000)
        if self._vision_worker is not None and self._vision_worker.isRunning():
            self._vision_worker.wait(1000)
        if self._route_worker is not None and self._route_worker.isRunning():
            self._route_worker.wait(1000)
        if self._exec_worker is not None and self._exec_worker.isRunning():
            self._exec_worker.wait(1000)
        super().closeEvent(event)
