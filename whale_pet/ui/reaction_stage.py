"""Independent MindSpore / CUDA Fast-Track Demo Stage with Live Camera, Mic & Voice Audition."""
from __future__ import annotations

from dataclasses import replace
from time import monotonic

import numpy as np
from PySide6.QtCore import Qt, QThreadPool, QTimer, Signal, QObject
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtMultimedia import (
    QAudio, QAudioFormat, QAudioSource, QCamera, QMediaCaptureSession, QMediaDevices, QVideoSink,
)
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QProgressBar, QPushButton, QVBoxLayout, QWidget,
)

from whale_pet.game.cast import CAST, HOST_CHARACTER, get_character
from whale_pet.services.devices import (
    choose_capture_format,
    convert_pcm_to_16k_mono_int16,
    find_audio_input,
    list_audio_inputs,
    list_cameras,
    OpenCVCamera,
)
from whale_pet.services.fast_track import (
    INTENTS, STATES, LocalPerception, ReactionState, reaction_for_character,
)
from whale_pet.services.intent_process import IntentProcess
from whale_pet.workers import Job


def _rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r}, {g}, {b}, {alpha:.2f})"


def _annotate_preview(rgb_image: QImage | None, face_rect, expression: str) -> QPixmap | None:
    if rgb_image is None or rgb_image.isNull():
        return None
    canvas = QPixmap.fromImage(rgb_image.copy())
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    if face_rect is not None:
        # face_rect is in 240px-wide grayscale coords; scale to canvas
        scale = canvas.width() / 240.0
        x, y, w, h = (int(v * scale) for v in face_rect)
        painter.setPen(QPen(QColor("#22d3ee"), 2))
        painter.drawRoundedRect(x, y, w, h, 6, 6)
    if expression:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(15, 23, 42, 185))
        painter.drawRoundedRect(4, canvas.height() - 24, canvas.width() - 8, 20, 6, 6)
        painter.setPen(QColor("#e0f2fe"))
        painter.setFont(QFont("Microsoft YaHei", 8, QFont.Weight.Bold))
        painter.drawText(8, canvas.height() - 24, canvas.width() - 16, 20, Qt.AlignmentFlag.AlignCenter, expression)
    painter.end()
    return canvas


