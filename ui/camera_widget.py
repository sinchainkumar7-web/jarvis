"""Privacy-first live Camera widget using PySide6.QtMultimedia (0 MB extra deps).

SECURITY & PRIVACY:
- Camera is strictly OFF by default. Never starts silently in the background.
- Shows a clear crimson '● CAM LIVE' indicator whenever active.
- Captures a single JPEG frame ONLY in memory (never written to disk) and ONLY
  when the user explicitly clicks 'Ask JARVIS (Snap)'.
- Immediately stops camera hardware when closed, hidden, or Emergency Stop is hit.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QBuffer, QIODevice, Qt, Signal
from PySide6.QtGui import QHideEvent, QImage
from PySide6.QtMultimedia import (
    QCamera,
    QCameraDevice,
    QImageCapture,
    QMediaCaptureSession,
    QMediaDevices,
)
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class LiveCameraWidget(QFrame):
    """Compact gunmetal-framed webcam preview with explicit one-click snapshot."""

    snapshot_ready = Signal(bytes)  # JPEG bytes held purely in memory
    closed_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._camera: Optional[QCamera] = None
        self._session: Optional[QMediaCaptureSession] = None
        self._capture: Optional[QImageCapture] = None
        self._devices: list[QCameraDevice] = []
        self._is_running = False

        self.setObjectName("hudPanel")
        self.setFixedWidth(256)
        self._build_ui()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        # Header with visible privacy indicator
        top = QHBoxLayout()
        self.status_lbl = QLabel("● CAM OFF")
        self.status_lbl.setStyleSheet(
            "color: #8d99a6; font-size: 9px; font-weight: 800; letter-spacing: 1.2px;"
        )
        top.addWidget(self.status_lbl)
        top.addStretch()

        self.close_btn = QPushButton("✕")
        self.close_btn.setFixedSize(22, 22)
        self.close_btn.setToolTip("Turn Camera OFF")
        self.close_btn.setStyleSheet("padding: 0px; font-size: 11px;")
        self.close_btn.clicked.connect(self._on_close_clicked)
        top.addWidget(self.close_btn)
        lay.addLayout(top)

        # Camera selector (only shown if >1 camera exists)
        self.cam_combo = QComboBox()
        self.cam_combo.setVisible(False)
        self.cam_combo.currentIndexChanged.connect(self._on_camera_selected)
        lay.addWidget(self.cam_combo)

        # Live video viewport
        self.video_widget = QVideoWidget()
        self.video_widget.setMinimumSize(236, 152)
        self.video_widget.setMaximumHeight(168)
        self.video_widget.setStyleSheet("background-color: #050709; border: 1px solid #262f3a;")
        lay.addWidget(self.video_widget)

        self.notice_lbl = QLabel("")
        self.notice_lbl.setWordWrap(True)
        self.notice_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.notice_lbl.setStyleSheet("color: #ffb347; font-size: 10px;")
        self.notice_lbl.setVisible(False)
        lay.addWidget(self.notice_lbl)

        # Action button
        self.snap_btn = QPushButton("Ask JARVIS (Snap)")
        self.snap_btn.setObjectName("primaryBtn")
        self.snap_btn.setToolTip("Capture 1 photo in memory & ask JARVIS what it sees")
        self.snap_btn.setEnabled(False)
        self.snap_btn.clicked.connect(self.capture_snapshot)
        lay.addWidget(self.snap_btn)

    def is_running(self) -> bool:
        return self._is_running

    def start_camera(self) -> bool:
        self.stop_camera()
        self._devices = list(QMediaDevices.videoInputs())
        self.cam_combo.blockSignals(True)
        self.cam_combo.clear()
        for dev in self._devices:
            self.cam_combo.addItem(dev.description() or "Camera")
        self.cam_combo.setVisible(len(self._devices) > 1)
        self.cam_combo.blockSignals(False)

        if not self._devices:
            self.notice_lbl.setText(
                "Koi camera device nahi mila.\nWebcam/DroidCam connect karke dobara try karein."
            )
            self.notice_lbl.setVisible(True)
            self.status_lbl.setText("● NO CAMERA")
            self.status_lbl.setStyleSheet("color: #ff6b6b; font-size: 9px; font-weight: 800;")
            self.snap_btn.setEnabled(False)
            return False

        return self._open_device(self._devices[0])

    def _on_camera_selected(self, index: int) -> None:
        if 0 <= index < len(self._devices) and self._is_running:
            self._open_device(self._devices[index])

    def _open_device(self, device: QCameraDevice) -> bool:
        self._release_hardware()
        try:
            self._camera = QCamera(device)
            self._capture = QImageCapture()
            self._session = QMediaCaptureSession()
            self._session.setCamera(self._camera)
            self._session.setVideoOutput(self.video_widget)
            self._session.setImageCapture(self._capture)

            self._capture.imageCaptured.connect(self._on_image_captured)
            self._capture.errorOccurred.connect(self._on_capture_error)
            self._camera.errorOccurred.connect(self._on_camera_error)
            self._camera.start()

            self._is_running = True
            self.notice_lbl.setVisible(False)
            self.status_lbl.setText("● CAM LIVE")
            self.status_lbl.setStyleSheet(
                "color: #ff4d4f; font-size: 9px; font-weight: 800; letter-spacing: 1.2px;"
            )
            self.snap_btn.setEnabled(True)
            return True
        except Exception as exc:  # noqa: BLE001
            self.notice_lbl.setText(f"Camera start nahi ho paaya: {exc}")
            self.notice_lbl.setVisible(True)
            self._release_hardware()
            return False

    def capture_snapshot(self) -> None:
        if not self._is_running or self._capture is None:
            return
        if not self._capture.isReadyForCapture():
            self.notice_lbl.setText("Camera frame abhi ready nahi hai. Ek sec rukkar try karein.")
            self.notice_lbl.setVisible(True)
            return
        self.notice_lbl.setVisible(False)
        self._capture.capture()

    def _on_image_captured(self, _req_id: int, image: QImage) -> None:
        if image.isNull():
            self.notice_lbl.setText("Blank frame mila. Check karein camera active hai ya nahi.")
            self.notice_lbl.setVisible(True)
            return
        # Resize for fast low-bandwidth upload (< 768px wide) purely in RAM.
        scaled = image
        if scaled.width() > 768:
            scaled = scaled.scaledToWidth(768, Qt.TransformationMode.SmoothTransformation)
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        ok = scaled.save(buf, "JPEG", 80)
        data = bytes(buf.data())
        buf.close()
        if ok and data:
            self.snapshot_ready.emit(data)
        else:
            self.notice_lbl.setText("Snapshot encode nahi ho paaya.")
            self.notice_lbl.setVisible(True)

    def _on_camera_error(self, _err, err_str: str) -> None:
        self.notice_lbl.setText(f"Camera notice: {err_str or 'Device busy/disconnected.'}")
        self.notice_lbl.setVisible(True)
        self.status_lbl.setText("● CAM ERROR")
        self.status_lbl.setStyleSheet("color: #ff6b6b; font-size: 9px; font-weight: 800;")

    def _on_capture_error(self, _id: int, _err, err_str: str) -> None:
        self.notice_lbl.setText(f"Snap error: {err_str or 'Unable to capture.'}")
        self.notice_lbl.setVisible(True)

    def _release_hardware(self) -> None:
        if self._camera is not None:
            try:
                self._camera.stop()
            except Exception:  # noqa: BLE001
                pass
        self._camera = None
        self._capture = None
        self._session = None
        self._is_running = False

    def stop_camera(self) -> None:
        self._release_hardware()
        self.status_lbl.setText("● CAM OFF")
        self.status_lbl.setStyleSheet(
            "color: #8d99a6; font-size: 9px; font-weight: 800; letter-spacing: 1.2px;"
        )
        self.snap_btn.setEnabled(False)

    def _on_close_clicked(self) -> None:
        self.stop_camera()
        self.closed_requested.emit()

    def hideEvent(self, event: QHideEvent) -> None:
        if self._is_running:
            self.stop_camera()
        super().hideEvent(event)
