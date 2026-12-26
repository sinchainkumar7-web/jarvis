"""Clearly fictional 2D holographic talking avatar widget (100% offline, ₹0).

SECURITY & ETHICS:
- Stylized sci-fi holographic AI character — does NOT imitate any real person.
- Pure QPainter (~25 FPS) so it runs smoothly on Intel HD Graphics with 0% CPU when hidden.
- Lip-syncs to real WAV audio RMS envelope when provided (or syllable fallback during TTS).
"""

from __future__ import annotations

import math
import random

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QHideEvent,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QRadialGradient,
    QShowEvent,
)
from PySide6.QtWidgets import QWidget

from core.lip_sync import FRAME_MS, amplitude_to_viseme


class TalkingAvatarWidget(QWidget):
    """Sleek fictional 2D cyber-holographic AI avatar with blink, bob & lip-sync."""

    def __init__(self, size: int = 230, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = "idle"  # "idle", "listening", "thinking", "speaking", "error"
        self._mouth_open = 0.0
        self._viseme = 0
        self._envelope: list[float] = []
        self._env_idx = 0
        self._phase = 0.0
        self._blink_countdown = 70
        self._blink_progress = 0.0
        self._blinking = False
        self._rng = random.Random(42)

        self.setMinimumSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        self._timer = QTimer(self)
        self._timer.setInterval(FRAME_MS)  # 25 FPS
        self._timer.timeout.connect(self._tick)

    def set_state(self, state: str) -> None:
        self._state = state if state in {"idle", "listening", "thinking", "speaking", "error"} else "idle"
        if self._state != "speaking":
            self._envelope = []
            self._env_idx = 0
        self.update()

    def set_lip_sync_envelope(self, envelope: list[float]) -> None:
        self._envelope = list(envelope or [])
        self._env_idx = 0
        if self._envelope:
            self._state = "speaking"

    def set_mouth_level(self, level: float) -> None:
        self._mouth_open = max(0.0, min(1.0, float(level)))
        self._viseme = amplitude_to_viseme(self._mouth_open)
        self.update()

    def stop_animation(self) -> None:
        if self._timer.isActive():
            self._timer.stop()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, event: QHideEvent) -> None:
        self.stop_animation()
        super().hideEvent(event)

    def _tick(self) -> None:
        self._phase = (self._phase + 0.09) % math.tau

        if self._blinking:
            self._blink_progress += 0.34
            if self._blink_progress >= 2.0:
                self._blinking = False
                self._blink_progress = 0.0
                self._blink_countdown = self._rng.randint(60, 125)
        else:
            self._blink_countdown -= 1
            if self._blink_countdown <= 0:
                self._blinking = True
                self._blink_progress = 0.0

        if self._state == "speaking":
            if self._envelope and self._env_idx < len(self._envelope):
                target = self._envelope[self._env_idx]
                self._env_idx += 1
            elif self._envelope:
                self._env_idx = 0
                target = self._envelope[0]
            else:
                target = 0.25 + 0.55 * abs(math.sin(self._phase * 2.1) * math.cos(self._phase * 0.9))
            self._mouth_open = self._mouth_open * 0.35 + target * 0.65
        else:
            self._mouth_open *= 0.72

        self._viseme = amplitude_to_viseme(self._mouth_open)
        self.update()

    def _palette(self) -> tuple[QColor, QColor]:
        if self._state == "speaking":
            return QColor("#22f5b4"), QColor("#00d4ff")
        if self._state == "listening":
            return QColor("#00e5ff"), QColor("#fbbf24")
        if self._state == "thinking":
            return QColor("#fbbf24"), QColor("#38bdf8")
        if self._state == "error":
            return QColor("#ff5c77"), QColor("#ff9e00")
        return QColor("#00d4ff"), QColor("#0284c7")

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        w, h = float(self.width()), float(self.height())
        cx = w / 2.0
        scale = min(w, h) / 240.0
        bob_y = math.sin(self._phase * 0.9) * (2.4 * scale)
        cy = h / 2.0 - 10.0 * scale + bob_y

        primary, secondary = self._palette()
        pulse = 0.5 + 0.5 * math.sin(self._phase * 1.4)

        # 1. Outer holographic portal rings
        ring_r = min(w, h) * 0.44
        aura = QRadialGradient(QPointF(cx, h / 2.0), ring_r * 1.18)
        aura.setColorAt(0.0, QColor(primary.red(), primary.green(), primary.blue(), int(50 + 30 * pulse)))
        aura.setColorAt(0.60, QColor(secondary.red(), secondary.green(), secondary.blue(), 22))
        aura.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(aura)
        p.drawEllipse(QPointF(cx, h / 2.0), ring_r * 1.18, ring_r * 1.18)

        # Rotating accent arc outside ring
        p.setBrush(Qt.BrushStyle.NoBrush)
        outer_arc_r = ring_r * 1.05
        arc_rect = QRectF(cx - outer_arc_r, h / 2.0 - outer_arc_r, outer_arc_r * 2, outer_arc_r * 2)
        rot = int((self._phase * 28.0) * 16)
        p.setPen(QPen(QColor(primary.red(), primary.green(), primary.blue(), 145), 1.8 * scale))
        p.drawArc(arc_rect, rot, int(72 * 16))
        p.drawArc(arc_rect, rot + int(180 * 16), int(72 * 16))

        p.setPen(QPen(QColor(primary.red(), primary.green(), primary.blue(), 165), 1.6 * scale))
        p.drawEllipse(QPointF(cx, h / 2.0), ring_r, ring_r)

        clip = QPainterPath()
        clip.addEllipse(QPointF(cx, h / 2.0), ring_r - 2.0 * scale, ring_r - 2.0 * scale)
        p.setClipPath(clip)

        # Subtle dark backdrop inside circle
        p.fillRect(QRectF(0, 0, w, h), QColor(2, 8, 18, 235))

        # 2. Angular holographic armor/collar shoulders
        sh_y = cy + 68.0 * scale
        sh_path = QPainterPath()
        sh_path.moveTo(cx - 88.0 * scale, h + 10.0)
        sh_path.lineTo(cx - 72.0 * scale, sh_y + 4.0 * scale)
        sh_path.lineTo(cx - 32.0 * scale, sh_y - 16.0 * scale)
        sh_path.lineTo(cx - 14.0 * scale, sh_y - 6.0 * scale)
        sh_path.lineTo(cx + 14.0 * scale, sh_y - 6.0 * scale)
        sh_path.lineTo(cx + 32.0 * scale, sh_y - 16.0 * scale)
        sh_path.lineTo(cx + 72.0 * scale, sh_y + 4.0 * scale)
        sh_path.lineTo(cx + 88.0 * scale, h + 10.0)
        sh_path.closeSubpath()

        suit_grad = QLinearGradient(QPointF(cx, sh_y - 18.0 * scale), QPointF(cx, h))
        suit_grad.setColorAt(0.0, QColor(8, 34, 66, 235))
        suit_grad.setColorAt(1.0, QColor(2, 8, 20, 250))
        p.setBrush(suit_grad)
        p.setPen(QPen(primary, 1.6 * scale))
        p.drawPath(sh_path)

        # Tech shoulder seam lines
        seam_pen = QPen(QColor(primary.red(), primary.green(), primary.blue(), 110), 1.1 * scale)
        p.setPen(seam_pen)
        p.drawLine(QPointF(cx - 32.0 * scale, sh_y - 14.0 * scale), QPointF(cx - 48.0 * scale, h))
        p.drawLine(QPointF(cx + 32.0 * scale, sh_y - 14.0 * scale), QPointF(cx + 48.0 * scale, h))

        # Mini diamond Arc Reactor emblem on chest
        em_cy = sh_y + 18.0 * scale
        diamond = QPainterPath()
        diamond.moveTo(cx, em_cy - 8.5 * scale)
        diamond.lineTo(cx + 8.5 * scale, em_cy)
        diamond.lineTo(cx, em_cy + 8.5 * scale)
        diamond.lineTo(cx - 8.5 * scale, em_cy)
        diamond.closeSubpath()
        p.setBrush(QColor(primary.red(), primary.green(), primary.blue(), int(155 + 95 * pulse)))
        p.setPen(QPen(QColor(235, 252, 255), 1.1 * scale))
        p.drawPath(diamond)

        # Neck
        p.setBrush(QColor(9, 34, 64, 230))
        p.setPen(QPen(QColor(primary.red(), primary.green(), primary.blue(), 110), 1.1 * scale))
        p.drawRect(QRectF(cx - 14.0 * scale, cy + 36.0 * scale, 28.0 * scale, 28.0 * scale))

        # 3. Sculpted angular cyber-face contour (tapered jaw, NOT an egg!)
        face = QPainterPath()
        face.moveTo(cx, cy - 58.0 * scale)
        face.lineTo(cx + 34.0 * scale, cy - 48.0 * scale)
        face.lineTo(cx + 43.0 * scale, cy - 16.0 * scale)
        face.lineTo(cx + 38.0 * scale, cy + 16.0 * scale)
        face.lineTo(cx + 18.0 * scale, cy + 41.0 * scale)
        face.lineTo(cx, cy + 47.0 * scale)
        face.lineTo(cx - 18.0 * scale, cy + 41.0 * scale)
        face.lineTo(cx - 38.0 * scale, cy + 16.0 * scale)
        face.lineTo(cx - 43.0 * scale, cy - 16.0 * scale)
        face.lineTo(cx - 34.0 * scale, cy - 48.0 * scale)
        face.closeSubpath()

        face_grad = QRadialGradient(QPointF(cx, cy - 14.0 * scale), 66.0 * scale)
        face_grad.setColorAt(0.0, QColor(36, 118, 168, 225))
        face_grad.setColorAt(0.55, QColor(10, 40, 78, 238))
        face_grad.setColorAt(1.0, QColor(3, 14, 34, 248))
        p.setBrush(face_grad)
        p.setPen(QPen(primary, 1.9 * scale))
        p.drawPath(face)

        # Subtle holographic brow/cheek facet lines (clearly fictional AI)
        facet_pen = QPen(QColor(primary.red(), primary.green(), primary.blue(), 75), 1.0 * scale)
        p.setPen(facet_pen)
        p.drawLine(QPointF(cx - 36.0 * scale, cy + 6.0 * scale), QPointF(cx - 16.0 * scale, cy + 18.0 * scale))
        p.drawLine(QPointF(cx + 36.0 * scale, cy + 6.0 * scale), QPointF(cx + 16.0 * scale, cy + 18.0 * scale))
        p.drawLine(QPointF(cx - 24.0 * scale, cy - 48.0 * scale), QPointF(cx, cy - 34.0 * scale))
        p.drawLine(QPointF(cx + 24.0 * scale, cy - 48.0 * scale), QPointF(cx, cy - 34.0 * scale))

        # Sleek swept futuristic crest / cyber-hair spikes (no swim cap!)
        crest = QPainterPath()
        crest.moveTo(cx - 43.0 * scale, cy - 18.0 * scale)
        crest.lineTo(cx - 48.0 * scale, cy - 44.0 * scale)
        crest.lineTo(cx - 28.0 * scale, cy - 64.0 * scale)
        crest.lineTo(cx - 4.0 * scale, cy - 72.0 * scale)
        crest.lineTo(cx + 24.0 * scale, cy - 66.0 * scale)
        crest.lineTo(cx + 46.0 * scale, cy - 48.0 * scale)
        crest.lineTo(cx + 43.0 * scale, cy - 18.0 * scale)
        crest.lineTo(cx + 32.0 * scale, cy - 42.0 * scale)
        crest.lineTo(cx, cy - 47.0 * scale)
        crest.lineTo(cx - 32.0 * scale, cy - 42.0 * scale)
        crest.closeSubpath()
        p.setBrush(QColor(4, 16, 36, 250))
        p.setPen(QPen(secondary, 1.4 * scale))
        p.drawPath(crest)

        # Glowing side ear-com telemetry modules
        for side in (-1, 1):
            ex = cx + side * 45.0 * scale
            p.setBrush(QColor(primary.red(), primary.green(), primary.blue(), int(125 + 85 * pulse)))
            p.setPen(QPen(QColor(225, 252, 255), 1.0 * scale))
            p.drawRoundedRect(QRectF(ex - 3.5 * scale, cy - 18.0 * scale, 7.0 * scale, 24.0 * scale), 3.0 * scale, 3.0 * scale)

        # 4. Expressive glowing eyes + natural blink
        blink_amt = 1.0 - abs(1.0 - self._blink_progress) if self._blinking else 0.0
        eye_open_h = max(1.4 * scale, 8.2 * scale * (1.0 - blink_amt * 0.92))
        eye_y = cy - 12.0 * scale
        brow_offset = -2.2 * scale if self._state in {"listening", "speaking"} else (2.0 * scale if self._state == "thinking" else 0.0)

        for side in (-1, 1):
            ex = cx + side * 17.5 * scale
            # Sharp futuristic brow line
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(210, 248, 255, 210), 1.8 * scale, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(
                QPointF(ex - side * 9.0 * scale, eye_y - 10.0 * scale + brow_offset * 0.6),
                QPointF(ex + side * 10.0 * scale, eye_y - 13.0 * scale + brow_offset),
            )
            # Sleek almond glowing eye
            p.setPen(QPen(primary, 1.3 * scale))
            p.setBrush(QColor(2, 16, 36, 245))
            p.drawRoundedRect(
                QRectF(ex - 9.5 * scale, eye_y - eye_open_h * 0.5, 19.0 * scale, eye_open_h),
                eye_open_h * 0.48,
                eye_open_h * 0.48,
            )
            if eye_open_h > 3.0 * scale:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(primary)
                p.drawEllipse(QPointF(ex, eye_y), 3.8 * scale, min(3.6 * scale, eye_open_h * 0.44))
                p.setBrush(QColor(245, 253, 255))
                p.drawEllipse(QPointF(ex - 1.1 * scale, eye_y - 1.1 * scale), 1.3 * scale, 1.3 * scale)

        # Clean minimal nose bridge
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(195, 244, 255, 125), 1.2 * scale, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(cx, cy - 3.0 * scale), QPointF(cx, cy + 10.0 * scale))
        p.drawLine(QPointF(cx - 3.5 * scale, cy + 11.5 * scale), QPointF(cx + 3.5 * scale, cy + 11.5 * scale))

        # 5. Sleek holographic lip-sync mouth (visemes 0..3)
        mouth_y = cy + 25.0 * scale
        if self._viseme == 0:
            m_path = QPainterPath()
            m_path.moveTo(cx - 13.0 * scale, mouth_y - 0.5 * scale)
            m_path.quadTo(cx, mouth_y + 4.0 * scale, cx + 13.0 * scale, mouth_y - 0.5 * scale)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(225, 252, 255, 230), 1.8 * scale, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawPath(m_path)
        else:
            mh = (2.8 + self._mouth_open * 9.5) * scale
            mw = (11.5 + self._viseme * 1.8) * scale
            # Crisp dark mouth interior + neon cyan lip outline + vocal core bars
            p.setPen(QPen(QColor(225, 253, 255, 220), 1.4 * scale))
            p.setBrush(QColor(4, 28, 52, 225))
            p.drawRoundedRect(QRectF(cx - mw, mouth_y - mh * 0.5, mw * 2, mh), mh * 0.45, mh * 0.45)

            # Inner glowing voice-sync bars matching lip openness
            p.setPen(Qt.PenStyle.NoPen)
            for i in range(-2, 3):
                bx = cx + i * (4.2 * scale)
                bar_h = max(1.6 * scale, mh * (0.72 - abs(i) * 0.14))
                c = QColor(primary)
                c.setAlpha(int(180 + 70 * self._mouth_open))
                p.setBrush(c)
                p.drawRoundedRect(QRectF(bx - 1.2 * scale, mouth_y - bar_h * 0.5, 2.4 * scale, bar_h), 1.0, 1.0)

        # 6. Subtle holographic scanlines overlay
        p.setPen(QPen(QColor(0, 229, 255, 16), 1.0))
        step = max(5, int(6 * scale))
        for y in range(0, int(h), step):
            p.drawLine(0, y, int(w), y)