class FastTrack(QObject):
    reaction = Signal(object)
    preview_ready = Signal(object)
    error = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.compute = IntentProcess()
        self.processor = LocalPerception(lambda: self.compute)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.pool.setExpiryTimeout(-1)
        self.timer = QTimer(self, interval=90)
        self.timer.timeout.connect(self._tick)
        self.audio = self.stream = self.camera = self.session = self.sink = None
        self._audio_fmt: QAudioFormat | None = None
        self.preferred_mic_name: str = ""
        self.preferred_camera_id = b""
        self._cv_cap = None
        self.frame = None
        self._last_rgb: QImage | None = None
        self.frame_at = 0.0
        self.previous_face = None
        self.level = 0.0
        self.fsm = ReactionState()
        self.job = None
        self.pending_preset = None
        self.generation = 0
        self.suppress_audio = False

    def start(self, use_mic, use_camera):
        self.stop()
        errors = []
        if use_mic:
            device = find_audio_input(self.preferred_mic_name)
            if device is not None and not device.isNull():
                candidates = [device] + [alt for alt in QMediaDevices.audioInputs() if alt.id() != device.id()]
                for candidate in candidates:
                    fmt, _ = choose_capture_format(candidate)
                    if fmt is None:
                        continue
                    source = QAudioSource(candidate, fmt, self)
                    source.setBufferSize(max(12800, fmt.bytesForDuration(250000)))
                    stream = source.start()
                    if stream and stream.isOpen() and source.error().value == QAudio.Error.NoError.value:
                        self.audio, self.stream, self._audio_fmt = source, stream, fmt
                        self.audio.stateChanged.connect(self._audio_state)
                        if candidate.id() != device.id():
                            errors.append(f"已切换至麦克风：{candidate.description()}。")
                        break
                    source.stop()
                    source.deleteLater()
            if self.stream is None:
                errors.append("麦克风未启动，请检查设备权限或切换输入。")
        if use_camera:
            cameras = QMediaDevices.videoInputs()
            device = next((cam for cam in cameras if bytes(cam.id()) == self.preferred_camera_id),
                          QMediaDevices.defaultVideoInput())
            if device.isNull() and cameras:
                device = cameras[0]
            if not device.isNull():
                self.camera = QCamera(device, self)
                self.camera.errorOccurred.connect(self._camera_error)
                self.session = QMediaCaptureSession(self)
                self.sink = QVideoSink(self)
                self.sink.videoFrameChanged.connect(self._frame_ready)
                self.session.setCamera(self.camera)
                self.session.setVideoSink(self.sink)
                self.frame_at = monotonic()
                self.camera.start()
            else:
                self._cv_cap = OpenCVCamera()
        active = self.stream is not None or self.camera is not None or self._cv_cap is not None
        if active:
            self.timer.start()
        if errors:
            self.error.emit(" ".join(errors))
        return active

    def stop(self):
        self.generation += 1
        self.pending_preset = None
        self.timer.stop()
        audio, camera, session, sink, cv_cap = self.audio, self.camera, self.session, self.sink, self._cv_cap
        self.audio = self.stream = self.camera = self.session = self.sink = self._cv_cap = None
        self.frame = self.previous_face = self._last_rgb = None
        self.level = 0.0
        self.fsm = ReactionState()
        if audio is not None:
            audio.stop()
            audio.deleteLater()
        if camera is not None:
            camera.stop()
            session.setCamera(None)
            session.setVideoSink(None)
            session.deleteLater()
            sink.deleteLater()
            camera.deleteLater()
        if cv_cap is not None:
            cv_cap.stop()

    def sample(self, index):
        self.stop()
        self._submit(preset=index)

    def shutdown(self):
        self.stop()
        self.compute.close()

    def _camera_error(self, _error=None, _message=""):
        camera, session, sink = self.camera, self.session, self.sink
        self.camera = self.session = self.sink = self.frame = None
        if camera is not None:
            camera.stop()
            session.setCamera(None)
            session.setVideoSink(None)
            for device in (camera, session, sink):
                device.deleteLater()
            self._cv_cap = OpenCVCamera()

    def _audio_state(self, state):
        if self.audio is not None and state.value == QAudio.State.StoppedState.value:
            audio, self.audio, self.stream = self.audio, None, None
            audio.deleteLater()
            if self.camera is None and self._cv_cap is None:
                self.timer.stop()
            self.error.emit("麦克风已断开。")

    def _frame_ready(self, frame):
        if self.camera is not None and frame.isValid():
            self.frame = frame
            self.frame_at = monotonic()

    def _tick(self):
        raw = bytes(self.stream.readAll()) if self.stream is not None else b""
        if self.camera is not None and monotonic() - self.frame_at > 4:
            self._camera_error()
        if self._cv_cap is not None and self._cv_cap.failed:
            self._cv_cap = None
            self._last_rgb = None
            self.preview_ready.emit(QPixmap())
            if self.stream is None:
                self.timer.stop()
            self.error.emit("Windows 和备用驱动都未收到摄像头画面。请检查机身开关、权限或 USB 连接。")
        if self.job is not None:
            return
        pcm = convert_pcm_to_16k_mono_int16(raw, self._audio_fmt) if raw and self._audio_fmt is not None else raw
        frame = self.frame if self.camera is not None else None
        bgr = self._cv_cap.frame if self._cv_cap is not None else None
        self._submit(b"" if self.suppress_audio else pcm[-6400:], frame, bgr=bgr)

    def _submit(self, pcm=b"", frame=None, preset=None, *, bgr=None):
        if self.job is not None:
            if preset is not None:
                self.pending_preset = preset
            return
        level, previous_face = self.level, self.previous_face

        def work():
            image = frame.toImage() if frame is not None else QImage()
            if bgr is not None:
                h, w = bgr.shape[:2]
                image = QImage(bgr.data, w, h, bgr.strides[0], QImage.Format.Format_BGR888)
            rgb = image.scaledToWidth(240) if not image.isNull() else None
            gray = None
            if rgb is not None:
                gray_image = rgb.convertToFormat(QImage.Format.Format_Grayscale8)
                gray = np.frombuffer(gray_image.bits(), dtype=np.uint8).reshape(
                    gray_image.height(), gray_image.bytesPerLine()
                )[:, :gray_image.width()].copy()
            return self.processor.sample(pcm, level, gray, previous_face, preset), rgb

        self.job = Job(work)
        generation = self.generation
        self.job.signals.result.connect(lambda result: self._receive(generation, result), Qt.ConnectionType.QueuedConnection)
        self.job.signals.error.connect(lambda message: self._failed(generation, message), Qt.ConnectionType.QueuedConnection)
        self.job.signals.finished.connect(self._finished, Qt.ConnectionType.QueuedConnection)
        self.pool.start(self.job)

    def _receive(self, generation, result):
        if generation == self.generation:
            perception, self._last_rgb = result
            reaction, self.level, self.previous_face = perception
            state = self.fsm.apply(reaction.state, monotonic())
            final = replace(reaction, state=state)
            if self._last_rgb is not None:
                preview = _annotate_preview(self._last_rgb, final.face_rect, final.camera_expression)
                if preview is not None:
                    self.preview_ready.emit(preview)
            self.reaction.emit(final)

    def _failed(self, generation, message):
        if generation == self.generation:
            self.stop()
            self.error.emit(f"本地感知启动失败：{message}")

    def _finished(self):
        self.job = None
        preset, self.pending_preset = self.pending_preset, None
        if preset is not None:
            self._submit(preset=preset)


