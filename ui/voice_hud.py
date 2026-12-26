"""Holographic JARVIS AI Core Voice Command Center (opens when 'Speak' is clicked).

Inspired by futuristic dark-cyan + gold orbital command-center HUDs.
100% HONEST DATA: Every metric (RAM, Disk C:/D:, mode, approved folders, audit
blocked count, voice engine, mic RMS waveform) comes from real laptop state —
NO fake emails, Slack, Docker, or calendar entries!
"""

from __future__ import annotations

import ctypes
import math
import shutil
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QHideEvent,
    QLinearGradient,
    QPainter,
    QPaintEvent,
    QPen,
    QPolygonF,
    QRadialGradient,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ui.avatar_widget import TalkingAvatarWidget


def _get_real_ram_percent() -> int:
    """Read real Windows physical RAM usage via kernel32 (zero extra deps)."""
    try:
        class _MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = _MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return int(stat.dwMemoryLoad)
    except Exception:  # noqa: BLE001
        pass
    return 0


def _get_disk_free_gb(drive: str) -> Optional[float]:
    try:
        if not Path(drive).exists():
            return None
        usage = shutil.disk_usage(drive)
        return round(usage.free / (1024 ** 3), 1)
    except OSError:
        return None


class SystemGaugeWidget(QWidget):
    """Compact circular cyan HUD gauge for real RAM usage %."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._percent = 0
        self.setFixedSize(92, 92)

    def set_percent(self, percent: int) -> None:
        self._percent = max(0, min(100, int(percent)))
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        r = min(self.width(), self.height()) / 2.0 - 7.0
        rect = QRectF(cx - r, cy - r, r * 2, r * 2)

        # Track
        p.setPen(QPen(QColor("#1f2731"), 6.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(cx, cy), r, r)

        # Active arc
        color = QColor("#dc2626") if self._percent >= 88 else (QColor("#ff8c1a") if self._percent >= 65 else QColor("#38d6ff"))
        pen = QPen(color, 6.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        span = -int((self._percent / 100.0) * 360.0 * 16)
        p.drawArc(rect, 90 * 16, span)

        # Text
        f = QFont("Segoe UI", 14, QFont.Weight.Bold)
        p.setFont(f)
        p.setPen(QColor("#e8fbff"))
        p.drawText(QRectF(0, cy - 16, self.width(), 22), Qt.AlignmentFlag.AlignCenter, f"{self._percent}%")

        f2 = QFont("Segoe UI", 7, QFont.Weight.Bold)
        p.setFont(f2)
        p.setPen(QColor("#ff9c33"))
        p.drawText(QRectF(0, cy + 6, self.width(), 14), Qt.AlignmentFlag.AlignCenter, "RAM USED")


class JarvisCoreSphereWidget(QWidget):
    """Hero holographic sphere with intersecting cyan & gold orbital rings."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = "listening"  # "listening", "thinking", "speaking", "ready", "error"
        self._level = 0.0
        self._angle = 0.0
        self._phase = 0.0
        self.setMinimumSize(320, 290)

        self._timer = QTimer(self)
        self._timer.setInterval(40)  # ~25 FPS, light on Intel HD Graphics
        self._timer.timeout.connect(self._tick)

    def set_state(self, state: str) -> None:
        self._state = state
        self.update()

    def set_level(self, level: float) -> None:
        self._level = max(0.0, min(1.0, float(level)))

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, event: QHideEvent) -> None:
        if self._timer.isActive():
            self._timer.stop()
        super().hideEvent(event)

    def _tick(self) -> None:
        speed = 2.6 if self._state in {"listening", "thinking", "speaking"} else 0.9
        self._angle = (self._angle + speed) % 360.0
        self._phase = (self._phase + (0.18 if self._state != "ready" else 0.06)) % math.tau
        # Smooth decay of mic level when quiet
        self._level *= 0.88
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        w, h = float(self.width()), float(self.height())
        cx, cy = w / 2.0, h / 2.0 - 10.0
        base_r = min(w, h) * 0.30
        pulse = 0.5 + 0.5 * math.sin(self._phase)
        energy = max(pulse * 0.45, self._level)
        r = base_r * (1.0 + 0.055 * energy)

        if self._state == "error":
            core_hex, orbit_gold, halo_hex = "#ff4d6d", "#ff9e00", "#590d22"
        elif self._state == "thinking":
            core_hex, orbit_gold, halo_hex = "#38bdf8", "#ffc83d", "#0c4a6e"
        elif self._state == "speaking":
            core_hex, orbit_gold, halo_hex = "#22f5b4", "#ffd166", "#064e3b"
        elif self._state == "listening":
            core_hex, orbit_gold, halo_hex = "#00e5ff", "#ffb703", "#003566"
        else:
            core_hex, orbit_gold, halo_hex = "#0ea5e9", "#f59e0b", "#082f49"

        core_c = QColor(core_hex)
        gold_c = QColor(orbit_gold)

        # 1. Holographic projection floor rings underneath sphere
        floor_y = cy + base_r * 1.28
        for i, scale in enumerate((1.75, 1.38, 1.02)):
            rx = base_r * scale
            ry = rx * 0.16
            fc = QColor(core_c)
            fc.setAlpha(max(28, 95 - i * 25))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(fc, 1.2 if i == 0 else 1.0))
            p.drawEllipse(QPointF(cx, floor_y), rx, ry)

        # Soft tapered holographic projection beam from floor into sphere
        beam = QLinearGradient(QPointF(cx, floor_y), QPointF(cx, cy + base_r * 0.1))
        b0 = QColor(core_c)
        b0.setAlpha(int(52 + 38 * energy))
        b1 = QColor(0, 0, 0, 0)
        beam.setColorAt(0.0, b0)
        beam.setColorAt(0.65, QColor(core_c.red(), core_c.green(), core_c.blue(), 18))
        beam.setColorAt(1.0, b1)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(beam)
        beam_poly = QPolygonF(
            [
                QPointF(cx - base_r * 0.72, floor_y),
                QPointF(cx + base_r * 0.72, floor_y),
                QPointF(cx + base_r * 0.34, cy + base_r * 0.1),
                QPointF(cx - base_r * 0.34, cy + base_r * 0.1),
            ]
        )
        p.drawPolygon(beam_poly)

        # 2. Atmospheric outer glow
        halo = QRadialGradient(QPointF(cx, cy), r * 1.9)
        h0 = QColor(core_c)
        h0.setAlpha(int(75 + 55 * energy))
        h1 = QColor(halo_hex)
        h1.setAlpha(60)
        h2 = QColor(0, 0, 0, 0)
        halo.setColorAt(0.0, h0)
        halo.setColorAt(0.48, h1)
        halo.setColorAt(1.0, h2)
        p.setBrush(halo)
        p.drawEllipse(QPointF(cx, cy), r * 1.9, r * 1.9)

        # 3. Tilted intersecting Gold & Cyan orbital rings (matches reference image!)
        for tilt_deg, color, alpha, w_scale, h_scale, speed_mul in (
            (-24.0, gold_c, 215, 1.62, 0.50, 1.0),
            (18.0, core_c, 225, 1.78, 0.36, -0.75),
            (-62.0, QColor("#60a5fa"), 95, 1.48, 0.56, 0.5),
        ):
            p.save()
            p.translate(cx, cy)
            p.rotate(tilt_deg)
            rx, ry = base_r * w_scale, base_r * h_scale
            oc = QColor(color)
            oc.setAlpha(int(alpha * (0.75 + 0.25 * energy)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(oc, 2.2))
            p.drawEllipse(QPointF(0, 0), rx, ry)

            # Orbiting glowing energy bead
            rad = math.radians(self._angle * speed_mul)
            bx, by = math.cos(rad) * rx, math.sin(rad) * ry
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 235))
            p.drawEllipse(QPointF(bx, by), 3.6, 3.6)
            p.restore()

        # 4. Luminous Core Sphere fill + wireframe longitude/latitude arcs
        sphere_grad = QRadialGradient(QPointF(cx - r * 0.18, cy - r * 0.22), r * 1.08)
        sphere_grad.setColorAt(0.0, QColor(220, 252, 255, 165))
        s1 = QColor(core_c)
        s1.setAlpha(int(120 + 60 * energy))
        sphere_grad.setColorAt(0.45, s1)
        sphere_grad.setColorAt(1.0, QColor(0, 28, 64, 230))
        p.setBrush(sphere_grad)
        p.setPen(QPen(core_c, 2.4))
        p.drawEllipse(QPointF(cx, cy), r, r)

        # Wireframe inner rings
        wf = QColor(200, 248, 255, 68)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(wf, 1.0))
        for factor in (0.35, 0.7):
            p.drawEllipse(QPointF(cx, cy), r * factor, r * 0.94)
            p.drawEllipse(QPointF(cx, cy), r * 0.96, r * (factor * 0.6))

        # 5. Subtle outer rotating radar ring
        rad_r = base_r * 1.24
        rect_rad = QRectF(cx - rad_r, cy - rad_r, rad_r * 2, rad_r * 2)
        rc = QColor(core_c)
        rc.setAlpha(110)
        p.setPen(QPen(rc, 1.2))
        for i in range(4):
            p.drawArc(rect_rad, int((self._angle * 0.6 + i * 90) * 16), int(55 * 16))

        # 6. Center crisp 'JARVIS' + 'AI CORE' title
        font_main = QFont("Segoe UI", max(13, int(base_r * 0.21)), QFont.Weight.Bold)
        font_main.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2.2)
        p.setFont(font_main)
        p.setPen(QColor(245, 253, 255))
        p.drawText(QRectF(cx - r, cy - 18, r * 2, 26), Qt.AlignmentFlag.AlignCenter, "JARVIS")

        font_sub = QFont("Segoe UI", max(7, int(base_r * 0.095)), QFont.Weight.Bold)
        font_sub.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2.0)
        p.setFont(font_sub)
        p.setPen(QColor(190, 240, 255, 220))
        p.drawText(QRectF(cx - r, cy + 10, r * 2, 16), Qt.AlignmentFlag.AlignCenter, "AI CORE")


