"""Small editable settings form; credentials remain in process memory."""
from __future__ import annotations

from urllib.parse import urlsplit

from PySide6.QtCore import Signal, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)


from whale_pet.game.cast import CAST, HOST_CHARACTER, get_character
from whale_pet.services.devices import list_audio_inputs


class SettingsPanel(QWidget):
    saved = Signal()

    def __init__(self, settings, speaker, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.speaker = speaker
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 20, 20, 20)
        outer.setSpacing(14)
        title = QLabel("◆ 连接设置与本地 MindSpore / CUDA 偏好")
        title.setStyleSheet("font-size: 19px; font-weight: 700; color: #0f172a;")
        outer.addWidget(title)
        gpu_banner = QLabel(
            "本地计算使用 MindSpore。展台运行后显示实际设备。API Key 可从环境变量或本地 .env 读取。"
        )
        gpu_banner.setWordWrap(True)
        gpu_banner.setStyleSheet(
            "background: #ecfeff; color: #0e7490; border: 1px solid #a5f3fc;"
            "border-radius: 10px; padding: 8px 12px; font-weight: 600; font-size: 12px;"
        )
        outer.addWidget(gpu_banner)
        privacy = QLabel(
            "文字与图片发送给配置的 DeepSeek 对话 API；麦克风在本地转文字。"
            "联网配音将待朗读文字发送给微软，也可选择本机朗读。未设置 Key 时使用演示对话。"
        )
        privacy.setWordWrap(True)
        outer.addWidget(privacy)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        body = QWidget()
        body.setObjectName("settingsBody")
        form = QFormLayout(body)
        form.setContentsMargins(0, 4, 12, 4)
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(14)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)

        self.base_url = QLineEdit(str(settings.base_url))
        self.base_url.setPlaceholderText("https://api.deepseek.com")
        form.addRow("API 地址", self.base_url)
        self.api_key = QLineEdit(str(settings.api_key))
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key.setPlaceholderText("也可在环境变量 DEEPSEEK_API_KEY 中设置")
        self.api_key.setToolTip("仅保存在当前运行会话，关闭程序后清除；不会写入配置文件。")
        key_field = QWidget()
        key_layout = QVBoxLayout(key_field)
        key_layout.setContentsMargins(0, 0, 0, 0)
        key_layout.setSpacing(5)
        key_layout.addWidget(self.api_key)
        key_hint = QLabel("仅本次运行有效，不写入磁盘。环境变量会在下次启动时重新读取。")
        key_hint.setWordWrap(True)
        key_layout.addWidget(key_hint)
        form.addRow("API Key", key_field)
        self.model = QLineEdit(str(settings.model))
        form.addRow("对话模型", self.model)
        self.vision_model = QLineEdit(str(settings.vision_model))
        self.vision_model.setPlaceholderText("填写服务商支持图片输入的模型名称")
        form.addRow("图像模型", self.vision_model)
        vision_hint = QLabel("图像理解需要所选 API 和模型支持图片；更换模型不会自动增加视觉能力。")
        vision_hint.setWordWrap(True)
        form.addRow("", vision_hint)
        self.demo_mode = QCheckBox("使用本地演示（无需 Key，不调用对话 API）")
        self.demo_mode.setChecked(bool(settings.demo_mode))
        form.addRow("演示模式", self.demo_mode)

        self.timeout = QDoubleSpinBox()
        self.timeout.setRange(5.0, 180.0)
        self.timeout.setDecimals(0)
        self.timeout.setSuffix(" 秒")
        self.timeout.setValue(float(settings.timeout))
        form.addRow("请求超时", self.timeout)
        self.voice_enabled = QCheckBox("通过本机扬声器朗读回应")
        self.voice_enabled.setChecked(bool(settings.voice_enabled))
        form.addRow("语音回应", self.voice_enabled)
        self.tts_backend = QComboBox()
        self.tts_backend.addItem("大肥鱼 · 神经合成声（联网）", "edge")
        self.tts_backend.addItem("本机系统声（离线）", "system")
        self.tts_backend.setCurrentIndex(max(0, self.tts_backend.findData(settings.tts_backend)))
        form.addRow("配音方式", self.tts_backend)
        self.tts_voice = QComboBox()
        self.tts_voice.addItem("晓伊 · 活泼感（推荐）", "zh-CN-XiaoyiNeural")
        self.tts_voice.addItem("晓晓 · 温柔感", "zh-CN-XiaoxiaoNeural")
        if self.tts_voice.findData(settings.tts_voice) < 0:
            self.tts_voice.addItem(settings.tts_voice, settings.tts_voice)
        self.tts_voice.setCurrentIndex(max(0, self.tts_voice.findData(settings.tts_voice)))
        form.addRow("神经声线", self.tts_voice)
        self.tts_rate = QSpinBox()
        self.tts_rate.setRange(-30, 50)
        self.tts_rate.setSuffix(" %")
        self.tts_rate.setValue(int(settings.tts_rate.rstrip("%")))
        form.addRow("语速调整", self.tts_rate)
        self.tts_pitch = QSpinBox()
        self.tts_pitch.setRange(-50, 100)
        self.tts_pitch.setSuffix(" Hz")
        self.tts_pitch.setValue(int(settings.tts_pitch.removesuffix("Hz")))
        form.addRow("音高调整", self.tts_pitch)
        voice_hint = QLabel("默认：晓伊、语速 +10%、音高 +28 Hz。想更调皮可试 +15%、+38 Hz。联网失败自动使用下面的备用声音，无需新 Key。")
        voice_hint.setWordWrap(True)
        form.addRow("", voice_hint)
        self.tts_timeout = QDoubleSpinBox()
        self.tts_timeout.setRange(5.0, 60.0)
        self.tts_timeout.setDecimals(0)
        self.tts_timeout.setSuffix(" 秒")
        self.tts_timeout.setValue(settings.tts_timeout)
        form.addRow("配音超时", self.tts_timeout)
        self.preview_button = QPushButton("保存并试听大肥鱼声线")
        self.preview_button.clicked.connect(self.preview_voice)
        form.addRow("声线试听", self.preview_button)

        audition_box = QWidget()
        aud_layout = QHBoxLayout(audition_box)
        aud_layout.setContentsMargins(0, 0, 0, 0)
        self.cast_voice_combo = QComboBox()
        for actor in (*CAST, HOST_CHARACTER):
            self.cast_voice_combo.addItem(f"{actor.name} · {actor.voice_style}", actor.key)
        aud_btn = QPushButton("◎ 试听该 AI 娘声线")
        aud_btn.clicked.connect(self.preview_cast_voice)
        aud_layout.addWidget(self.cast_voice_combo, 1)
        aud_layout.addWidget(aud_btn)
        form.addRow("AI 娘二创声线", audition_box)
        self.voice_name = QComboBox()
        self.voice_name.addItem("自动选择中文声音", "")
        try:
            voices = list(speaker.voices())
        except (RuntimeError, AttributeError):
            voices = []
        for name, locale in voices:
            self.voice_name.addItem(f"{name} · {locale}", name)
        if settings.voice_name and self.voice_name.findData(settings.voice_name) < 0:
            self.voice_name.addItem(f"{settings.voice_name}（当前系统未找到）", settings.voice_name)
        self.voice_name.setCurrentIndex(max(0, self.voice_name.findData(settings.voice_name)))
        form.addRow("本机备用声音", self.voice_name)
        if not voices:
            voice_hint = QLabel("没有检测到本机备用声音；联网神经配音仍可使用，也可在 Windows 语言设置安装中文语音包。")
            voice_hint.setWordWrap(True)
            form.addRow("", voice_hint)
        self.pet_size = QSpinBox()
        self.pet_size.setRange(160, 480)
        self.pet_size.setSuffix(" 像素")
        self.pet_size.setValue(int(settings.pet_size))
        form.addRow("桌宠大小", self.pet_size)

        self.asr_model_path = QLineEdit(str(settings.asr_model_path))
        self.asr_model_path.setPlaceholderText("选择解压后的 Vosk 中文模型文件夹")
        asr_field = QWidget()
        asr_layout = QHBoxLayout(asr_field)
        asr_layout.setContentsMargins(0, 0, 0, 0)
        asr_layout.addWidget(self.asr_model_path, 1)
        browse = QPushButton("选择文件夹")
        browse.clicked.connect(self._choose_asr_path)
        asr_layout.addWidget(browse)
        form.addRow("本地语音模型", asr_field)

        mic_box = QWidget()
        mic_layout = QHBoxLayout(mic_box)
        mic_layout.setContentsMargins(0, 0, 0, 0)
        self.mic_device = QComboBox()
        self._populate_mics(getattr(settings, "mic_device", ""))
        mic_refresh = QPushButton("刷新")
        mic_refresh.clicked.connect(lambda: self._populate_mics(self.mic_device.currentData() or ""))
        mic_layout.addWidget(self.mic_device, 1)
        mic_layout.addWidget(mic_refresh)
        form.addRow("麦克风输入设备", mic_box)
        self.voice_endpoint_mode = QComboBox()
        self.voice_endpoint_mode.addItem("智能判停 · Silero + SmartTurn（推荐）", "smart")
        self.voice_endpoint_mode.addItem("基础备用 · 音量与固定停顿", "basic")
        self.voice_endpoint_mode.setCurrentIndex(max(0, self.voice_endpoint_mode.findData(settings.voice_endpoint_mode)))
        self.voice_endpoint_mode.setToolTip(
            "智能模式用人声概率与结束置信度判断句子是否说完。模型不可用时会停止并提示，"
            "不会悄悄改为基础模式；需要时可在此手动切换。"
        )
        form.addRow("连续对话判停", self.voice_endpoint_mode)
        self.voice_turn_timeout_ms = QSpinBox()
        self.voice_turn_timeout_ms.setRange(1000, 10000)
        self.voice_turn_timeout_ms.setSingleStep(500)
        self.voice_turn_timeout_ms.setSuffix(" 毫秒")
        self.voice_turn_timeout_ms.setValue(settings.voice_turn_timeout_ms)
        self.voice_turn_timeout_ms.setToolTip(
            "仅智能模式：停止说话后最多等待多久；模型可在确认说完后更早结束。"
            "最短判停等待只是候选时刻，不是固定结束时间。"
        )
        form.addRow("智能最长停顿等待", self.voice_turn_timeout_ms)
        self.voice_silence_ms = QSpinBox()
        self.voice_silence_ms.setRange(500, 3000)
        self.voice_silence_ms.setSingleStep(100)
        self.voice_silence_ms.setSuffix(" 毫秒")
        self.voice_silence_ms.setValue(settings.voice_silence_ms)
        self.voice_silence_ms.setToolTip("仅基础模式：连续音量不足此时长后结束本句；智能模式不使用这个固定停顿参数。")
        form.addRow("基础固定停顿", self.voice_silence_ms)
        self.voice_energy_threshold = QSpinBox()
        self.voice_energy_threshold.setRange(100, 3000)
        self.voice_energy_threshold.setSingleStep(50)
        self.voice_energy_threshold.setValue(settings.voice_energy_threshold)
        self.voice_energy_threshold.setToolTip("仅基础模式的音量（RMS）门槛，不是模型人声概率。环境噪声误触发时调高；声音轻时调低。")
        form.addRow("基础音量门槛", self.voice_energy_threshold)
        self.voice_max_utterance_s = QDoubleSpinBox()
        self.voice_max_utterance_s.setRange(5.0, 60.0)
        self.voice_max_utterance_s.setDecimals(0)
        self.voice_max_utterance_s.setSuffix(" 秒")
        self.voice_max_utterance_s.setValue(settings.voice_max_utterance_s)
        form.addRow("单句最长录音", self.voice_max_utterance_s)
        self.continuous_hint = QLabel()
        self.continuous_hint.setWordWrap(True)
        self.continuous_hint.setTextFormat(Qt.TextFormat.PlainText)
        form.addRow("", self.continuous_hint)
        self.voice_endpoint_mode.currentIndexChanged.connect(self._update_endpoint_controls)
        self.voice_turn_timeout_ms.valueChanged.connect(self._update_endpoint_controls)
        self._update_endpoint_controls()
        self.system_prompt = QPlainTextEdit(str(settings.system_prompt))
        self.system_prompt.setMinimumHeight(140)
        self.system_prompt.setPlaceholderText("设置桌宠的人设、回应风格与输出格式。")
        form.addRow("角色提示词", self.system_prompt)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        actions = QHBoxLayout()
        actions.addStretch()
        self.save_button = QPushButton("保存设置")
        self.save_button.clicked.connect(self.save_settings)
        actions.addWidget(self.save_button)
        outer.addLayout(actions)

    def _populate_mics(self, selected: str = ""):
        self.mic_device.clear()
        self.mic_device.addItem("自动选择系统默认麦克风", "")
        for item in list_audio_inputs():
            tag = "（默认）" if item.is_default else ""
            self.mic_device.addItem(f"{item.name}{tag}", item.name)
        idx = self.mic_device.findData(selected)
        self.mic_device.setCurrentIndex(max(0, idx))

    def _choose_asr_path(self):
        path = QFileDialog.getExistingDirectory(self, "选择 Vosk 语音模型文件夹", self.asr_model_path.text())
        if path:
            self.asr_model_path.setText(path)

    def _update_endpoint_controls(self):
        smart = self.voice_endpoint_mode.currentData() == "smart"
        self.voice_turn_timeout_ms.setEnabled(smart)
        self.voice_silence_ms.setEnabled(not smart)
        self.voice_energy_threshold.setEnabled(not smart)
        if smart:
            self.continuous_hint.setText(
                f"智能模式：Silero 先判断人声，SmartTurn 再确认是否说完。"
                f"最短 {self.settings.voice_min_pause_ms} 毫秒仅是候选等待，"
                f"最长停顿等待 {self.voice_turn_timeout_ms.value() / 1000:g} 秒。"
                "人声概率门槛、结束置信度与模型路径可在配置文件中调整。"
                "智能模型未准备好时会停止，请按 README 准备模型或手动选择基础备用。"
            )
        else:
            self.continuous_hint.setText(
                "基础模式仅根据音量与固定停顿判断说完，嘈杂时可提高基础音量门槛。"
                "两个模式都只在主动点击“连续对话”后收音；回答时关麦，播完再继续。"
            )

    def save_settings(self):
        base_url = self.base_url.text().strip().rstrip("/")
        try:
            parsed = urlsplit(base_url)
            valid_url = parsed.scheme in {"http", "https"} and bool(parsed.hostname)
            valid_url = valid_url and not parsed.username and not parsed.password
            valid_url = valid_url and not parsed.query and not parsed.fragment
            valid_url = valid_url and not any(ch.isspace() for ch in base_url)
            _ = parsed.port
        except ValueError:
            valid_url = False
        if not valid_url:
            self.status.setText("请填写有效的 HTTP 或 HTTPS API 地址，不要在地址中包含 Key、用户名或查询参数。")
            self.base_url.setFocus()
            return False
        if not self.model.text().strip():
            self.status.setText("请填写对话模型名称。")
            self.model.setFocus()
            return False
        if not self.vision_model.text().strip():
            self.status.setText("请填写图像模型名称；它需要支持图片输入。")
            self.vision_model.setFocus()
            return False
        if not 5.0 <= self.timeout.value() <= 180.0:
            self.status.setText("请求超时应在 5 至 180 秒之间。")
            return False
        values = {
            "base_url": base_url,
            "api_key": self.api_key.text().strip(),
            "model": self.model.text().strip(),
            "vision_model": self.vision_model.text().strip(),
            "timeout": float(self.timeout.value()),
            "demo_mode": self.demo_mode.isChecked(),
            "voice_enabled": self.voice_enabled.isChecked(),
            "voice_name": self.voice_name.currentData() or "",
            "tts_backend": self.tts_backend.currentData(),
            "tts_voice": self.tts_voice.currentData(),
            "tts_rate": f"{self.tts_rate.value():+d}%",
            "tts_pitch": f"{self.tts_pitch.value():+d}Hz",
            "tts_timeout": float(self.tts_timeout.value()),
            "pet_size": self.pet_size.value(),
            "asr_model_path": self.asr_model_path.text().strip(),
            "mic_device": self.mic_device.currentData() or "",
            "voice_silence_ms": self.voice_silence_ms.value(),
            "voice_energy_threshold": self.voice_energy_threshold.value(),
            "voice_max_utterance_s": float(self.voice_max_utterance_s.value()),
            "voice_endpoint_mode": self.voice_endpoint_mode.currentData(),
            "voice_turn_timeout_ms": self.voice_turn_timeout_ms.value(),
            "system_prompt": self.system_prompt.toPlainText().strip(),
        }
        previous = {name: getattr(self.settings, name) for name in values}
        try:
            for name, value in values.items():
                setattr(self.settings, name, value)
            self.settings.save()
        except (OSError, TypeError, ValueError):
            for name, value in previous.items():
                setattr(self.settings, name, value)
            self.status.setText("设置未能保存，请检查项目文件夹是否允许写入。")
            return False
        if self.settings.is_demo:
            self.status.setText("设置已保存。当前使用本地演示；需要联网时请填写 Key 并关闭演示模式。")
        else:
            self.status.setText("设置已保存。下一次对话将使用配置的 API。API Key 仅保留在本次运行中。")
        self.saved.emit()
        return True

    def preview_voice(self):
        if not self.save_settings():
            return
        if not self.settings.voice_enabled:
            self.status.setText("设置已保存。请先勾选“语音回应”再试听。")
            return
        self.speaker.say("哼哼，本鲸鱼娘才不是大肥鱼呢！先给我一小碗白饭，再陪你认真玩一局狼人杀，好不好呀？")

    def preview_cast_voice(self):
        if not self.save_settings():
            return
        if not self.settings.voice_enabled:
            self.status.setText("请先勾选“语音回应”再试听角色声线。")
            return
        actor = get_character(self.cast_voice_combo.currentData())
        self.status.setText(f"正在试听 {actor.name}（{actor.voice_style}）：「{actor.sample_line}」")
        self.speaker.say(actor.sample_line, character=actor, tone="happy")