def _gray_frame(frame):
    if frame is None:
        return None
    image = frame.toImage()
    if image.isNull():
        return None
    image = image.scaledToWidth(240).convertToFormat(QImage.Format.Format_Grayscale8)
    return np.frombuffer(image.bits(), dtype=np.uint8).reshape(
        image.height(), image.bytesPerLine()
    )[:, :image.width()].copy()


BAR_COLORS = ("#ef4444", "#f97316", "#10b981", "#6366f1", "#ec4899", "#0ea5e9")


class ReactionStage(QWidget):
    pose = Signal(str, str)
    mic_selected = Signal(str)

    def __init__(self, sprites, track, parent=None, *, speaker=None):
        super().__init__(parent)
        self.sprites = sprites
        self.track = track
        self.speaker = speaker
        self.state = "idle"
        self._last_intent_index: int | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 10)
        root.setSpacing(10)

        top = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel("★ MindSpore / CUDA 双轨互动展台 · 摄像头表情 & 麦克风声音感知")
        title.setStyleSheet("font-size: 19px; font-weight: 700; color: #0f172a;")
        subtitle = QLabel("表情识别来自摄像头 · 声音识别来自麦克风 · MindSpore / CUDA 毫秒级融合分类驱动 AI 桌宠微反应")
        subtitle.setObjectName("muted")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        top.addLayout(title_box, 1)

        self.backend = QLabel("★ MindSpore / CUDA · 点击样例或开启现场感知")
        self.backend.setTextFormat(Qt.TextFormat.PlainText)
        self.backend.setStyleSheet(
            "background: #ecfeff; color: #0e7490; border: 1px solid #a5f3fc;"
            "border-radius: 12px; padding: 7px 14px; font-weight: 700; font-size: 12px;"
        )
        top.addWidget(self.backend)
        root.addLayout(top)

        row = QHBoxLayout()
        row.setSpacing(14)
        root.addLayout(row, 1)

        # Left spotlight card + voice audition
        stage = QFrame()
        stage.setObjectName("glassCard")
        stage_layout = QVBoxLayout(stage)
        stage_layout.setContentsMargins(14, 14, 14, 14)
        stage_layout.setSpacing(8)

        self.character = QComboBox()
        for actor in (*CAST, HOST_CHARACTER):
            self.character.addItem(f"{actor.name} · {actor.voice_style}", actor.key)
        self.character.currentIndexChanged.connect(self._draw)
        stage_layout.addWidget(self.character)

        self.portrait = QLabel()
        self.portrait.setMinimumSize(200, 200)
        self.portrait.setAlignment(Qt.AlignmentFlag.AlignCenter)
        stage_layout.addWidget(self.portrait, 1)

        self.pose_name = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.pose_name.setStyleSheet(
            "background: #eff6ff; color: #1d4ed8; font-weight: 700; border-radius: 10px; padding: 6px 10px;"
        )
        stage_layout.addWidget(self.pose_name)

        self.audition_btn = QPushButton("★ 试听当前角色二创声线")
        self.audition_btn.setObjectName("primary")
        self.audition_btn.clicked.connect(self._audition_current)
        stage_layout.addWidget(self.audition_btn)
        row.addWidget(stage, 5)

        # Right controls + live camera preview + confidence bars
        controls_card = QFrame()
        controls_card.setObjectName("glassCard")
        controls = QVBoxLayout(controls_card)
        controls.setContentsMargins(16, 10, 16, 10)
        controls.setSpacing(6)

        # Live Camera Expression + Microphone Audio sensor strip
        sensor_row = QHBoxLayout()
        sensor_row.setSpacing(10)
        self.cam_preview = QLabel("摄像头表情预览\n（开启后显示）")
        self.cam_preview.setFixedSize(146, 76)
        self.cam_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cam_preview.setStyleSheet(
            "background: #0f172a; color: #94a3b8; border: 1px solid #334155;"
            "border-radius: 10px; font-size: 11px;"
        )
        sensor_row.addWidget(self.cam_preview)

        sensor_info = QVBoxLayout()
        sensor_info.setSpacing(4)
        self.cam_expr_label = QLabel("◆ 摄像头表情识别：未开启")
        self.cam_expr_label.setStyleSheet("font-weight: 700; color: #0369a1; font-size: 12px;")
        self.mic_tone_label = QLabel("● 麦克风声音识别：未开启")
        self.mic_tone_label.setStyleSheet("font-weight: 700; color: #0f766e; font-size: 12px;")
        self.mic_meter = QProgressBar()
        self.mic_meter.setRange(0, 100)
        self.mic_meter.setValue(0)
        self.mic_meter.setFixedHeight(12)
        self.mic_meter.setTextVisible(False)
        self.mic_meter.setStyleSheet(
            "QProgressBar { border: 0; border-radius: 6px; background: #e2e8f0; }"
            "QProgressBar::chunk { background: #14b8a6; border-radius: 6px; }"
        )
        self.summary = QLabel("点击「启用现场感知」实时接入摄像头表情与麦克风声音，或点击下方 6 类样例。")
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet("color: #475569; font-size: 12px;")
        sensor_info.addWidget(self.cam_expr_label)
        sensor_info.addWidget(self.mic_tone_label)
        sensor_info.addWidget(self.mic_meter)
        sensor_info.addWidget(self.summary)
        sensor_row.addLayout(sensor_info, 1)
        controls.addLayout(sensor_row)

        self.bars: list[QProgressBar] = []
        for idx, intent in enumerate(INTENTS):
            line = QHBoxLayout()
            lbl = QLabel(intent)
            lbl.setFixedWidth(70)
            lbl.setStyleSheet("font-weight: 600; color: #334155; font-size: 12px;")
            line.addWidget(lbl)
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(0)
            bar.setFixedHeight(14)
            color = BAR_COLORS[idx % len(BAR_COLORS)]
            bar.setStyleSheet(
                "QProgressBar { border: 0; border-radius: 7px; background: #e2e8f0; text-align: center;"
                "font-size: 11px; font-weight: 600; color: #0f172a; }"
                f"QProgressBar::chunk {{ background: {color}; border-radius: 7px; }}"
            )
            line.addWidget(bar, 1)
            controls.addLayout(line)
            self.bars.append(bar)

        examples = QGridLayout()
        examples.setSpacing(6)
        demos = (
            ("• 高声质疑", 0), ("• 急声辩解", 1), ("• 温和支持", 2),
            ("• 犹豫停顿", 3), ("• 紧张抢话", 4), ("• 微笑玩笑", 5),
        )
        for index, (name, preset_id) in enumerate(demos):
            button = QPushButton(name)
            button.setFixedHeight(29)
            button.clicked.connect(lambda _checked=False, i=preset_id: self._example(i))
            examples.addWidget(button, index // 3, index % 3)
        controls.addLayout(examples)

        device_row = QHBoxLayout()
        self.mic = QCheckBox("麦克风声音")
        self.mic.setChecked(True)
        self.camera = QCheckBox("摄像头表情")
        self.camera.setChecked(True)
        self.live = QPushButton("★ 启用现场感知")
        self.live.setObjectName("primary")
        self.live.clicked.connect(self._toggle_live)
        for widget in (self.mic, self.camera, self.live):
            device_row.addWidget(widget)
        controls.addLayout(device_row)

        hw_row = QHBoxLayout()
        hw_row.setSpacing(6)
        self.mic_combo = QComboBox()
        self.mic_combo.setToolTip("选择本机麦克风输入设备（推荐使用本机麦克风阵列）")
        self.mic_combo.currentIndexChanged.connect(self._mic_combo_changed)
        self.refresh_hw_btn = QPushButton("刷新硬件")
        self.refresh_hw_btn.setFixedWidth(82)
        self.refresh_hw_btn.clicked.connect(self.refresh_devices)
        self.preview = QComboBox()
        self.preview.addItem("手动预览 8 种姿态", None)
        for state, name in STATES.items():
            self.preview.addItem(f"{name} ({state})", state)
        self.preview.currentIndexChanged.connect(self._preview_pose)
        hw_row.addWidget(self.mic_combo, 2)
        hw_row.addWidget(self.refresh_hw_btn)
        hw_row.addWidget(self.preview, 1)
        controls.addLayout(hw_row)
        self.camera_combo = QComboBox()
        self.camera_combo.setToolTip("选择摄像头后重新开启现场感知。")
        self.camera_combo.currentIndexChanged.connect(self._camera_combo_changed)
        controls.addWidget(self.camera_combo)
        self.refresh_devices(silent=True)
        row.addWidget(controls_card, 7)

        # Bottom Multi-Pet Personality-Weighted Ensemble Strip
        ensemble_card = QFrame()
        ensemble_card.setObjectName("glassCard")
        ens_layout = QVBoxLayout(ensemble_card)
        ens_layout.setContentsMargins(14, 8, 14, 8)
        ens_layout.setSpacing(6)
        ens_title = QLabel("★ 同台性格微反应矩阵（点击头像可试听对应 AI 娘二创声线）")
        ens_title.setStyleSheet("font-weight: 700; font-size: 12px; color: #334155;")
        ens_layout.addWidget(ens_title)

        ens_row = QHBoxLayout()
        ens_row.setSpacing(8)
        self._ensemble_keys = ("deepseek", "claude", "grok", "chatgpt", "kimi", "doubao")
        self._ensemble_pics: dict[str, QLabel] = {}
        self._ensemble_tags: dict[str, QLabel] = {}
        for key in self._ensemble_keys:
            actor = get_character(key)
            box = QFrame()
            box.setStyleSheet(
                f"QFrame {{ background: #f8fafc; border: 1px solid {_rgba(actor.accent, 0.45)}; border-radius: 10px; }}"
            )
            bl = QVBoxLayout(box)
            bl.setContentsMargins(6, 5, 6, 5)
            bl.setSpacing(2)
            pic = QLabel()
            pic.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pic.setFixedHeight(52)
            bl.addWidget(pic)
            btn = QPushButton(f"★ {actor.brand}")
            btn.setToolTip(f"试听 {actor.name}（{actor.voice_style}）")
            btn.setStyleSheet(
                f"QPushButton {{ background: transparent; border: 0; color: {actor.accent};"
                "font-size: 11px; font-weight: 700; padding: 1px 4px; }"
                "QPushButton:hover { text-decoration: underline; }"
            )
            btn.clicked.connect(lambda _checked=False, k=key: self.audition_character(k))
            bl.addWidget(btn)
            tag = QLabel(f"{actor.voice_style[:5]}·{STATES['idle']}")
            tag.setAlignment(Qt.AlignmentFlag.AlignCenter)
            tag.setStyleSheet("font-size: 10px; color: #64748b; border: 0; background: transparent;")
            bl.addWidget(tag)
            self._ensemble_pics[key] = pic
            self._ensemble_tags[key] = tag
            ens_row.addWidget(box)
        ens_layout.addLayout(ens_row)
        root.addWidget(ensemble_card)

        self.track.reaction.connect(self._react)
        self.track.preview_ready.connect(self._update_camera_preview)
        self.track.error.connect(self._error)
        self._input = "样例特征"
        self.can_capture = lambda: True
        self._draw()

    def refresh_devices(self, *, silent: bool = False):
        prev = self.mic_combo.currentData() or self.track.preferred_mic_name
        self.mic_combo.blockSignals(True)
        self.mic_combo.clear()
        mics = list_audio_inputs()
        if not mics:
            self.mic_combo.addItem("未检测到麦克风", "")
        else:
            for item in mics:
                tag = " (默认)" if item.is_default else ""
                self.mic_combo.addItem(f"麦克风：{item.name}{tag}", item.name)
            idx = self.mic_combo.findData(prev) if prev else -1
            if idx < 0:
                idx = next((i for i, m in enumerate(mics) if m.is_default), 0)
            self.mic_combo.setCurrentIndex(max(0, idx))
            self.track.preferred_mic_name = self.mic_combo.currentData() or ""
        self.mic_combo.blockSignals(False)
        cams = list_cameras()
        previous = self.track.preferred_camera_id
        self.camera_combo.blockSignals(True)
        self.camera_combo.clear()
        self.camera_combo.addItem("自动选择摄像头", b"")
        for cam in cams:
            self.camera_combo.addItem(cam.name, bytes(cam.qt_device.id()))
        self.camera_combo.setCurrentIndex(max(0, self.camera_combo.findData(previous)))
        self.camera_combo.blockSignals(False)
        if not silent:
            cam_text = f"检测到 {len(cams)} 个摄像头（{cams[0].name}）" if cams else "未检测到摄像头（请检查物理开关/系统权限）"
            self.summary.setText(f"硬件刷新完成：检测到 {len(mics)} 个麦克风；{cam_text}。")

    def _camera_combo_changed(self):
        self.track.preferred_camera_id = self.camera_combo.currentData() or b""

    def _mic_combo_changed(self):
        name = self.mic_combo.currentData() or ""
        self.track.preferred_mic_name = name
        self.mic_selected.emit(name)

    def audition_character(self, key: str):
        actor = get_character(key)
        idx = self.character.findData(actor.key)
        if idx >= 0:
            self.character.setCurrentIndex(idx)
        self.state = "speaking"
        self._draw()
        self.summary.setText(f"正在试听 {actor.name}（{actor.voice_style}）：「{actor.sample_line}」")
        if self.speaker is not None:
            self.speaker.say(actor.sample_line, character=actor, tone="happy")

    def _audition_current(self):
        self.audition_character(self.character.currentData())

    def _update_camera_preview(self, pixmap: QPixmap):
        if self.isVisible() and pixmap is not None and not pixmap.isNull():
            self.cam_preview.setPixmap(
                pixmap.scaled(
                    self.cam_preview.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    def deactivate(self):
        self.track.stop()
        self.live.setText("★ 启用现场感知（摄像头+麦克风）")
        self.cam_preview.setPixmap(QPixmap())
        self.cam_preview.setText("摄像头表情预览\n（开启现场感知显示）")
        self.mic_meter.setValue(0)

    def _example(self, index):
        self.deactivate()
        self.preview.setCurrentIndex(0)
        self._input = "样例特征"
        self.summary.setText("★ 正在运行 MindSpore / CUDA 推理…")
        self.track.sample(index)

    def _toggle_live(self):
        if self.track.timer.isActive():
            self.deactivate()
            self.cam_expr_label.setText("◆ 摄像头表情识别：已关闭")
            self.mic_tone_label.setText("● 麦克风声音识别：已关闭")
            self.summary.setText("现场感知已关闭。")
            return
        if not (self.mic.isChecked() or self.camera.isChecked()):
            self.summary.setText("请至少勾选麦克风声音识别或摄像头表情识别。")
            return
        if not self.can_capture():
            self.summary.setText("请先结束当前录音或等待语音识别完成。")
            return
        self.preview.setCurrentIndex(0)
        self._input = "摄像头+麦克风"
        self.summary.setText("等待摄像头表情与麦克风声音输入…")
        if self.track.start(self.mic.isChecked(), self.camera.isChecked()):
            self.live.setText("■ 关闭现场感知")

    def _error(self, message):
        if self.isVisible():
            self.summary.setText(message)
            if not self.track.timer.isActive():
                self.live.setText("★ 启用现场感知（摄像头+麦克风）")

    def _react(self, result):
        if not self.isVisible():
            return
        self._last_intent_index = result.index
        character = self.character.currentData()
        desired = (
            reaction_for_character(result.index, character)
            if result.index is not None else result.state
        )
        state_changed = desired != self.state
        self.state = desired
        if self.backend.text() != "★ " + result.backend:
            self.backend.setText("★ " + result.backend)
        if result.camera_expression:
            self.cam_expr_label.setText(f"◆ 摄像头表情识别：{result.camera_expression}")
        if result.mic_tone:
            self.mic_tone_label.setText(f"● 麦克风声音识别：{result.mic_tone}")
        self.mic_meter.setValue(max(0, min(100, round(result.mic_level * 100))))
        for index, bar in enumerate(self.bars):
            bar.setValue(round(result.scores[index] * 100) if result.scores else 0)
        self.summary.setText(
            "等待摄像头表情或麦克风声音输入…" if result.index is None else
            f"{self._input} · 判定【{INTENTS[result.index]}】· 推理 {result.ms:.2f} ms"
        )
        self._draw_ensemble(result.index)
        if state_changed:
            self._draw()

    def _preview_pose(self):
        state = self.preview.currentData()
        if state:
            self.deactivate()
            self.state = state
            self._last_intent_index = None
            self.summary.setText(f"姿态预览：{STATES[state]}")
            for bar in self.bars:
                bar.setValue(0)
            self._draw()

    def _draw_ensemble(self, intent_index: int | None):
        for key in self._ensemble_keys:
            pose = reaction_for_character(intent_index, key) if intent_index is not None else self.state
            self._ensemble_pics[key].setPixmap(self.sprites.scaled(pose, key, 50, 50))
            self._ensemble_tags[key].setText(STATES.get(pose, pose))

    def _draw(self):
        character = self.character.currentData()
        actor = get_character(character)
        self.pose_name.setText(f"当前姿态：{STATES[self.state]} · {actor.voice_style}")
        self.portrait.setPixmap(self.sprites.scaled(self.state, character, 225, 225))
        self._draw_ensemble(self._last_intent_index)
        if self.isVisible():
            self.pose.emit(self.state, character)
