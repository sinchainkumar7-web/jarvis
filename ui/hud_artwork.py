"""Custom QPainter HUD artwork for the tactical gunmetal JARVIS desktop stage.

Includes:
- BlueprintArmorBustWidget: Original, clearly fictional cyber-armor wireframe
  bust with glowing ice-cyan eyes, subtle crimson/amber collar telemetry lines,
  and an animated spinning chest Arc Reactor synced to real assistant status.
- SegmentedGaugeDialWidget: Multi-layer amber/crimson + steel + cyan segmented
  radar arc dial driven by REAL Windows RAM usage %.
- MiniRadarDialWidget: Compact concentric wireframe radar sweep dial.

Engineered for Intel HD Graphics (~25 FPS, pauses automatically in hideEvent).
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QHideEvent,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPolygonF,
    QRadialGradient,
    QShowEvent,
)
from PySide6.QtWidgets import QWidget

# State -> (cyan_accent, reactor_core, secondary_accent, speed_deg, label)
_BUST_STATES: dict[str, tuple[str, str, str, float, str]] = {
    "idle": ("#38d6ff", "#8beeff", "#c02626", 0.9, "SYSTEM STANDBY"),
    "online": ("#38d6ff", "#5effc8", "#c02626", 1.25, "ONLINE READY"),
    "local": ("#38d6ff", "#7dd3fc", "#d97706", 1.05, "LOCAL SAFE MODE"),
    "busy": ("#ffaa44", "#ffe4a3", "#ff8c1a", 3.6, "PROCESSING REQUEST"),
    "offline": ("#64748b", "#94a3b8", "#475569", 0.3, "OFFLINE SAFE MODE"),
    "error": ("#ef4444", "#fca5a5", "#dc2626", 2.3, "ATTENTION REQUIRED"),
}


class BlueprintArmorBustWidget(QWidget):
    """Original fictional cyber-armor blueprint bust with live chest Arc Reactor."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = "idle"
        self._angle = 0.0
        self._phase = 0.0
        self.setMinimumSize(300, 310)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        self._timer = QTimer(self)
        self._timer.setInterval(40)  # ~25 FPS
        self._timer.timeout.connect(self._tick)

    def set_state(self, state: str) -> None:
        norm = state if state in _BUST_STATES else "idle"
        if norm != self._state:
            self._state = norm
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
        _, _, _, speed, _ = _BUST_STATES[self._state]
        self._angle = (self._angle + speed) % 360.0
        step = 0.16 if self._state == "busy" else 0.06
        self._phase = (self._phase + step) % math.tau
        self.update()

    @staticmethod
    def _mirror_poly(cx: float, cy: float, scale: float, pts: list[tuple[float, float]]) -> QPolygonF:
        """Build a symmetric closed polygon from normalized right-side coordinates."""
        full: list[QPointF] = [QPointF(cx + x * scale, cy + y * scale) for x, y in pts]
        for x, y in reversed(pts):
            if x > 0.001:
                full.append(QPointF(cx - x * scale, cy + y * scale))
        return QPolygonF(full)

    def paintEvent(self, _event: QPaintEvent) -> None:
        cyan_hex, core_hex, collar_hex, _, status_label = _BUST_STATES[self._state]
        cyan = QColor(cyan_hex)
        core = QColor(core_hex)
        collar = QColor(collar_hex)
        pulse = 0.5 + 0.5 * math.sin(self._phase)

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        w, h = float(self.width()), float(self.height())
        cx = w / 2.0
        cy = h * 0.48
        scale = min(w * 0.92, h * 0.96) / 2.25

        # 1. Subtle obsidian vignette & radial cyan backdrop behind bust
        halo = QRadialGradient(QPointF(cx, cy + scale * 0.34), scale * 1.15)
        h0 = QColor(cyan)
        h0.setAlpha(int(36 + 18 * pulse))
        halo.setColorAt(0.0, h0)
        halo.setColorAt(0.55, QColor(12, 22, 32, 30))
        halo.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo)
        p.drawEllipse(QPointF(cx, cy + scale * 0.12), scale * 1.25, scale * 1.12)

        # 2. Corner HUD reticle brackets + blueprint horizontal ticks
        brk_c = QColor("#2c3846")
        p.setPen(QPen(brk_c, 1.4))
        bl = 14.0
        pad = 6.0
        for sx, sy, dx, dy in (
            (pad, pad, 1, 1),
            (w - pad, pad, -1, 1),
            (pad, h - pad, 1, -1),
            (w - pad, h - pad, -1, -1),
        ):
            p.drawLine(QPointF(sx, sy), QPointF(sx + bl * dx, sy))
            p.drawLine(QPointF(sx, sy), QPointF(sx, sy + bl * dy))

        # Subtle center blueprint crosshair axes
        axis_c = QColor(cyan.red(), cyan.green(), cyan.blue(), 28)
        p.setPen(QPen(axis_c, 1.0, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(cx, pad + 8), QPointF(cx, h - 26))
        p.drawLine(QPointF(pad + 18, cy + scale * 0.35), QPointF(w - pad - 18, cy + scale * 0.35))

        # 3. Armor Shoulders & Torso Blueprint Silhouette (original layered cyber-armor)
        armor_fill = QLinearGradient(QPointF(cx, cy - scale * 0.9), QPointF(cx, cy + scale * 1.0))
        armor_fill.setColorAt(0.0, QColor("#0e1620"))
        armor_fill.setColorAt(0.5, QColor("#080c12"))
        armor_fill.setColorAt(1.0, QColor("#05070a"))

        line_bright = QColor(cyan.red(), cyan.green(), cyan.blue(), 210)
        line_mid = QColor(cyan.red(), cyan.green(), cyan.blue(), 118)
        line_dim = QColor(cyan.red(), cyan.green(), cyan.blue(), 62)

        torso_poly = self._mirror_poly(
            cx,
            cy,
            scale,
            [
                (0.0, -0.04),
                (0.30, -0.07),
                (0.62, 0.06),
                (1.00, 0.21),
                (1.13, 0.42),
                (1.09, 0.59),
                (0.88, 0.54),
                (0.71, 0.79),
                (0.54, 0.96),
                (0.18, 0.99),
                (0.0, 1.03),
            ],
        )
        p.setBrush(armor_fill)
        p.setPen(QPen(line_bright, 1.6))
        p.drawPolygon(torso_poly)

        # Pauldron double-beveled outer armor plates + diagonal chest ribs
        for sign in (-1.0, 1.0):
            pauldron = QPolygonF(
                [
                    QPointF(cx + sign * 0.48 * scale, cy + 0.04 * scale),
                    QPointF(cx + sign * 0.96 * scale, cy + 0.19 * scale),
                    QPointF(cx + sign * 1.07 * scale, cy + 0.42 * scale),
                    QPointF(cx + sign * 0.78 * scale, cy + 0.49 * scale),
                    QPointF(cx + sign * 0.56 * scale, cy + 0.25 * scale),
                ]
            )
            p.setBrush(QColor(13, 20, 28, 200))
            p.setPen(QPen(line_mid, 1.15))
            p.drawPolygon(pauldron)

            # Inner bevel line inside pauldron
            p.setPen(QPen(line_dim, 0.95))
            p.drawLine(
                QPointF(cx + sign * 0.57 * scale, cy + 0.13 * scale),
                QPointF(cx + sign * 0.94 * scale, cy + 0.28 * scale),
            )

            # Layered chest rib panel lines
            p.drawLine(
                QPointF(cx + sign * 0.30 * scale, cy + 0.22 * scale),
                QPointF(cx + sign * 0.74 * scale, cy + 0.62 * scale),
            )
            p.drawLine(
                QPointF(cx + sign * 0.35 * scale, cy + 0.36 * scale),
                QPointF(cx + sign * 0.69 * scale, cy + 0.68 * scale),
            )
            p.drawLine(
                QPointF(cx + sign * 0.22 * scale, cy + 0.72 * scale),
                QPointF(cx + sign * 0.54 * scale, cy + 0.92 * scale),
            )

            # Shoulder collar latch node
            bx = cx + sign * 0.66 * scale
            by = cy + 0.32 * scale
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(cyan.red(), cyan.green(), cyan.blue(), 190))
            p.drawEllipse(QPointF(bx, by), 2.8, 2.8)
            p.setPen(QPen(line_mid, 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(bx, by), 6.0, 6.0)

        # Sternum inner armor plate framing the Arc Reactor
        sternum_poly = self._mirror_poly(
            cx,
            cy,
            scale,
            [
                (0.0, 0.06),
                (0.28, 0.12),
                (0.44, 0.30),
                (0.39, 0.59),
                (0.25, 0.79),
                (0.0, 0.86),
            ],
        )
        p.setBrush(QColor(8, 12, 17, 215))
        p.setPen(QPen(line_mid, 1.3))
        p.drawPolygon(sternum_poly)

        # 4. Double Crimson/Amber collar harness ribs (tactical blueprint detail)
        collar_c = QColor(collar)
        collar_c.setAlpha(int(185 + 50 * pulse))
        p.setPen(QPen(collar_c, 1.7))
        for dy_off, width_mul in ((0.0, 1.0), (0.045, 0.88)):
            cpath = QPainterPath()
            cpath.moveTo(cx - 0.35 * width_mul * scale, cy + (-0.03 + dy_off) * scale)
            cpath.lineTo(cx - 0.14 * width_mul * scale, cy + (0.14 + dy_off) * scale)
            cpath.lineTo(cx, cy + (0.21 + dy_off) * scale)
            cpath.lineTo(cx + 0.14 * width_mul * scale, cy + (0.14 + dy_off) * scale)
            cpath.lineTo(cx + 0.35 * width_mul * scale, cy + (-0.03 + dy_off) * scale)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(cpath)

        # Micro collar rib rungs connecting the twin harness rails
        for i in range(5):
            t = 0.15 + i * 0.18
            for sign in (-1.0, 1.0):
                rx = cx + sign * (0.34 - 0.20 * t) * scale
                ry = cy + (-0.03 + 0.17 * t) * scale
                p.drawLine(QPointF(rx, ry), QPointF(rx - sign * 0.015 * scale, ry + 0.04 * scale))

        # 5. Neck column
        neck_poly = self._mirror_poly(
            cx,
            cy,
            scale,
            [
                (0.0, -0.20),
                (0.18, -0.20),
                (0.24, -0.02),
                (0.0, 0.08),
            ],
        )
        p.setBrush(QColor("#0a0f15"))
        p.setPen(QPen(line_mid, 1.2))
        p.drawPolygon(neck_poly)

        # 6. Original Sharper Angular Cyber-Helm (fictional non-derivative geometry)
        helm_poly = self._mirror_poly(
            cx,
            cy,
            scale,
            [
                (0.0, -0.99),
                (0.16, -0.96),
                (0.29, -0.82),
                (0.34, -0.58),
                (0.31, -0.31),
                (0.21, -0.15),
                (0.10, -0.09),
                (0.0, -0.08),
            ],
        )
        p.setBrush(QColor("#0b1118"))
        p.setPen(QPen(line_bright, 1.7))
        p.drawPolygon(helm_poly)

        # Side ear/audio housing fins
        for sign in (-1.0, 1.0):
            p.setPen(QPen(line_mid, 1.1))
            p.drawLine(
                QPointF(cx + sign * 0.33 * scale, cy - 0.54 * scale),
                QPointF(cx + sign * 0.37 * scale, cy - 0.44 * scale),
            )
            p.drawLine(
                QPointF(cx + sign * 0.37 * scale, cy - 0.44 * scale),
                QPointF(cx + sign * 0.31 * scale, cy - 0.33 * scale),
            )

        # Swept geometric crown crest & brow ridge
        crest = self._mirror_poly(
            cx,
            cy,
            scale,
            [
                (0.0, -0.97),
                (0.085, -0.92),
                (0.115, -0.66),
                (0.0, -0.60),
            ],
        )
        p.setBrush(QColor(cyan.red(), cyan.green(), cyan.blue(), 22))
        p.setPen(QPen(line_mid, 1.15))
        p.drawPolygon(crest)

        # Inner faceplate wireframe with sharper cheek angles
        faceplate = self._mirror_poly(
            cx,
            cy,
            scale,
            [
                (0.0, -0.60),
                (0.24, -0.58),
                (0.27, -0.45),
                (0.21, -0.28),
                (0.12, -0.16),
                (0.0, -0.14),
            ],
        )
        p.setBrush(QColor("#070b10"))
        p.setPen(QPen(line_mid, 1.2))
        p.drawPolygon(faceplate)

        # Horizontal tactical chin vent lines
        p.setPen(QPen(line_dim, 1.15))
        for vy in (-0.28, -0.23, -0.19):
            span = 0.09 if vy == -0.28 else 0.06
            p.drawLine(QPointF(cx - span * scale, cy + vy * scale), QPointF(cx + span * scale, cy + vy * scale))

        # 7. Glowing Ice-Cyan Angular Visor Eyes
        eye_glow = QColor(core)
        eye_glow.setAlpha(int(120 + 80 * pulse))
        for sign in (-1.0, 1.0):
            eye_outer = QPolygonF(
                [
                    QPointF(cx + sign * 0.055 * scale, cy - 0.49 * scale),
                    QPointF(cx + sign * 0.215 * scale, cy - 0.525 * scale),
                    QPointF(cx + sign * 0.205 * scale, cy - 0.475 * scale),
                    QPointF(cx + sign * 0.075 * scale, cy - 0.455 * scale),
                ]
            )
            # Soft bloom
            p.setPen(QPen(eye_glow, 4.0))
            p.setBrush(eye_glow)
            p.drawPolygon(eye_outer)
            # Crisp white-cyan core slit
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(235, 252, 255, int(215 + 40 * pulse)))
            p.drawPolygon(eye_outer)

        # 8. Embedded Live Spinning Chest Arc Reactor
        rcx, rcy = cx, cy + 0.46 * scale
        rr = 0.23 * scale

        # Reactor radial glow
        rgrad = QRadialGradient(QPointF(rcx, rcy), rr * 1.65)
        r0 = QColor(core)
        r0.setAlpha(int(110 + 55 * pulse))
        r1 = QColor(cyan)
        r1.setAlpha(int(48 + 24 * pulse))
        rgrad.setColorAt(0.0, r0)
        rgrad.setColorAt(0.42, r1)
        rgrad.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(rgrad)
        p.drawEllipse(QPointF(rcx, rcy), rr * 1.65, rr * 1.65)

        # Outer housing ring + 10 copper/cyan coil notches
        p.setBrush(QColor("#050b12"))
        p.setPen(QPen(QColor(cyan.red(), cyan.green(), cyan.blue(), 190), 1.8))
        p.drawEllipse(QPointF(rcx, rcy), rr, rr)

        for i in range(10):
            deg = self._angle + i * 36.0
            rad = math.radians(deg)
            x1 = rcx + math.cos(rad) * (rr * 0.62)
            y1 = rcy + math.sin(rad) * (rr * 0.62)
            x2 = rcx + math.cos(rad) * (rr * 0.94)
            y2 = rcy + math.sin(rad) * (rr * 0.94)
            tcol = QColor("#ff9c33") if (self._state == "busy" and i % 2 == 0) else core
            tcol.setAlpha(215)
            p.setPen(QPen(tcol, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
            p.drawLine(QPointF(x1, y1), QPointF(x2, y2))

        # Counter-rotating inner arc segments
        r_mid = rr * 0.54
        rect_mid = QRectF(rcx - r_mid, rcy - r_mid, r_mid * 2, r_mid * 2)
        p.setPen(QPen(core, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for i in range(3):
            p.drawArc(rect_mid, int((-self._angle * 1.6 + i * 120.0) * 16), int(74 * 16))

        # Luminous core disc
        core_r = rr * (0.28 + 0.04 * pulse)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(core.red(), core.green(), core.blue(), 220))
        p.drawEllipse(QPointF(rcx, rcy), core_r * 1.35, core_r * 1.35)
        p.setBrush(QColor(245, 253, 255))
        p.drawEllipse(QPointF(rcx, rcy), core_r * 0.85, core_r * 0.85)

        # 9. Horizontal subtle CRT blueprint scanlines
        scan_pen = QPen(QColor(56, 214, 255, 11), 1.0)
        p.setPen(scan_pen)
        y_scan = 8.0
        while y_scan < h - 22.0:
            p.drawLine(QPointF(10.0, y_scan), QPointF(w - 10.0, y_scan))
            y_scan += 4.5

        # 10. Bottom honest status readout bar
        f = QFont("Segoe UI", 8, QFont.Weight.Bold)
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.8)
        p.setFont(f)
        p.setPen(QColor(cyan_hex if self._state != "busy" else "#ffb347"))
        p.drawText(
            QRectF(0, h - 22, w, 18),
            Qt.AlignmentFlag.AlignCenter,
            f"●  {status_label}  ·  CORE ONLINE",
        )


class SegmentedGaugeDialWidget(QWidget):
    """Amber/crimson + steel + ice-cyan segmented arc gauge driven by real RAM %."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._percent = 0
        self._sweep = 0.0
        self.setFixedSize(164, 150)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        self._timer = QTimer(self)
        self._timer.setInterval(55)
        self._timer.timeout.connect(self._tick)

    def set_percent(self, percent: int) -> None:
        val = max(0, min(100, int(percent)))
        if val != self._percent:
            self._percent = val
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
        self._sweep = (self._sweep + 2.2) % 360.0
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        w, h = float(self.width()), float(self.height())
        cx, cy = w / 2.0, h / 2.0 + 4.0
        outer_r = min(w, h) * 0.44

        # Base steel arc background (240° sweep)
        rect_o = QRectF(cx - outer_r, cy - outer_r, outer_r * 2, outer_r * 2)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#1c232c"), 10.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        p.drawArc(rect_o, 210 * 16, -240 * 16)

        # Left crimson->amber active segment (matches Rainmeter reference gauge!)
        active_span = int(-(self._percent / 100.0) * 240.0 * 16)
        p.setPen(QPen(QColor("#c82e1d"), 10.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        p.drawArc(rect_o, 210 * 16, min(-18 * 16, int(active_span * 0.35)))
        arc_col = QColor("#dc2626") if self._percent >= 85 else (QColor("#ff8c1a") if self._percent >= 55 else QColor("#d97706"))
        p.setPen(QPen(arc_col, 10.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        p.drawArc(rect_o, (210 - 24) * 16, int(active_span * 0.85))

        # Secondary steel-white outer thin rim
        r_rim = outer_r + 10.0
        rect_rim = QRectF(cx - r_rim, cy - r_rim, r_rim * 2, r_rim * 2)
        p.setPen(QPen(QColor("#8e9aa8"), 1.8))
        p.drawArc(rect_rim, 200 * 16, -95 * 16)
        p.setPen(QPen(QColor("#38d6ff"), 1.6))
        p.drawArc(rect_rim, 95 * 16, -78 * 16)

        # Mid dashed steel ring
        r_mid = outer_r * 0.78
        rect_mid = QRectF(cx - r_mid, cy - r_mid, r_mid * 2, r_mid * 2)
        p.setPen(QPen(QColor("#606e7e"), 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        for i in range(12):
            p.drawArc(rect_mid, int((i * 30.0) * 16), int(16 * 16))

        # Inner cyan reticle circle & rotating sweep hand (generous clearance for text!)
        r_in = outer_r * 0.62
        p.setBrush(QColor("#0a0e14"))
        p.setPen(QPen(QColor("#38d6ff"), 1.5))
        p.drawEllipse(QPointF(cx, cy), r_in, r_in)

        rad = math.radians(self._sweep)
        p.setPen(QPen(QColor(56, 214, 255, 130), 1.3))
        p.drawLine(QPointF(cx, cy), QPointF(cx + math.cos(rad) * (r_in - 3), cy + math.sin(rad) * (r_in - 3)))

        # Crisp real RAM % readout centered cleanly inside reticle
        f_big = QFont("Segoe UI", 13, QFont.Weight.Bold)
        p.setFont(f_big)
        p.setPen(QColor("#f1f5f9"))
        p.drawText(QRectF(cx - r_in, cy - 17, r_in * 2, 20), Qt.AlignmentFlag.AlignCenter, f"{self._percent}%")

        f_sub = QFont("Segoe UI", 6, QFont.Weight.Bold)
        f_sub.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.8)
        p.setFont(f_sub)
        p.setPen(QColor("#ff9c33"))
        p.drawText(QRectF(cx - r_in, cy + 4, r_in * 2, 13), Qt.AlignmentFlag.AlignCenter, "RAM LOAD")


class MiniRadarDialWidget(QWidget):
    """Compact concentric wireframe radar sweep dial (mid-left HUD schematic)."""

    def __init__(self, size: int = 112, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._sweep = 0.0
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        self._timer = QTimer(self)
        self._timer.setInterval(50)  # ~20 FPS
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
        self._sweep = (self._sweep + 2.6) % 360.0
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        cx, cy = w / 2.0, h / 2.0
        r = min(w, h) / 2.0 - 5.0

        # Concentric steel wireframe rings
        p.setBrush(QColor("#0a0e13"))
        p.setPen(QPen(QColor("#526070"), 1.2))
        p.drawEllipse(QPointF(cx, cy), r, r)

        p.setBrush(Qt.BrushStyle.NoBrush)
        for factor in (0.76, 0.52, 0.28):
            p.setPen(QPen(QColor("#33404f"), 1.0))
            p.drawEllipse(QPointF(cx, cy), r * factor, r * factor)

        # Crosshair axes
        p.setPen(QPen(QColor("#2c3846"), 1.0))
        p.drawLine(QPointF(cx - r, cy), QPointF(cx + r, cy))
        p.drawLine(QPointF(cx, cy - r), QPointF(cx, cy + r))

        # Subtle tick marks around perimeter
        p.setPen(QPen(QColor("#8e9aa8"), 1.0))
        for i in range(24):
            rad = math.radians(i * 15.0)
            inner = r * (0.88 if i % 3 == 0 else 0.93)
            p.drawLine(
                QPointF(cx + math.cos(rad) * inner, cy + math.sin(rad) * inner),
                QPointF(cx + math.cos(rad) * r, cy + math.sin(rad) * r),
            )

        # Sweeping cyan wedge + bright edge line
        rect = QRectF(cx - r * 0.95, cy - r * 0.95, r * 1.9, r * 1.9)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(56, 214, 255, 36))
        p.drawPie(rect, int((-self._sweep) * 16), int(48 * 16))

        rad = math.radians(self._sweep)
        p.setPen(QPen(QColor("#38d6ff"), 1.5))
        p.drawLine(QPointF(cx, cy), QPointF(cx + math.cos(rad) * r * 0.95, cy + math.sin(rad) * r * 0.95))

        # Amber center dot
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ff9c33"))
        p.drawEllipse(QPointF(cx, cy), 3.0, 3.0)