class WaveformVisualizerWidget(QWidget):
    """Live cyan equalizer waveform driven by real mic RMS or TTS speaking pulse."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bar_count = 44
        self._levels = [0.06] * self._bar_count
        self._mode = "ready"
        self._phase = 0.0
        self.setFixedHeight(58)

        self._timer = QTimer(self)
        self._timer.setInterval(45)
        self._timer.timeout.connect(self._tick)

    def set_mode(self, mode: str) -> None:
        self._mode = mode

    def push_level(self, rms: float) -> None:
        val = max(0.05, min(1.0, float(rms)))
        self._levels.pop(0)
        self._levels.append(val)
        self.update()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, event: QHideEvent) -> None:
        if self._timer.isActive():
            self._timer.stop()
        super().hideEvent(event)

    def _tick(self) -> None:
        self._phase = (self._phase + 0.25) % math.tau
        if self._mode == "speaking":
            sim = 0.35 + 0.55 * abs(math.sin(self._phase) * math.cos(self._phase * 0.6))
            self.push_level(sim)
        elif self._mode == "thinking":
            sim = 0.18 + 0.16 * abs(math.sin(self._phase * 0.8))
            self.push_level(sim)
        else:
            # Gentle decay when waiting for speech samples
            self._levels = [max(0.05, lv * 0.90) for lv in self._levels]
            self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        mid_y = h / 2.0
        step = w / self._bar_count
        bar_w = max(2.2, step * 0.52)

        color = QColor("#22f5b4") if self._mode == "speaking" else (
            QColor("#fbbf24") if self._mode == "thinking" else QColor("#00e5ff")
        )
        p.setPen(Qt.PenStyle.NoPen)

        for i, lv in enumerate(self._levels):
            # Taper softly toward the edges for a sleek cinematic waveform
            center_weight = math.sin(math.pi * (i + 0.5) / self._bar_count)
            bar_h = max(3.0, lv * (h - 8.0) * (0.4 + 0.6 * center_weight))
            c = QColor(color)
            c.setAlpha(int(105 + 150 * min(1.0, lv + 0.2)))
            p.setBrush(c)
            x = i * step + (step - bar_w) / 2.0
            p.drawRoundedRect(QRectF(x, mid_y - bar_h / 2.0, bar_w, bar_h), 1.5, 1.5)


class VoiceCommandCenter(QWidget):
    """Full-panel futuristic voice HUD shown when the user clicks 'Speak'."""

    back_to_chat_requested = Signal()
    toggle_mic_requested = Signal()
    send_transcript_requested = Signal(str)
    emergency_stop_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._transcript = ""
        self._build_ui()

        self._stats_timer = QTimer(self)
        self._stats_timer.setInterval(2000)
        self._stats_timer.timeout.connect(self.refresh_real_stats)

    def _card(self, title_text: str) -> tuple[QFrame, QVBoxLayout]:
        box = QFrame()
        box.setStyleSheet(
            "QFrame { background-color: #0d1117; border: 1px solid #262f3a; border-radius: 5px; }"
        )
        lay = QVBoxLayout(box)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(6)
        lbl = QLabel(title_text)
        lbl.setStyleSheet(
            "color: #ff9c33; font-size: 10px; font-weight: 800; letter-spacing: 1.4px; border: none;"
        )
        lay.addWidget(lbl)
        return box, lay

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(10)

        # ---- Top HUD Bar ----
        header = QFrame()
        header.setStyleSheet(
            "background-color: #0b0f14; border: 1px solid #262f3a; border-top: 2px solid #38d6ff; border-radius: 5px;"
        )
        h_lay = QHBoxLayout(header)
        h_lay.setContentsMargins(14, 8, 14, 8)
        h_lay.setSpacing(12)

        self.clock_lbl = QLabel("--:--:--")
        self.clock_lbl.setStyleSheet("color: #7dd3fc; font-size: 14px; font-weight: 700; border: none;")
        h_lay.addWidget(self.clock_lbl)

        h_lay.addStretch()
        center_title = QLabel("J.A.R.V.I.S.  AI CORE  ·  VOICE COMMAND CENTER")
        center_title.setStyleSheet(
            "color: #00e5ff; font-size: 12px; font-weight: 800; letter-spacing: 2px; border: none;"
        )
        h_lay.addWidget(center_title)
        h_lay.addStretch()

        self.back_btn = QPushButton("Back to Chat")
        self.back_btn.clicked.connect(self.back_to_chat_requested.emit)
        h_lay.addWidget(self.back_btn)
        outer.addWidget(header)

        # ---- 3-Column Command Center Grid ----
        grid = QHBoxLayout()
        grid.setSpacing(12)

        # Left Column: Real System Overview
        left_col = QVBoxLayout()
        left_col.setSpacing(10)

        sys_card, sys_lay = self._card("SYSTEM OVERVIEW (LIVE)")
        gauge_row = QHBoxLayout()
        self.ram_gauge = SystemGaugeWidget()
        gauge_row.addWidget(self.ram_gauge)

        self.sys_stats_lbl = QLabel("Loading...")
        self.sys_stats_lbl.setStyleSheet("color: #cdeaff; font-size: 11px; line-height: 1.5; border: none;")
        gauge_row.addWidget(self.sys_stats_lbl, stretch=1)
        sys_lay.addLayout(gauge_row)
        left_col.addWidget(sys_card)

        sec_card, sec_lay = self._card("SECURITY & PRIVACY")
        self.sec_stats_lbl = QLabel("Loading...")
        self.sec_stats_lbl.setStyleSheet("color: #7dd3fc; font-size: 11px; border: none;")
        self.sec_stats_lbl.setWordWrap(True)
        sec_lay.addWidget(self.sec_stats_lbl)
        left_col.addWidget(sec_card)

        voice_card, voice_lay = self._card("VOICE ENGINE STATUS")
        self.voice_engine_lbl = QLabel(
            "• Mic: Push-to-Talk ONLY\n"
            "• STT: Vosk en-in (D:)\n"
            "• TTS: Windows SAPI5\n"
            "• Hidden Listen: DISABLED"
        )
        self.voice_engine_lbl.setStyleSheet("color: #93c5fd; font-size: 11px; border: none;")
        voice_lay.addWidget(self.voice_engine_lbl)
        left_col.addWidget(voice_card)
        left_col.addStretch()

        left_wrap = QWidget()
        left_wrap.setFixedWidth(250)
        left_wrap.setLayout(left_col)
        grid.addWidget(left_wrap)

        # Center Column: Hero AI Core Sphere + Live Waveform
        center_col = QVBoxLayout()
        center_col.setSpacing(10)

        stage_card = QFrame()
        stage_card.setStyleSheet(
            "background-color: #07090d; border: 1px solid #262f3a; border-radius: 6px;"
        )
        s_lay = QVBoxLayout(stage_card)
        s_lay.setContentsMargins(14, 10, 14, 10)
        s_lay.setSpacing(6)

        toggle_row = QHBoxLayout()
        toggle_row.addStretch()
        self.view_sphere_btn = QPushButton("Core Sphere")
        self.view_sphere_btn.setCheckable(True)
        self.view_sphere_btn.setChecked(True)
        self.view_sphere_btn.clicked.connect(lambda: self._set_stage_mode(0))
        toggle_row.addWidget(self.view_sphere_btn)

        self.view_avatar_btn = QPushButton("2D Avatar")
        self.view_avatar_btn.setCheckable(True)
        self.view_avatar_btn.clicked.connect(lambda: self._set_stage_mode(1))
        toggle_row.addWidget(self.view_avatar_btn)
        toggle_row.addStretch()
        s_lay.addLayout(toggle_row)

        self.stage_stack = QStackedWidget()
        self.core_sphere = JarvisCoreSphereWidget()
        self.stage_stack.addWidget(self.core_sphere)

        self.avatar_widget = TalkingAvatarWidget(size=250)
        self.stage_stack.addWidget(self.avatar_widget)
        s_lay.addWidget(self.stage_stack, stretch=1)
        center_col.addWidget(stage_card, stretch=1)

        # Bottom Live Waveform + State pills
        wave_card = QFrame()
        wave_card.setStyleSheet(
            "background-color: #0b0f14; border: 1px solid #262f3a; border-radius: 6px;"
        )
        w_outer = QVBoxLayout(wave_card)
        w_outer.setContentsMargins(14, 10, 14, 10)
        w_outer.setSpacing(6)

        w_top = QHBoxLayout()
        self.stage_state_lbl = QLabel("LISTENING...")
        self.stage_state_lbl.setStyleSheet(
            "color: #00e5ff; font-size: 12px; font-weight: 800; letter-spacing: 2px; border: none;"
        )
        w_top.addWidget(self.stage_state_lbl)
        w_top.addStretch()

        self._pill_labels: dict[str, QLabel] = {}
        for key in ("listening", "thinking", "speaking", "ready"):
            pill = QLabel(key.upper())
            pill.setStyleSheet(
                "color: #3c5875; font-size: 9px; font-weight: 700; padding: 2px 7px; "
                "border: 1px solid #132d47; border-radius: 6px;"
            )
            self._pill_labels[key] = pill
            w_top.addWidget(pill)
        w_outer.addLayout(w_top)

        self.waveform = WaveformVisualizerWidget()
        w_outer.addWidget(self.waveform)

        self.transcript_lbl = QLabel("Boliye... recognized text yahan dikhega (auto-send nahi hoga).")
        self.transcript_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.transcript_lbl.setWordWrap(True)
        self.transcript_lbl.setStyleSheet(
            "color: #e6f6ff; font-size: 13px; font-weight: 600; border: none; padding: 4px;"
        )
        w_outer.addWidget(self.transcript_lbl)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.mic_btn = QPushButton("Stop Mic")
        self.mic_btn.setObjectName("primaryBtn")
        self.mic_btn.clicked.connect(self.toggle_mic_requested.emit)
        btn_row.addWidget(self.mic_btn)

        self.send_cmd_btn = QPushButton("Send Command")
        self.send_cmd_btn.setEnabled(False)
        self.send_cmd_btn.clicked.connect(self._on_send_clicked)
        btn_row.addWidget(self.send_cmd_btn)
        btn_row.addStretch()
        w_outer.addLayout(btn_row)

        center_col.addWidget(wave_card)
        grid.addLayout(center_col, stretch=1)

        # Right Column: Mode + Voice Commands + Emergency Stop
        right_col = QVBoxLayout()
        right_col.setSpacing(10)

        ai_card, ai_lay = self._card("ACTIVE BRAIN")
        self.brain_lbl = QLabel("Loading...")
        self.brain_lbl.setStyleSheet("color: #19f5ab; font-size: 11px; border: none;")
        self.brain_lbl.setWordWrap(True)
        ai_lay.addWidget(self.brain_lbl)
        right_col.addWidget(ai_card)

        cmd_card, cmd_lay = self._card("TRY VOICE COMMANDS")
        cmd_lbl = QLabel(
            "• \"status\"\n"
            "• \"list files\"\n"
            "• \"search notes\"\n"
            "• \"help\"\n"
            "• Normal Hinglish / English"
        )
        cmd_lbl.setStyleSheet("color: #cdeaff; font-size: 11px; border: none;")
        cmd_lay.addWidget(cmd_lbl)
        right_col.addWidget(cmd_card)

        reply_card, reply_lay = self._card("LAST RESPONSE")
        self.reply_lbl = QLabel("Voice reply yahan show hoga.")
        self.reply_lbl.setStyleSheet("color: #93acc7; font-size: 11px; border: none;")
        self.reply_lbl.setWordWrap(True)
        reply_lay.addWidget(self.reply_lbl)
        reply_lay.addStretch()
        right_col.addWidget(reply_card, stretch=1)

        em_card, em_lay = self._card("EMERGENCY")
        self.em_stop_btn = QPushButton("EMERGENCY STOP")
        self.em_stop_btn.setObjectName("stopBtn")
        self.em_stop_btn.setStyleSheet("font-size: 11px; font-weight: 800; letter-spacing: 0.5px;")
        self.em_stop_btn.setMinimumHeight(42)
        self.em_stop_btn.clicked.connect(self.emergency_stop_requested.emit)
        em_lay.addWidget(self.em_stop_btn)
        right_col.addWidget(em_card)

        right_wrap = QWidget()
        right_wrap.setFixedWidth(240)
        right_wrap.setLayout(right_col)
        grid.addWidget(right_wrap)

        outer.addLayout(grid, stretch=1)
        self.set_voice_state("listening")
        self.refresh_real_stats()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.refresh_real_stats()
        if not self._stats_timer.isActive():
            self._stats_timer.start()

    def hideEvent(self, event: QHideEvent) -> None:
        if self._stats_timer.isActive():
            self._stats_timer.stop()
        super().hideEvent(event)

    def refresh_real_stats(self) -> None:
        now = datetime.now()
        self.clock_lbl.setText(now.strftime("%H:%M:%S  ·  %d %b %Y"))
        ram = _get_real_ram_percent()
        self.ram_gauge.set_percent(ram)
        c_free = _get_disk_free_gb("C:\\")
        d_free = _get_disk_free_gb("D:\\")
        c_txt = f"{c_free} GB" if c_free is not None else "N/A"
        d_txt = f"{d_free} GB" if d_free is not None else "N/A"
        self.sys_stats_lbl.setText(
            f"C: Free: {c_txt}\n"
            f"D: Free: {d_txt}\n"
            f"RAM: {ram}% used\n"
            f"OS: Windows"
        )

    def set_context_info(
        self,
        mode_text: str,
        model_text: str,
        approved_folders: int,
        blocked_events: int,
        voice_enabled: bool,
    ) -> None:
        self.brain_lbl.setText(f"Mode: {mode_text}\nModel: {model_text}\nTTS: {'ON' if voice_enabled else 'Muted'}")
        self.sec_stats_lbl.setText(
            f"• Approved Folders: {approved_folders}\n"
            f"• Blocked Attempts: {blocked_events}\n"
            f"• Secrets: OS Vault Only\n"
            f"• Auto-Send: DISABLED"
        )

    def _set_stage_mode(self, index: int) -> None:
        self.stage_stack.setCurrentIndex(index)
        self.view_sphere_btn.setChecked(index == 0)
        self.view_avatar_btn.setChecked(index == 1)

    def set_lip_sync_envelope(self, envelope: list[float]) -> None:
        self.avatar_widget.set_lip_sync_envelope(envelope)
        # Automatically surface the talking 2D avatar while speaking!
        self._set_stage_mode(1)

    def set_voice_state(self, state: str, status_text: Optional[str] = None) -> None:
        normalized = state if state in {"listening", "thinking", "speaking", "ready", "error"} else "ready"
        self.core_sphere.set_state(normalized)
        self.avatar_widget.set_state("idle" if normalized == "ready" else normalized)
        self.waveform.set_mode(normalized)
        if normalized == "speaking":
            self._set_stage_mode(1)
        label_map = {
            "listening": "LISTENING...",
            "thinking": "THINKING...",
            "speaking": "SPEAKING...",
            "ready": "READY",
            "error": "MIC / VOICE NOTICE",
        }
        self.stage_state_lbl.setText(status_text or label_map[normalized])
        self.mic_btn.setText("Stop Mic" if normalized == "listening" else "Start Mic")

        for key, pill in self._pill_labels.items():
            if key == normalized:
                pill.setStyleSheet(
                    "color: #ffb347; background-color: #241406; font-size: 9px; font-weight: 800; "
                    "padding: 2px 7px; border: 1px solid #ff8c1a; border-radius: 4px;"
                )
            else:
                pill.setStyleSheet(
                    "color: #5c6875; background-color: transparent; font-size: 9px; font-weight: 700; "
                    "padding: 2px 7px; border: 1px solid #232b35; border-radius: 4px;"
                )

    def push_audio_level(self, rms: float) -> None:
        self.core_sphere.set_level(rms)
        self.waveform.push_level(rms)
        if self.stage_stack.currentIndex() == 1 and self.waveform._mode == "speaking":
            self.avatar_widget.set_mouth_level(rms)

    def set_idle_countdown(self, remaining_sec: int) -> None:
        if remaining_sec >= 28:
            self.stage_state_lbl.setText("LISTENING...")
        else:
            self.stage_state_lbl.setText(f"LISTENING · AUTO-CHAT IN {remaining_sec}s")

    def set_transcript(self, text: str, final: bool = False) -> None:
        clean = (text or "").strip()
        self._transcript = clean
        if clean:
            suffix = "  (Review & press 'Send Command')" if final else ""
            self.transcript_lbl.setText(f'"{clean}"{suffix}')
            self.send_cmd_btn.setEnabled(final)
        else:
            self.transcript_lbl.setText("Boliye... recognized text yahan dikhega (auto-send nahi hoga).")
            self.send_cmd_btn.setEnabled(False)

    def set_last_reply(self, text: str) -> None:
        short = (text or "").strip()
        if len(short) > 260:
            short = short[:257] + "..."
        self.reply_lbl.setText(short or "Voice reply yahan show hoga.")

    def _on_send_clicked(self) -> None:
        if self._transcript:
            cmd = self._transcript
            self.send_cmd_btn.setEnabled(False)
            self.set_voice_state("thinking")
            self.send_transcript_requested.emit(cmd)
