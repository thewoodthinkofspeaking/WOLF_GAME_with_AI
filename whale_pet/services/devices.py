"""Hardware audio/camera enumeration, selection, and native-to-16kHz PCM resampling."""
from __future__ import annotations

from dataclasses import dataclass
from threading import Event, Thread
import numpy as np
from PySide6.QtMultimedia import QAudioFormat, QMediaDevices


@dataclass(frozen=True)
class AudioInputInfo:
    id_bytes: bytes
    name: str
    is_default: bool
    sample_rate: int
    channels: int


@dataclass(frozen=True)
class CameraInfo:
    backend: str  # "qt" or "opencv"
    index: int
    name: str
    qt_device: object | None = None


class OpenCVCamera:
    """Probe and read Windows camera drivers without blocking the Qt event loop."""

    def __init__(self):
        self.frame = None
        self.failed = False
        self._stop = Event()
        Thread(target=self._capture, name="camera-interop", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _capture(self):
        try:
            import cv2

            for index in range(2):
                for backend in (cv2.CAP_MSMF, cv2.CAP_DSHOW):
                    if self._stop.is_set():
                        return
                    capture = cv2.VideoCapture(index, backend)
                    try:
                        if not capture.isOpened():
                            continue
                        while not self._stop.is_set():
                            ok, frame = capture.read()
                            if not ok or frame is None:
                                break
                            self.frame = frame
                    finally:
                        capture.release()
        except (RuntimeError, ImportError):
            pass
        finally:
            self.failed = not self._stop.is_set()


def list_audio_inputs() -> list[AudioInputInfo]:
    default_dev = QMediaDevices.defaultAudioInput()
    default_id = bytes(default_dev.id()) if not default_dev.isNull() else b""
    items: list[AudioInputInfo] = []
    for dev in QMediaDevices.audioInputs():
        pref = dev.preferredFormat()
        items.append(
            AudioInputInfo(
                id_bytes=bytes(dev.id()),
                name=dev.description(),
                is_default=(bytes(dev.id()) == default_id),
                sample_rate=pref.sampleRate() or 16000,
                channels=pref.channelCount() or 1,
            )
        )
    return items


def find_audio_input(preferred_name: str = ""):
    """Find best available QAudioDevice; prefer explicit match, then non-hands-free default."""
    devices = list(QMediaDevices.audioInputs())
    if not devices:
        return None
    if preferred_name:
        for dev in devices:
            if dev.description() == preferred_name:
                return dev
    default_dev = QMediaDevices.defaultAudioInput()
    if not default_dev.isNull():
        # If default is a Bluetooth headset that often sleeps, still honor default unless unavailable
        return default_dev
    # Prefer built-in mic array over Bluetooth Hands-Free if default is missing
    for dev in devices:
        desc = dev.description().lower()
        if "阵列" in desc or "array" in desc or "realtek" in desc:
            return dev
    return devices[0]


def choose_capture_format(device) -> tuple[QAudioFormat | None, bool]:
    """Return (QAudioFormat, is_native_16k_mono_int16).

    Tries 16kHz mono Int16 first; if unsupported by WASAPI/driver, cleanly falls
    back to the device's preferredFormat() so recording never fails due to format
    mismatch.
    """
    fmt16 = QAudioFormat()
    fmt16.setSampleRate(16000)
    fmt16.setChannelCount(1)
    fmt16.setSampleFormat(QAudioFormat.SampleFormat.Int16)
    if device is not None and device.isFormatSupported(fmt16):
        return fmt16, True
    preferred = getattr(device, "preferredFormat", None)
    pref = preferred() if preferred else None
    if pref is None or not pref.isValid() or not device.isFormatSupported(pref):
        return None, False
    return pref, (
        pref.sampleRate() == 16000
        and pref.channelCount() == 1
        and pref.sampleFormat() == QAudioFormat.SampleFormat.Int16
    )


def convert_pcm_to_16k_mono_int16(raw: bytes, fmt: QAudioFormat) -> bytes:
    """Convert arbitrary QAudioFormat PCM bytes into 16kHz mono signed 16-bit PCM."""
    if not raw:
        return b""
    rate = fmt.sampleRate() or 16000
    channels = max(1, fmt.channelCount() or 1)
    sfmt = fmt.sampleFormat()
    if rate == 16000 and channels == 1 and sfmt == QAudioFormat.SampleFormat.Int16:
        return raw[: len(raw) // 2 * 2]

    if sfmt == QAudioFormat.SampleFormat.Float:
        itemsize = 4
        usable = len(raw) // (itemsize * channels) * (itemsize * channels)
        if usable == 0:
            return b""
        samples = np.frombuffer(raw[:usable], dtype="<f4").reshape(-1, channels).mean(axis=1)
        samples = np.clip(samples, -1.0, 1.0)
    elif sfmt == QAudioFormat.SampleFormat.Int32:
        itemsize = 4
        usable = len(raw) // (itemsize * channels) * (itemsize * channels)
        if usable == 0:
            return b""
        samples = np.frombuffer(raw[:usable], dtype="<i4").astype(np.float32).reshape(-1, channels).mean(axis=1) / 2147483648.0
    elif sfmt == QAudioFormat.SampleFormat.UInt8:
        usable = len(raw) // channels * channels
        if usable == 0:
            return b""
        samples = (np.frombuffer(raw[:usable], dtype=np.uint8).astype(np.float32).reshape(-1, channels).mean(axis=1) - 128.0) / 128.0
    else:
        itemsize = 2
        usable = len(raw) // (itemsize * channels) * (itemsize * channels)
        if usable == 0:
            return b""
        samples = np.frombuffer(raw[:usable], dtype="<i2").astype(np.float32).reshape(-1, channels).mean(axis=1) / 32768.0

    if rate != 16000 and samples.size > 1:
        target_len = max(1, int(round(samples.size * 16000.0 / rate)))
        x_old = np.linspace(0.0, 1.0, samples.size, endpoint=False)
        x_new = np.linspace(0.0, 1.0, target_len, endpoint=False)
        samples = np.interp(x_new, x_old, samples)
    int16 = np.clip(samples * 32767.0, -32768, 32767).astype("<i2")
    return int16.tobytes()


def list_cameras(*, probe_opencv: bool = False) -> list[CameraInfo]:
    """List available cameras via Qt QMediaDevices and optional OpenCV fallback."""
    found: list[CameraInfo] = []
    for idx, dev in enumerate(QMediaDevices.videoInputs()):
        found.append(CameraInfo(backend="qt", index=idx, name=dev.description(), qt_device=dev))
    if not found and probe_opencv:
        try:
            import cv2

            for idx in range(2):
                for backend_flag, label in ((cv2.CAP_DSHOW, "DirectShow"), (cv2.CAP_MSMF, "MediaFoundation")):
                    cap = cv2.VideoCapture(idx, backend_flag)
                    if cap.isOpened():
                        cap.release()
                        found.append(CameraInfo(backend="opencv", index=idx, name=f"摄像头 #{idx} ({label})"))
                        break
                    cap.release()
        except Exception:
            pass
    return found
