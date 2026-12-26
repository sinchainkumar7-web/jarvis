"""Lightweight QPainter-based holographic JARVIS HUD animations.

Inspired by multi-layered concentric electric-blue/cyan radar HUD rings.
Designed to be CPU-friendly on Intel HD Graphics (~25 FPS, 0% CPU when hidden).
"""

from __future__ import annotations

import math

from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRectF,
    Qt,
    QTimer,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QHideEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QRadialGradient,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QWidget,
)

# Color palettes tied directly to real JARVIS states.
_STATE_COLORS: dict[str, tuple[str, str, str, float]] = {
    # state: (core_cyan_hex, electric_blue_hex, deep_glow_hex, speed_deg_per_tick)
    "idle": ("#5ce1ff", "#0ea5e9", "#0b3b5e", 0.72),
    "online": ("#38d6ff", "#10b981", "#064e3b", 0.95),
    "local": ("#7ce8ff", "#0284c7", "#0c3552", 0.88),
    "busy": ("#ffbe66", "#ff8c1a", "#6b3105", 3.3),
    "offline": ("#8d99a6", "#475569", "#1e293b", 0.25),
    "error": ("#fca5a5", "#dc2626", "#7f1d1d", 2.0),
}


class ArcReactorWidget(QWidget):
    """Multi-layered holographic concentric HUD ring with ticks & glowing core."""

    def __init__(
        self,
        size: int = 84,
        show_label: bool = False,
        label_text: str = "JARVIS",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._state = "idle"
        self._show_label = show_label
        self._label_text = label_text
        self._angle_outer = 0.0
        self._angle_ticks = 0.0
        self._angle_inner = 0.0
        self._phase = 0.0

        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        self._timer = QTimer(self)
        self._timer.setInterval(40)  # ~25 FPS: crisp, smooth, low CPU
        self._timer.timeout.connect(self._tick)

    def set_state(self, state: str) -> None:
        normalized = state if state in _STATE_COLORS else "idle"
        if normalized != self._state:
            self._state = normalized
            self.update()

    def current_state(self) -> str:
        return self._state

    def start_animation(self) -> None:
        if not self._timer.isActive():
            self._timer.start()

    def stop_animation(self) -> None:
        if self._timer.isActive():
            self._timer.stop()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.start_animation()

    def hideEvent(self, event: QHideEvent) -> None:
        self.stop_animation()
        super().hideEvent(event)

    def _tick(self) -> None:
        _, _, _, speed = _STATE_COLORS[self._state]
        self._angle_outer = (self._angle_outer + speed) % 360.0
        self._angle_ticks = (self._angle_ticks - speed * 0.65) % 360.0
        self._angle_inner = (self._angle_inner + speed * 1.4) % 360.0
        pulse_step = 0.14 if self._state == "busy" else 0.065
        self._phase = (self._phase + pulse_step) % math.tau
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        cyan_hex, blue_hex, glow_hex, _ = _STATE_COLORS[self._state]
        cyan = QColor(cyan_hex)
        blue = QColor(blue_hex)
        glow = QColor(glow_hex)

        w = float(self.width())
        h = float(self.height())
        cx, cy = w / 2.0, h / 2.0
        radius = min(w, h) / 2.0 - 4.0
        pulse = 0.5 + 0.5 * math.sin(self._phase)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        # 1. Deep radial electric-blue atmospheric halo
        bg_grad = QRadialGradient(QPointF(cx, cy), radius * 1.02)
        g0 = QColor(blue)
        g0.setAlpha(int(48 + 26 * pulse))
        g1 = QColor(glow)
        g1.setAlpha(int(72 + 25 * pulse))
        g2 = QColor(0, 0, 0, 0)
        bg_grad.setColorAt(0.0, g2)
        bg_grad.setColorAt(0.42, g0)
        bg_grad.setColorAt(0.76, g1)
        bg_grad.setColorAt(1.0, g2)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(bg_grad))
        painter.drawEllipse(QPointF(cx, cy), radius, radius)

        # 2. Outer gunmetal armor rim + thick notched segmented blue-cyan arcs
        r_outer = radius * 0.97
        rect_outer = QRectF(cx - r_outer, cy - r_outer, r_outer * 2, r_outer * 2)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#334150"), max(1.1, radius * 0.02)))
        painter.drawEllipse(QPointF(cx, cy), r_outer, r_outer)

        # Thick notched segmented outer collar blocks (signature bottom-left JARVIS ring)
        r_block = radius * 0.87
        rect_block = QRectF(cx - r_block, cy - r_block, r_block * 2, r_block * 2)
        block_w = max(3.2, radius * (0.115 if radius >= 48 else 0.09))
        seg_col = QColor(blue)
        seg_col.setAlpha(int(180 + 45 * pulse))
        painter.setPen(QPen(seg_col, block_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        for start_deg, span_deg in ((22.0, 96.0), (140.0, 86.0), (246.0, 92.0)):
            painter.drawArc(rect_block, int((self._angle_outer + start_deg) * 16), int(span_deg * 16))

        # Crisp cyan highlight arc sweeping inside the thick collar
        r_hi = radius * 0.90
        rect_hi = QRectF(cx - r_hi, cy - r_hi, r_hi * 2, r_hi * 2)
        hi_col = QColor(cyan)
        hi_col.setAlpha(int(205 + 45 * pulse))
        painter.setPen(QPen(hi_col, max(1.4, radius * 0.026), Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        for offset in (30.0, 210.0):
            painter.drawArc(rect_hi, int((-self._angle_outer * 0.7 + offset) * 16), int(68 * 16))

        # Subtle warm amber micro-arc accent
        amber_accent = QColor("#ff9c33" if self._state != "error" else "#ef4444")
        amber_accent.setAlpha(210 if self._state == "busy" else 135)
        painter.setPen(QPen(amber_accent, max(1.2, radius * 0.022), Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        painter.drawArc(rect_outer, int((self._angle_ticks * 0.8 + 115.0) * 16), int(38 * 16))

        white_flare = QColor(235, 250, 255, int(190 + 60 * pulse))

        # 3. Secondary smooth ring + glowing segmented equalizer blocks
        r_mid1 = radius * 0.76
        mid_col = QColor(cyan)
        mid_col.setAlpha(135)
        painter.setPen(QPen(mid_col, max(1.0, radius * 0.015)))
        painter.drawEllipse(QPointF(cx, cy), r_mid1, r_mid1)

        if radius >= 48:
            # Fine radial bevel notches hugging the outer ring
            block_r = radius * 0.78
            block_len = radius * 0.05
            for i in range(18):
                deg = self._angle_outer * 0.8 + i * 7.5 + 122.0
                self._draw_tick(painter, cx, cy, block_r, block_len, deg, cyan, 180, max(1.4, radius * 0.02))
                if i < 10:
                    self._draw_tick(painter, cx, cy, block_r, block_len, deg + 185.0, blue, 155, max(1.4, radius * 0.019))

        # 4. Fine precision radar tick ring (60 ticks rotating counter-clockwise)
        r_ticks = radius * 0.67
        tick_count = 60 if radius >= 50 else 24
        for i in range(tick_count):
            deg = self._angle_ticks + i * (360.0 / tick_count)
            is_major = (i % 5 == 0)
            t_len = radius * (0.068 if is_major else 0.036)
            t_col = cyan if is_major else blue
            t_alpha = 215 if is_major else 120
            t_width = max(1.1, radius * (0.018 if is_major else 0.01))
            self._draw_tick(painter, cx, cy, r_ticks, t_len, deg, t_col, t_alpha, t_width)

        # 5. Thin inner dashed telemetry ring
        r_dash = radius * 0.57
        rect_dash = QRectF(cx - r_dash, cy - r_dash, r_dash * 2, r_dash * 2)
        dash_col = QColor(cyan)
        dash_col.setAlpha(140)
        painter.setPen(QPen(dash_col, max(1.0, radius * 0.015), Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        dash_segments = 12 if radius >= 48 else 6
        step = 360.0 / dash_segments
        for i in range(dash_segments):
            painter.drawArc(rect_dash, int((self._angle_inner + i * step) * 16), int(step * 0.56 * 16))

        # 6. Double glowing inner core ring
        r_core = radius * (0.46 if self._show_label else 0.42)
        rect_core = QRectF(cx - r_core, cy - r_core, r_core * 2, r_core * 2)

        # Soft halo behind core ring
        core_halo = QColor(cyan)
        core_halo.setAlpha(int(65 + 45 * pulse))
        painter.setPen(QPen(core_halo, max(4.0, radius * 0.085)))
        painter.drawEllipse(QPointF(cx, cy), r_core, r_core)

        # Crisp core ring
        core_bright = QColor(cyan)
        core_bright.setAlpha(int(210 + 45 * pulse))
        painter.setPen(QPen(core_bright, max(1.6, radius * 0.028)))
        painter.drawEllipse(QPointF(cx, cy), r_core, r_core)

        # Bright rotating inner highlight arc
        painter.setPen(QPen(white_flare, max(1.3, radius * 0.02), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(rect_core, int((-self._angle_inner * 1.2) * 16), int(105 * 16))

        # 7. Dark inner center disc + optional futuristic 'JARVIS' label or small core dot
        inner_fill = QRadialGradient(QPointF(cx, cy), r_core)
        c_center = QColor(blue)
        c_center.setAlpha(int(48 + 30 * pulse))
        c_edge = QColor(0, 6, 18, 225)
        inner_fill.setColorAt(0.0, c_center)
        inner_fill.setColorAt(1.0, c_edge)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(inner_fill))
        painter.drawEllipse(QPointF(cx, cy), r_core * 0.96, r_core * 0.96)

        if self._show_label and radius >= 55:
            font_size = max(10, int(radius * 0.13))
            font = QFont("Segoe UI", font_size)
            font.setBold(True)
            font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, max(1.5, radius * 0.024))
            painter.setFont(font)

            # Subtle text glow
            glow_txt = QColor(cyan)
            glow_txt.setAlpha(int(95 + 55 * pulse))
            painter.setPen(glow_txt)
            text_rect = QRectF(cx - r_core, cy - font_size, r_core * 2, font_size * 2)
            painter.drawText(text_rect.translated(0, 0.8), Qt.AlignmentFlag.AlignCenter, self._label_text)

            painter.setPen(QColor(240, 252, 255))
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, self._label_text)
        else:
            # Small glowing energy center dot for compact sidebar orb
            dot_r = radius * (0.14 + 0.03 * pulse)
            painter.setBrush(QColor(cyan_hex))
            painter.drawEllipse(QPointF(cx, cy), dot_r, dot_r)
            painter.setBrush(QColor(240, 252, 255, 225))
            painter.drawEllipse(QPointF(cx, cy), dot_r * 0.45, dot_r * 0.45)

    @staticmethod
    def _draw_tick(
        painter: QPainter,
        cx: float,
        cy: float,
        r_inner: float,
        length: float,
        deg: float,
        color: QColor,
        alpha: int,
        width: float,
    ) -> None:
        rad = math.radians(deg)
        x1 = cx + math.cos(rad) * r_inner
        y1 = cy + math.sin(rad) * r_inner
        x2 = cx + math.cos(rad) * (r_inner + length)
        y2 = cy + math.sin(rad) * (r_inner + length)
        c = QColor(color)
        c.setAlpha(alpha)
        painter.setPen(QPen(c, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))


class _BouncingDotsWidget(QWidget):
    """Three glowing cyan dots that bounce sequentially while JARVIS thinks."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(46, 18)
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(45)
        self._timer.timeout.connect(self._tick)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, event: QHideEvent) -> None:
        if self._timer.isActive():
            self._timer.stop()
        super().hideEvent(event)

    def _tick(self) -> None:
        self._phase = (self._phase + 0.24) % math.tau
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        for i in range(3):
            wave = max(0.0, math.sin(self._phase - i * 0.9))
            cx = 9.0 + i * 14.0
            cy = 11.0 - wave * 4.5
            r = 2.8 + wave * 1.1
            color = QColor("#ff9c33") if i == 1 else QColor("#38d6ff")
            color.setAlpha(int(110 + 145 * wave))
            painter.setBrush(color)
            painter.drawEllipse(QPointF(cx, cy), r, r)


class TypingIndicatorWidget(QFrame):
    """Compact animated 'JARVIS is processing...' chat bubble."""

    def __init__(self, label_text: str = "JARVIS is thinking", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("typingBubble")
        self.setMaximumWidth(280)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)

        lbl = QLabel(label_text)
        lbl.setStyleSheet("color: #ffb347; font-size: 12px; font-weight: 700;")
        self._dots = _BouncingDotsWidget(self)

        layout.addWidget(lbl)
        layout.addWidget(self._dots)
        layout.addStretch()

    def stop(self) -> None:
        self._dots.hide()


def animate_fade_in(widget: QWidget, duration_ms: int = 220) -> None:
    """Smoothly fade a newly added widget in, then remove the graphics effect."""
    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(0.0)
    widget.setGraphicsEffect(effect)

    anim = QPropertyAnimation(effect, b"opacity", widget)
    anim.setDuration(duration_ms)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _cleanup() -> None:
        if widget.graphicsEffect() is effect:
            widget.setGraphicsEffect(None)

    anim.finished.connect(_cleanup)
    widget._jarvis_fade_anim = anim  # type: ignore[attr-defined]
    anim.start()
