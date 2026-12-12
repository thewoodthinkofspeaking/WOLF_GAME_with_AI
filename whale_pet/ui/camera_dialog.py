"""An explicitly opened camera preview; camera access ends with the dialog."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QCamera, QImageCapture, QMediaCaptureSession, QMediaDevices, QVideoFrame
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from whale_pet.config import ROOT
from whale_pet.services.devices import OpenCVCamera


class CameraDialog(QDialog):
    captured = Signal(str)

    def __init__(self, parent=None, *, device_id=b""):
        super().__init__(parent)
        self.setWindowTitle("拍一张照片给大肥鱼")
        self.resize(680, 540)
        self.camera = None
        self.capture = None
        self.session = None
        self.device_id = device_id
        self.fallback = None
        self.fallback_image = QImage()
        self.fallback_timer = QTimer(self, interval=100)
        self.fallback_timer.timeout.connect(self._fallback_frame)
        self._starting = False
        self._taking_photo = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)
        intro = QLabel("摄像头仅在这个窗口打开时启用。拍照后关闭预览，再由你确认是否发送给 AI。")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.video = QVideoWidget(self)
        self.video.setMinimumSize(400, 300)
        layout.addWidget(self.video, 1)
        self.status = QLabel("正在准备摄像头……")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.cancel_button = QPushButton("取消")
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_button)
        self.capture_button = QPushButton("拍照并使用")
        self.capture_button.setEnabled(False)
        self.capture_button.clicked.connect(self._take_photo)
        buttons.addWidget(self.capture_button)
        layout.addLayout(buttons)
        self.finished.connect(self._stop_camera)

    def showEvent(self, event):
        super().showEvent(event)
        if self.camera is None and not self._starting:
            self._starting = True
            QTimer.singleShot(0, self._start_camera)

    def _start_camera(self):
        self._starting = False
        if not self.isVisible() or self.camera is not None:
            return
        try:
            devices = QMediaDevices.videoInputs()
            if not devices:
                self._start_fallback()
                return
            device = next((cam for cam in devices if bytes(cam.id()) == self.device_id),
                          QMediaDevices.defaultVideoInput())
            if device.isNull():
                device = devices[0]
            self.camera = QCamera(device, self)
            self.session = QMediaCaptureSession(self)
            self.capture = QImageCapture(self)
            self.capture.setFileFormat(QImageCapture.FileFormat.JPEG)
            self.capture.readyForCaptureChanged.connect(self._capture_ready)
            self.capture.imageSaved.connect(self._photo_saved)
            self.capture.errorOccurred.connect(self._capture_error)
            self.camera.errorOccurred.connect(self._camera_error)
            self.session.setCamera(self.camera)
            self.session.setVideoOutput(self.video)
            self.session.setImageCapture(self.capture)
            self.status.setText("正在启动摄像头，请允许系统访问摄像头。")
            self.camera.start()
        except (OSError, RuntimeError):
            self._start_fallback()

    def _start_fallback(self):
        self._stop_camera()
        self.fallback = OpenCVCamera()
        self.fallback_timer.start()
        self.status.setText("正在查找备用摄像头驱动…")

    def _fallback_frame(self):
        if self.fallback is None:
            return
        if self.fallback.failed:
            self._fail("Windows 和备用驱动均未收到摄像头画面。可以改为选择本地图片。")
            return
        frame = self.fallback.frame
        if frame is not None:
            height, width = frame.shape[:2]
            self.fallback_image = QImage(
                frame.data, width, height, frame.strides[0], QImage.Format.Format_BGR888
            ).copy()
            self.video.videoSink().setVideoFrame(QVideoFrame(self.fallback_image))
            self._capture_ready(True)

    def _capture_ready(self, ready):
        self.capture_button.setEnabled(bool(ready) and not self._taking_photo)
        if ready and not self._taking_photo:
            self.status.setText("预览已开启。拍照只保存到本地，不会在后台持续录像。")

    def _take_photo(self):
        if self.fallback is not None and not self.fallback_image.isNull():
            path = ROOT / "runtime" / "camera.jpg"
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                if self.fallback_image.save(str(path), "JPG"):
                    self._taking_photo = True
                    self._photo_saved(0, str(path))
                    return
            except OSError:
                pass
            self.status.setText("照片保存失败，请检查项目目录权限。")
            return
        if self.capture is None or not self.capture.isReadyForCapture():
            self.status.setText("摄像头尚未准备好，请稍等片刻。")
            return
        try:
            path = ROOT / "runtime" / "camera.jpg"
            path.parent.mkdir(parents=True, exist_ok=True)
            self._taking_photo = True
            self.capture_button.setEnabled(False)
            self.status.setText("正在保存照片……")
            capture_id = self.capture.captureToFile(str(path))
            if capture_id < 0:
                self._fail("照片未能保存，请重新打开摄像头或选择本地图片。")
        except (OSError, RuntimeError) as exc:
            self._fail("照片保存失败：" + str(exc))

    def _photo_saved(self, _capture_id, filename):
        if not self.isVisible() or not self._taking_photo:
            return
        path = Path(filename)
        if not path.is_file():
            self._fail("摄像头未生成照片，请重新拍照。")
            return
        self._taking_photo = False
        self._stop_camera()
        self.captured.emit(str(path.resolve()))
        self.accept()

    def _camera_error(self, _error, message):
        if self.camera is not None:
            self._start_fallback()

    def _capture_error(self, _capture_id, _error, message):
        self._fail("拍照失败：" + message)

    def _fail(self, message):
        self.status.setText(message)
        self._stop_camera()

    def _stop_camera(self, *_args):
        self.fallback_timer.stop()
        if self.fallback is not None:
            self.fallback.stop()
            self.fallback = None
        self.fallback_image = QImage()
        self._taking_photo = False
        self.capture_button.setEnabled(False)
        camera, capture, session = self.camera, self.capture, self.session
        self.camera = self.capture = self.session = None
        if camera is not None:
            camera.stop()
        if session is not None:
            session.setCamera(None)
            session.setImageCapture(None)
            session.setVideoOutput(None)
            session.deleteLater()
        if capture is not None:
            capture.deleteLater()
        if camera is not None:
            camera.deleteLater()

    def closeEvent(self, event):
        self._stop_camera()
        super().closeEvent(event)
