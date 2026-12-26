"""Clean, distraction-free centered 2D Talking Avatar home screen for JARVIS.

Shows NO unwanted Chat/Settings/Files/Memory/Feedback/Security Logs tabs.
Every response (whether spoken or typed) is delivered aloud by the centered
2D fictional holographic avatar with real-time lip-sync animation.
"""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QHideEvent, QKeyEvent, QShowEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ui.avatar_widget import TalkingAvatarWidget
from ui.camera_widget import LiveCameraWidget
from ui.hud_artwork import MiniRadarDialWidget, SegmentedGaugeDialWidget
from ui.voice_hud import WaveformVisualizerWidget, _get_real_ram_percent


class _QuickCommandInput(QTextEdit):
    """Compact input box: Enter sends, Shift+Enter adds a newline."""

    send_requested = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            event.accept()
            self.send_requested.emit()
            return
        super().keyPressEvent(event)


class AvatarHomeStage(QWidget):
    """Minimal obsidian/gunmetal/amber/cyan screen centered on the speaking 2D Avatar."""

    send_command_requested = Signal(str)
    toggle_mic_requested = Signal(bool)
    snapshot_requested = Signal(bytes, str)  # (jpeg_bytes, optional_question)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._build_ui()

        self._stats_timer = QTimer(self)
        self._stats_timer.setInterval(2000)
        self._stats_timer.timeout.connect(self._refresh_live_telemetry)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 12, 16, 12)
        outer.setSpacing(10)

        # ---- Center Hero Stage: Ambient Radar | Centered 2D Avatar | RAM Gauge ----
        stage_card = QFrame()
        stage_card.setObjectName("hudPanel")
        s_outer = QVBoxLayout(stage_card)
        s_outer.setContentsMargins(18, 14, 18, 14)
        s_outer.setSpacing(8)

        # Top subtle live clock + state pill row
        meta_row = QHBoxLayout()
        self.clock_lbl = QLabel("--:--:--")
        self.clock_lbl.setObjectName("hudClockMeta")
        meta_row.addWidget(self.clock_lbl)
        meta_row.addStretch()
        self.state_lbl = QLabel("●  READY")
        self.state_lbl.setStyleSheet(
            "color: #38d6ff; font-size: 11px; font-weight: 800; letter-spacing: 2px;"
        )
        meta_row.addWidget(self.state_lbl)
        s_outer.addLayout(meta_row)

        # Center 3-wing composition keeping the 2D Avatar dead-center
        center_row = QHBoxLayout()
        center_row.setSpacing(18)

        left_wrap = QWidget()
        left_wrap.setFixedWidth(258)
        left_wrap.setStyleSheet("background: transparent;")
        left_col = QVBoxLayout(left_wrap)
        left_col.setContentsMargins(0, 0, 0, 0)
        left_col.addStretch()

        self.radar_holder = QWidget()
        self.radar_holder.setStyleSheet("background: transparent;")
        rh_lay = QVBoxLayout(self.radar_holder)
        rh_lay.setContentsMargins(0, 0, 0, 0)
        self.radar_dial = MiniRadarDialWidget(size=112)
        rh_lay.addWidget(self.radar_dial, alignment=Qt.AlignmentFlag.AlignCenter)
        left_lbl = QLabel("VOICE CORE")
        left_lbl.setObjectName("hudSectionTitle")
        left_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        rh_lay.addWidget(left_lbl)
        left_col.addWidget(self.radar_holder)

        # Privacy-first live Camera widget (STRICTLY OFF & hidden until user clicks 'Camera')
        self.camera_widget = LiveCameraWidget()
        self.camera_widget.setVisible(False)
        self.camera_widget.snapshot_ready.connect(self._on_snapshot_ready)
        self.camera_widget.closed_requested.connect(self._on_camera_closed)
        left_col.addWidget(self.camera_widget, alignment=Qt.AlignmentFlag.AlignCenter)

        left_col.addStretch()
        center_row.addWidget(left_wrap)

        center_row.addStretch()

        # Hero Centered 2D Talking Avatar
        self.avatar = TalkingAvatarWidget(size=290)
        self.avatar.setFixedSize(300, 300)
        center_row.addWidget(self.avatar, alignment=Qt.AlignmentFlag.AlignCenter)

        center_row.addStretch()

        right_wrap = QWidget()
        right_wrap.setFixedWidth(258)
        right_wrap.setStyleSheet("background: transparent;")
        right_col = QVBoxLayout(right_wrap)
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.addStretch()
        self.ram_gauge = SegmentedGaugeDialWidget()
        right_col.addWidget(self.ram_gauge, alignment=Qt.AlignmentFlag.AlignCenter)
        right_col.addStretch()
        center_row.addWidget(right_wrap)

        s_outer.addLayout(center_row, stretch=1)

        # Live Voice / TTS Waveform right below the Avatar
        self.waveform = WaveformVisualizerWidget()
        self.waveform.setFixedHeight(40)
        s_outer.addWidget(self.waveform)

        # Live Spoken Reply Caption Strip
        caption_box = QFrame()
        caption_box.setStyleSheet(
            "QFrame { background-color: #0b0e13; border: 1px solid #28323e; "
            "border-left: 3px solid #ff8c1a; border-radius: 5px; }"
        )
        c_lay = QVBoxLayout(caption_box)
        c_lay.setContentsMargins(14, 10, 14, 10)
        self.caption_lbl = QLabel(
            "Namaste! Main JARVIS hoon. Kuch bolein ya niche likhein — main bol kar jawab dunga."
        )
        self.caption_lbl.setWordWrap(True)
        self.caption_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.caption_lbl.setStyleSheet(
            "color: #e8eef5; font-size: 13px; font-weight: 600; border: none;"
        )
        c_lay.addWidget(self.caption_lbl)
        s_outer.addWidget(caption_box)

        outer.addWidget(stage_card, stretch=1)

        # ---- Compact Bottom Command Bar (Speak + Minimal Type Input + Send) ----
        cmd_bar = QFrame()
        cmd_bar.setObjectName("composerBar")
        cb_lay = QHBoxLayout(cmd_bar)
        cb_lay.setContentsMargins(10, 8, 10, 8)
        cb_lay.setSpacing(10)

        self.mic_btn = QPushButton("Speak")
        self.mic_btn.setObjectName("amberBtn")
        self.mic_btn.setCheckable(True)
        self.mic_btn.setFixedSize(84, 48)
        self.mic_btn.setToolTip("Bolkar command dein (offline Vosk mic)")
        self.mic_btn.clicked.connect(self.toggle_mic_requested.emit)
        cb_lay.addWidget(self.mic_btn)

        self.cam_btn = QPushButton("Camera")
        self.cam_btn.setCheckable(True)
        self.cam_btn.setFixedSize(84, 48)
        self.cam_btn.setToolTip("Live Camera ON/OFF (starts OFF for privacy)")
        self.cam_btn.clicked.connect(self._on_toggle_camera)
        cb_lay.addWidget(self.cam_btn)

        self.input_box = _QuickCommandInput()
        self.input_box.setPlaceholderText(
            "Kuch bolein ya likhein... (Enter = Send · jawab bol kar milega)"
        )
        self.input_box.setFixedHeight(48)
        self.input_box.send_requested.connect(self._on_send_clicked)
        cb_lay.addWidget(self.input_box, stretch=1)

        self.send_btn = QPushButton("Send")
        self.send_btn.setObjectName("primaryBtn")
        self.send_btn.setFixedSize(96, 48)
        self.send_btn.clicked.connect(self._on_send_clicked)
        cb_lay.addWidget(self.send_btn)

        outer.addWidget(cmd_bar)
        self._refresh_live_telemetry()

    def _on_send_clicked(self) -> None:
        text = self.input_box.toPlainText().strip()
        if not text:
            return
        self.input_box.clear()
        self.send_command_requested.emit(text)

    def set_busy(self, busy: bool) -> None:
        self.send_btn.setEnabled(not busy)
        self.input_box.setEnabled(not busy)
        if busy:
            self.set_voice_state("thinking", "THINKING...")

    def set_voice_state(self, state: str, label: str | None = None) -> None:
        norm = state if state in {"idle", "listening", "thinking", "speaking", "error"} else "idle"
        self.avatar.set_state(norm)
        self.waveform.set_mode("ready" if norm == "idle" else norm)
        default_map = {
            "idle": ("●  READY", "#38d6ff"),
            "listening": ("●  LISTENING...", "#2df0b5"),
            "thinking": ("●  THINKING...", "#ffaa44"),
            "speaking": ("●  SPEAKING...", "#2df0b5"),
            "error": ("●  ATTENTION", "#ff6b6b"),
        }
        txt, col = default_map[norm]
        self.state_lbl.setText(f"●  {label}" if label else txt)
        self.state_lbl.setStyleSheet(
            f"color: {col}; font-size: 11px; font-weight: 800; letter-spacing: 2px;"
        )
        if norm != "listening":
            self.mic_btn.setChecked(False)
            self.mic_btn.setText("Speak")
        else:
            self.mic_btn.setChecked(True)
            self.mic_btn.setText("Stop Mic")

    def set_caption(self, text: str) -> None:
        clean = (text or "").strip()
        if len(clean) > 380:
            clean = clean[:377] + "..."
        if clean:
            self.caption_lbl.setText(clean)

    def set_lip_sync_envelope(self, envelope: list[float]) -> None:
        self.avatar.set_lip_sync_envelope(envelope)

    def push_audio_level(self, rms: float) -> None:
        self.waveform.push_level(rms)

    def _on_toggle_camera(self, enabled: bool) -> None:
        if enabled:
            self.radar_holder.setVisible(False)
            self.camera_widget.setVisible(True)
            self.cam_btn.setText("Cam OFF")
            ok = self.camera_widget.start_camera()
            if ok:
                self.set_caption("Camera LIVE hai. 'Ask JARVIS (Snap)' dabakar photo dikha sakte hain.")
            else:
                self.set_caption("Camera device nahi mila ya busy hai. Webcam/DroidCam check karein.")
        else:
            self.stop_camera()

    def _on_camera_closed(self) -> None:
        self.cam_btn.setChecked(False)
        self.cam_btn.setText("Camera")
        self.camera_widget.setVisible(False)
        self.radar_holder.setVisible(True)

    def _on_snapshot_ready(self, jpeg_bytes: bytes) -> None:
        question = self.input_box.toPlainText().strip()
        self.input_box.clear()
        self.snapshot_requested.emit(jpeg_bytes, question)

    def stop_camera(self) -> None:
        self.camera_widget.stop_camera()
        self.cam_btn.setChecked(False)
        self.cam_btn.setText("Camera")
        self.camera_widget.setVisible(False)
        self.radar_holder.setVisible(True)

    def stop_animation(self) -> None:
        self.stop_camera()
        self.avatar.stop_animation()
        if self._stats_timer.isActive():
            self._stats_timer.stop()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._refresh_live_telemetry()
        if not self._stats_timer.isActive():
            self._stats_timer.start()

    def hideEvent(self, event: QHideEvent) -> None:
        if self._stats_timer.isActive():
            self._stats_timer.stop()
        super().hideEvent(event)

    def _refresh_live_telemetry(self) -> None:
        now = datetime.now()
        self.clock_lbl.setText(now.strftime("%H:%M:%S  ·  %d %b %Y").upper())
        self.ram_gauge.set_percent(_get_real_ram_percent())
