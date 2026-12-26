"""Voice Settings Panel for Hindi & English Natural Female TTS (inside Admin Vault)."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core.tts_adapter import (
    VERIFIED_ENGLISH_VOICES,
    VERIFIED_HINDI_VOICES,
    VoiceSettings,
)


class VoiceSettingsPanel(QWidget):
    """Configure Hindi/English female voices, speed, volume, and preview audio."""

    settings_saved = Signal(object)  # VoiceSettings
    preview_requested = Signal(str, str)  # (sample_text, voice_id)
    stop_requested = Signal()

    def __init__(self, initial: VoiceSettings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._initial = initial
        self._build_ui()
        self.load_settings(initial)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 16)
        outer.setSpacing(12)

        top = QHBoxLayout()
        title = QLabel("NATURAL FEMALE VOICE SETTINGS (HINDI & ENGLISH)")
        title.setObjectName("settingsTitle")
        top.addWidget(title)
        top.addStretch()

        badge = QLabel("FREE · ZERO API KEY")
        badge.setObjectName("statusBadge")
        badge.setProperty("state", "online")
        top.addWidget(badge)
        outer.addLayout(top)

        card = QFrame()
        card.setStyleSheet(
            "QFrame { background-color: #0d1117; border: 1px solid #262f3a; border-radius: 6px; } "
            "QLabel { border: none; background: transparent; color: #cbd5e1; font-weight: 600; }"
        )
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(16, 14, 16, 14)
        c_lay.setSpacing(10)

        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)

        self.engine_combo = QComboBox()
        self.engine_combo.addItem("Auto (Online Neural → Offline Zira Fallback)", "auto")
        self.engine_combo.addItem("Online Neural Only (edge-tts — Best Naturalness)", "edge_tts")
        self.engine_combo.addItem("Offline Built-in Only (SAPI5 Zira — English Only)", "sapi5")
        form.addRow("Default Engine:", self.engine_combo)

        self.hindi_combo = QComboBox()
        for v in VERIFIED_HINDI_VOICES:
            self.hindi_combo.addItem(v.label, v.voice_id)
        form.addRow("Hindi Female Voice:", self.hindi_combo)

        self.english_combo = QComboBox()
        for v in VERIFIED_ENGLISH_VOICES:
            self.english_combo.addItem(v.label, v.voice_id)
        form.addRow("English / Hinglish Voice:", self.english_combo)

        speed_row = QHBoxLayout()
        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setRange(-30, 40)
        self.speed_slider.setValue(0)
        self.speed_lbl = QLabel("+0%")
        self.speed_lbl.setFixedWidth(48)
        self.speed_slider.valueChanged.connect(lambda val: self.speed_lbl.setText(f"{val:+d}%"))
        speed_row.addWidget(self.speed_slider, stretch=1)
        speed_row.addWidget(self.speed_lbl)
        form.addRow("Speech Speed:", speed_row)

        vol_row = QHBoxLayout()
        self.vol_slider = QSlider(Qt.Orientation.Horizontal)
        self.vol_slider.setRange(0, 100)
        self.vol_slider.setValue(95)
        self.vol_lbl = QLabel("95%")
        self.vol_lbl.setFixedWidth(48)
        self.vol_slider.valueChanged.connect(lambda val: self.vol_lbl.setText(f"{val}%"))
        vol_row.addWidget(self.vol_slider, stretch=1)
        vol_row.addWidget(self.vol_lbl)
        form.addRow("Volume:", vol_row)

        c_lay.addLayout(form)

        note = QLabel(
            "Honest Voice Verification:\n"
            "• Online Neural (edge-tts, ₹0, no API key): Swara (hi-IN Female) & Neerja (en-IN Female, best for Hinglish!).\n"
            "• Offline Built-in (Windows SAPI5): Only Microsoft Zira (en-US Female) is installed — NO offline Hindi SAPI5 voice!\n"
            "• Optional Offline Hindi Neural: Piper 'hi_IN-priyamvada-medium' (~60-64 MB, NOT auto-downloaded)."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #ffb347; font-size: 11px; border: none;")
        c_lay.addWidget(note)

        btn_row = QHBoxLayout()
        prev_hi = QPushButton("Preview Hindi")
        prev_hi.clicked.connect(
            lambda: self.preview_requested.emit(
                "नमस्ते! मैं जार्विस हूँ। मैं आपकी कैसे मदद कर सकती हूँ?",
                str(self.hindi_combo.currentData()),
            )
        )
        prev_en = QPushButton("Preview English")
        prev_en.clicked.connect(
            lambda: self.preview_requested.emit(
                "Hello! I am JARVIS, your personal AI assistant. How can I help you today?",
                str(self.english_combo.currentData()),
            )
        )
        prev_hg = QPushButton("Preview Hinglish")
        prev_hg.clicked.connect(
            lambda: self.preview_requested.emit(
                "Namaste! Main JARVIS hoon. Aaj aapka kaam kaise aasaan banaoon?",
                str(self.english_combo.currentData()),
            )
        )
        stop_btn = QPushButton("Stop")
        stop_btn.setObjectName("stopBtn")
        stop_btn.clicked.connect(self.stop_requested.emit)
        save_btn = QPushButton("Save Voice Settings")
        save_btn.setObjectName("primaryBtn")
        save_btn.clicked.connect(self._on_save)

        btn_row.addWidget(prev_hi)
        btn_row.addWidget(prev_en)
        btn_row.addWidget(prev_hg)
        btn_row.addWidget(stop_btn)
        btn_row.addStretch()
        btn_row.addWidget(save_btn)
        c_lay.addLayout(btn_row)

        outer.addWidget(card)
        outer.addStretch()

    def load_settings(self, s: VoiceSettings) -> None:
        idx_e = self.engine_combo.findData(s.engine_mode)
        self.engine_combo.setCurrentIndex(idx_e if idx_e >= 0 else 0)
        idx_h = self.hindi_combo.findData(s.hindi_voice)
        self.hindi_combo.setCurrentIndex(idx_h if idx_h >= 0 else 0)
        idx_en = self.english_combo.findData(s.english_voice)
        self.english_combo.setCurrentIndex(idx_en if idx_en >= 0 else 0)
        self.speed_slider.setValue(int(s.rate_percent))
        self.vol_slider.setValue(int(s.volume_percent))

    def current_settings(self) -> VoiceSettings:
        return VoiceSettings(
            engine_mode=str(self.engine_combo.currentData()),
            hindi_voice=str(self.hindi_combo.currentData()),
            english_voice=str(self.english_combo.currentData()),
            rate_percent=int(self.speed_slider.value()),
            volume_percent=int(self.vol_slider.value()),
        )

    def _on_save(self) -> None:
        self.settings_saved.emit(self.current_settings())
