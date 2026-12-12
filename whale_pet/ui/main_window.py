"""Native companion & Werewolf console with MindSpore / CUDA fast-track and DeepSeek multi-agent stage."""
from __future__ import annotations

import copy
import hashlib
import os
from pathlib import Path
from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtGui import QColor, QFont, QPixmap, QTextCursor
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QMainWindow, QMenu,
    QPushButton, QScrollArea, QSystemTrayIcon, QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)
from whale_pet.config import ROOT
from whale_pet.game.cast import CAST, HOST_CHARACTER, get_character
from whale_pet.game.host import STANDARD_HOST_CUES
from whale_pet.game.rule_guide import RULE_SLIDES
from whale_pet.workers import Job
from whale_pet.services.audio import Recorder, Speaker
from whale_pet.services.asr import VoskRecognizer
from whale_pet.services.voice_input import ContinuousListener
from whale_pet.services.conversation import respond, is_game_command
from whale_pet.services.perception import NoopPerceptionPlugin
from .pet_window import PetWindow, RoundTablePetWindow, SpriteStore
from .game_panel import GamePanel
from .settings_panel import SettingsPanel
from .camera_dialog import CameraDialog
from .reaction_stage import FastTrack, ReactionStage
from .rule_guide_dialog import RuleGuidePanel
from .voice_chat import VoiceChatController


STYLE = """
QWidget { font-family: 'Microsoft YaHei'; font-size: 13px; color: #1e293b; }
QMainWindow { background: #eef3f9; }
QTabWidget::pane { background: #eef3f9; border: 0; border-top: 1px solid #d6e0ec; }
QTabBar::tab {
    padding: 11px 20px;
    margin-right: 4px;
    background: #e2eaf4;
    color: #475569;
    font-weight: 600;
    border-top-left-radius: 10px;
    border-top-right-radius: 10px;
}
QTabBar::tab:hover { background: #d6e4f5; color: #0f172a; }
QTabBar::tab:selected {
    color: #1d4ed8;
    background: #ffffff;
    border-bottom: 3px solid #2563eb;
}
QFrame#glassCard {
    background: #ffffff;
    border: 1px solid #d8e2ee;
    border-radius: 14px;
}
QPushButton {
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 9px;
    padding: 8px 14px;
    color: #1e293b;
    font-weight: 600;
}
QPushButton:hover { background: #eff6ff; border-color: #60a5fa; color: #1d4ed8; }
QPushButton:pressed { background: #dbeafe; }
QPushButton:disabled { background: #f1f5f9; color: #94a3b8; border-color: #e2e8f0; }
QPushButton#primary {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #2563eb, stop:1 #0284c7);
    color: #ffffff;
    border: 0;
    font-weight: 700;
}
QPushButton#primary:hover {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #1d4ed8, stop:1 #0369a1);
    color: #ffffff;
}
QPushButton#primary:disabled { background: #94a3b8; color: #e2e8f0; }
QPushButton#headerBtn {
    background: rgba(255, 255, 255, 0.14);
    color: #f8fafc;
    border: 1px solid rgba(255, 255, 255, 0.25);
    border-radius: 9px;
    padding: 7px 13px;
    font-weight: 600;
}
QPushButton#headerBtn:hover {
    background: rgba(255, 255, 255, 0.24);
    border-color: rgba(255, 255, 255, 0.45);
}
QTextEdit, QPlainTextEdit, QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 9px;
    padding: 7px 9px;
    selection-background-color: #bfdbfe;
    color: #0f172a;
}
QTextEdit:focus, QPlainTextEdit:focus, QLineEdit:focus, QComboBox:focus {
    border-color: #3b82f6;
}
QLabel#muted { color: #64748b; font-size: 12px; }
QLabel#badge {
    background: rgba(56, 189, 248, 0.20);
    color: #e0f2fe;
    border: 1px solid rgba(125, 211, 252, 0.45);
    border-radius: 10px;
    padding: 6px 12px;
    font-weight: 700;
    font-size: 12px;
}
QLabel#gpuBadge {
    background: rgba(16, 185, 129, 0.22);
    color: #d1fae5;
    border: 1px solid rgba(52, 211, 153, 0.48);
    border-radius: 10px;
    padding: 6px 12px;
    font-weight: 700;
    font-size: 12px;
}
QGroupBox {
    background: #ffffff;
    border: 1px solid #d8e2ee;
    border-radius: 12px;
    margin-top: 14px;
    padding: 12px;
    font-weight: 700;
    color: #1e293b;
}
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 6px; }
QScrollArea { border: 0; background: transparent; }
QWidget#gameBoard, QWidget#settingsBody { background: #eef3f9; }
QCheckBox { spacing: 6px; font-weight: 600; color: #334155; }
"""


class InputBox(QTextEdit):
    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            if self.parent() and hasattr(self.parent(), "send_chat"):
                self.parent().send_chat()
            else:
                self.send_callback()
            return
        super().keyPressEvent(event)


class MainWindow(QMainWindow):
    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self._connection_identity = self._current_connection_identity()
        self.setWindowTitle("AI 桌宠狼人杀 · MindSpore / CUDA 双轨多模态交互系统")
        self.resize(1140, 840)
        self.setMinimumSize(940, 720)
        self.setStyleSheet(STYLE)
        self.pool = QThreadPool.globalInstance()
        self.jobs = set()
        self.history = []
        self.attachment = None
        self.busy = False
        self.transcribing = False
        self._asr = None
        self._record_destination = None
        self._restore_game_auto = None
        self.epoch = 0
        self.closed = False
        self.perception = NoopPerceptionPlugin()
        self.sprites = SpriteStore()
        self.sprites.preload()
        self.pet = PetWindow(self.sprites, settings.pet_size)
        self.round_table_pet = RoundTablePetWindow(self.sprites)
        self.round_table_pet.open_requested.connect(self.open_console)
        self.round_table_pet.single_pet_requested.connect(lambda: self._set_round_table_mode(False))
        self.round_table_pet.quit_requested.connect(self.close)
        self.speaker = Speaker(settings, self)
        self.recorder = Recorder(self)
        self.pet.open_requested.connect(self.open_console)
        self.pet.game_requested.connect(self.open_game)
        self.pet.rules_requested.connect(self.open_rule_guide)
        self.pet.stage_requested.connect(self.open_stage)
        self.pet.record_requested.connect(self.toggle_recording)
        self.pet.quit_requested.connect(self.close)
        self.speaker.speaking.connect(self._speech_state)
        self.speaker.error.connect(self._status)
        self.recorder.error.connect(self._record_error)
        self.recorder.stopped.connect(self._transcribe)
        self.listener = ContinuousListener(self)
        self.voice_chat = VoiceChatController(self.listener, self.speaker, self._can_listen, self)
        self.voice_chat.changed.connect(self._voice_state)
        self.voice_chat.partial.connect(self._voice_partial)
        self.voice_chat.utterance.connect(self._voice_utterance)
        self.voice_chat.error.connect(self._voice_error)

        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)

        # Starlit midnight-ocean header banner
        header_card = QFrame()
        header_card.setObjectName("headerBanner")
        header_card.setStyleSheet(
            "QFrame#headerBanner {"
            "background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #0f172a, stop:0.55 #1e3a5f, stop:1 #1e40af);"
            "border-radius: 16px; }"
        )
        head = QHBoxLayout(header_card)
        head.setContentsMargins(20, 14, 18, 14)
        head.setSpacing(12)

        brand_icon = QLabel()
        brand_icon.setFixedSize(46, 46)
        brand_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        brand_icon.setPixmap(self.sprites.scaled("happy", "deepseek", 46, 46))
        head.addWidget(brand_icon)

        brand = QVBoxLayout()
        brand.setSpacing(2)
        title = QLabel("AI 桌宠狼人杀 · 双轨交互舞台")
        title.setStyleSheet("font-size: 20px; font-weight: 700; color: #f8fafc; background: transparent;")
        subtitle = QLabel("九大 AI 家族 · 主持抽签定序 · 严格记忆隔离 · MindSpore / CUDA 快轨")
        subtitle.setStyleSheet("font-size: 12px; color: #bae6fd; background: transparent;")
        brand.addWidget(title)
        brand.addWidget(subtitle)
        head.addLayout(brand)
        head.addStretch()

        self.gpu_badge = QLabel("MindSpore · 等待输入")
        self.gpu_badge.setObjectName("gpuBadge")
        head.addWidget(self.gpu_badge)

        self.mode_badge = QLabel()
        self.mode_badge.setObjectName("badge")
        head.addWidget(self.mode_badge)

        rules_quick = QPushButton("★ 规则讲解")
        rules_quick.setObjectName("headerBtn")
        rules_quick.clicked.connect(self.open_rule_guide)
        head.addWidget(rules_quick)

        minimize = QPushButton("收起到桌宠")
        minimize.setObjectName("headerBtn")
        minimize.clicked.connect(self.hide)
        head.addWidget(minimize)
        layout.addWidget(header_card)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._chat_tab(), "◎ 鲸鱼娘陪伴")
        self.game = GamePanel(settings, self.speaker, self, sprites=self.sprites)
        self.game.setObjectName("gameBoard")
        self.game.speech.connect(self._game_speech)
        self.game.speech_prepared.connect(self._game_speech_prepared)
        self.game.host_speech.connect(self._host_speech)
        self.game.host_speech_prepared.connect(self._host_speech_prepared)
        self.game.state_changed.connect(lambda state: self.react(state))
        self.game.rules_requested.connect(self.open_rule_guide)
        self.game.voice_record_requested.connect(self.toggle_recording)
        self.game.audition_requested.connect(self._audition_character)
        self.game.round_table_active.connect(self._set_round_table_mode)
        self.game.round_table_updated.connect(self._update_round_table)
        self.game.setMinimumHeight(600)
        game_scroll = QScrollArea()
        game_scroll.setWidgetResizable(True)
        game_scroll.setWidget(self.game)
        self.tabs.addTab(game_scroll, "◆ 狼人杀舞台")

        self.preferences = SettingsPanel(settings, self.speaker, self)
        self.preferences.saved.connect(self._settings_saved)
        self.tabs.addTab(self.preferences, "◇ 连接与偏好")

        self.fast_track = FastTrack(self)
        self.stage = ReactionStage(self.sprites, self.fast_track, self, speaker=self.speaker)
        self.stage.can_capture = lambda: not self.recorder.active and not self.transcribing
        self.stage_index = self.tabs.addTab(self.stage, "★ GPU 互动展台")
        self.stage.pose.connect(lambda state, actor: self.react(state, character=actor))
        self.stage.mic_selected.connect(self._apply_mic_device)

        self.rule_guide = RuleGuidePanel(settings, self.speaker, self.sprites, self)
        self.rule_guide.start_game_requested.connect(self.open_game)
        self.rule_guide.pet_react.connect(lambda state, text: self.react(state, text, character="deepseek"))
        self.rule_guide_index = self.tabs.addTab(self.rule_guide, "★ 桌宠讲规则")

        self.game.live_check.toggled.connect(self._game_input)
        self.game.camera_check.toggled.connect(self._game_input)
        self.fast_track.reaction.connect(self._game_reaction)
        self.fast_track.reaction.connect(lambda result: self.gpu_badge.setText(result.backend.split("（", 1)[0]))
        self.fast_track.preview_ready.connect(self._camera_preview)
        self.fast_track.error.connect(self._fast_error)
        layout.addWidget(self.tabs, 1)

        # Bottom global audio & status dock
        dock = QFrame()
        dock.setObjectName("glassCard")
        bar = QHBoxLayout(dock)
        bar.setContentsMargins(12, 8, 12, 8)
        bar.setSpacing(8)
        self.record_btn = QPushButton("● 录音")
        self.record_btn.setToolTip("点击开始，再次点击停止；识别结果先填入输入框，确认后发送。最长30秒。")
        self.record_btn.clicked.connect(self.toggle_recording)
        bar.addWidget(self.record_btn)
        self.continuous_btn = QPushButton("◎ 连续对话")
        self.continuous_btn.setToolTip(
            "主动开启后才收音：智能模式确认说完后发送，基础模式按固定停顿发送。"
            "智能模式最短判停等待只是候选，须由 SmartTurn 确认；桌宠回答时关麦，播完继续。"
            "再次点击结束。语音不会附带待发送图片，也不覆盖输入框草稿。"
        )
        self.continuous_btn.clicked.connect(self.toggle_voice_chat)
        bar.addWidget(self.continuous_btn)
        stop = QPushButton("■ 停止朗读")
        stop.clicked.connect(self.speaker.stop)
        bar.addWidget(stop)
        self.status = QLabel("就绪 · 录音先转文字，确认后发送 · 可随时听桌宠讲规则或开一局九大 AI 狼人杀")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        bar.addWidget(self.status, 1)
        layout.addWidget(dock)

        self.setCentralWidget(root)
        self.setAcceptDrops(True)
        self.tabs.currentChanged.connect(self._tab_changed)
        self._settings_saved(initial=True)
        self._apply_mic_device(getattr(settings, "mic_device", ""))
        self._setup_tray()
        self._start_voice_precache()
        self.add_message(
            "DeepSeek 鲸鱼娘",
            "你好呀！我是大肥鱼~ 你可以直接和我聊天看图，点击上方「★ 桌宠讲规则」听我讲解狼人杀玩法，或者切到「◆ 狼人杀舞台」和随机抽中的九大 AI 家族小伙伴同桌飙戏哦！",
            "assistant",
        )

    def _setup_tray(self):
        self.tray = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(self)
            self.tray.setIcon(self._icon())
            self.tray.setToolTip("AI 桌宠狼人杀 · 鲸鱼娘")
            menu = QMenu()
            menu.addAction("📖 听桌宠讲规则", self.open_rule_guide)
            menu.addAction("🐺 开一局狼人杀", self.open_game)
            menu.addAction("⚡ 打开 GPU 互动展台", self.open_stage)
            menu.addAction("💬 打开聊天", self.open_console)
            menu.addSeparator()
            menu.addAction("退出", self.close)
            self.tray.setContextMenu(menu)
            self.tray.activated.connect(
                lambda reason: self.open_console() if reason == QSystemTrayIcon.ActivationReason.DoubleClick else None
            )
            self.tray.show()

    def _icon(self):
        from PySide6.QtGui import QIcon
        return QIcon(self.sprites.pixmap())

    def _chat_tab(self):
        page = QWidget()
        layout = QHBoxLayout(page)
        layout.setContentsMargins(14, 14, 14, 8)
        layout.setSpacing(14)

        left_card = QFrame()
        left_card.setObjectName("glassCard")
        left = QVBoxLayout(left_card)
        left.setContentsMargins(14, 14, 14, 14)
        left.setSpacing(8)

        self.transcript = QTextEdit()
        self.transcript.setReadOnly(True)
        self.transcript.setStyleSheet(
            "QTextEdit { border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px; background: #f8fafc; }"
        )
        left.addWidget(self.transcript, 1)

        # Quick interactive prompt pills
        quick_row = QHBoxLayout()
        quick_row.setSpacing(6)
        quick_pills = (
            ("★ 听桌宠讲狼人杀规则", self.open_rule_guide),
            ("◆ 开一局九大 AI 狼人杀", self.open_game),
            ("★ 体验 MindSpore / CUDA 展台", self.open_stage),
        )
        for label_txt, handler in quick_pills:
            btn = QPushButton(label_txt)
            btn.setStyleSheet(
                "QPushButton { background: #eff6ff; color: #1d4ed8; border: 1px solid #bfdbfe;"
                "border-radius: 14px; padding: 5px 12px; font-size: 12px; font-weight: 600; }"
                "QPushButton:hover { background: #dbeafe; }"
            )
            btn.clicked.connect(handler)
            quick_row.addWidget(btn)
        quick_row.addStretch()
        left.addLayout(quick_row)

        self.attached = QLabel("")
        self.attached.setObjectName("muted")
        left.addWidget(self.attached)

        self.voice_preview = QLabel("")
        self.voice_preview.setObjectName("muted")
        self.voice_preview.setTextFormat(Qt.TextFormat.PlainText)
        self.voice_preview.setWordWrap(True)
        self.voice_preview.setMaximumHeight(58)
        self.voice_preview.hide()
        left.addWidget(self.voice_preview)

        self.input = InputBox()
        self.input.send_callback = self.send_chat
        self.input.setPlaceholderText("想聊点什么？也可以输入“开一局狼人杀”或“讲讲狼人杀规则”\nEnter 发送 · Shift+Enter 换行")
        self.input.setMaximumHeight(88)
        left.addWidget(self.input)

        actions = QHBoxLayout()
        image_btn = QPushButton("＋ 图片")
        image_btn.clicked.connect(self.pick_image)
        camera_btn = QPushButton("◎ 拍一张")
        camera_btn.clicked.connect(self.open_camera)
        clear_attachment = QPushButton("移除图片")
        clear_attachment.clicked.connect(lambda: self.attach_image(None))
        clear_chat = QPushButton("清空对话")
        clear_chat.clicked.connect(self.clear_chat)
        self.send_btn = QPushButton("发送 ↗")
        self.send_btn.setObjectName("primary")
        self.send_btn.clicked.connect(self.send_chat)
        for widget in (image_btn, camera_btn, clear_attachment, clear_chat):
            actions.addWidget(widget)
        actions.addStretch()
        actions.addWidget(self.send_btn)
        left.addLayout(actions)
        layout.addWidget(left_card, 1)

        # Right Whale-Girl showcase sidebar card
        side_card = QFrame()
        side_card.setObjectName("glassCard")
        side_card.setFixedWidth(272)
        side = QVBoxLayout(side_card)
        side.setContentsMargins(16, 16, 16, 16)
        side.setSpacing(10)

        self.portrait = QLabel()
        self.portrait.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.portrait.setFixedSize(238, 250)
        side.addWidget(self.portrait)

        label = QLabel("DeepSeek 鲸鱼娘 · 大肥鱼")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setStyleSheet("font-size: 16px; font-weight: 700; color: #1d4ed8;")
        side.addWidget(label)

        tip = QLabel("文字 · 图片 · 智能语音 · 规则导师\n图片仅在点击发送后上传；连续对话采用本地 Silero + SmartTurn 判停。")
        tip.setObjectName("muted")
        tip.setWordWrap(True)
        tip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        side.addWidget(tip)

        self.preview = QLabel("拖入图片或点击左侧添加")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setFixedSize(238, 118)
        self.preview.setStyleSheet(
            "border: 1px dashed #94a3b8; border-radius: 12px; color: #64748b; background: #f8fafc;"
        )
        side.addWidget(self.preview)

        rules_btn = QPushButton("★ 听鲸鱼娘讲狼人杀规则")
        rules_btn.clicked.connect(self.open_rule_guide)
        side.addWidget(rules_btn)

        game = QPushButton("◆ 开一局狼人杀")
        game.setObjectName("primary")
        game.clicked.connect(self.open_game)
        side.addWidget(game)
        side.addStretch()
        layout.addWidget(side_card)
        return page

    def add_message(self, name, text, role="assistant"):
        cursor = self.transcript.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not self.transcript.document().isEmpty():
            cursor.insertText("\n\n")
        fmt = cursor.charFormat()
        fmt.setFontWeight(QFont.Weight.Bold)
        color = "#1d4ed8" if role == "assistant" else "#0f766e" if role == "user" else "#64748b"
        fmt.setForeground(QColor(color))
        cursor.setCharFormat(fmt)
        cursor.insertText(name + "\n")
        fmt.setFontWeight(QFont.Weight.Normal)
        fmt.setForeground(QColor("#1e293b"))
        cursor.setCharFormat(fmt)
        cursor.insertText(str(text))
        self.transcript.setTextCursor(cursor)
        self.transcript.ensureCursorVisible()

    def _run(self, fn, callback, error=None):
        job = Job(fn)
        self.jobs.add(job)
        job.signals.result.connect(callback, Qt.ConnectionType.QueuedConnection)
        job.signals.error.connect(error or self._chat_error, Qt.ConnectionType.QueuedConnection)
        job.signals.finished.connect(lambda: self.jobs.discard(job), Qt.ConnectionType.QueuedConnection)
        self.pool.start(job)

    def send_chat(self):
        self._submit_chat(self.input.toPlainText().strip(), self.attachment)

    def _submit_chat(self, text, attachment=None, *, from_voice=False):
        if self.busy or self.closed:
            return
        if self.recorder.active or self.transcribing:
            self._status("请先停止录音并等待识别完成，再确认发送。")
            return
        if not text and not attachment:
            if from_voice:
                self.voice_chat.reply_finished()
            return
        if len(text) > 8000:
            self._status("本次文字较长，请缩短到8000字以内。")
            if from_voice:
                self.voice_chat.reply_finished()
            return
        if is_game_command(text) and attachment is None:
            if not from_voice:
                self.input.clear()
            self.open_game()
            return
        voice_generation = self.voice_chat.generation if self.voice_chat.enabled else None
        self.voice_chat.request_started()
        self.add_message("你", text + ("\n[图片：" + attachment.name + "]" if attachment else ""), "user")
        if not from_voice:
            self.input.clear()
        self.busy = True
        self.send_btn.setEnabled(False)
        self._status("正在思考…" + (" 本地演示不会调用模型" if self.settings.is_demo else ""))
        self.react("thinking", "让我想一想…")
        epoch = self.epoch
        settings = copy.deepcopy(self.settings)
        history = copy.deepcopy(self.history)
        if not from_voice:
            self.attach_image(None)

        def done(reply):
            if epoch != self.epoch or self.closed:
                return
            self.history.extend([reply.user_message, {"role": "assistant", "content": reply.text}])
            self.history = self.history[-24:]
            self.add_message("鲸鱼娘" + (" · 本地演示" if settings.is_demo else ""), reply.text)
            self.busy = False
            self.send_btn.setEnabled(True)
            self.react(reply.emotion, reply.text)
            self._status("回复完成 · 可以继续聊天")
            current_voice = self.voice_chat.enabled and voice_generation == self.voice_chat.generation
            if voice_generation is None or current_voice:
                self.speaker.say(reply.text)
            if current_voice:
                self.voice_chat.reply_finished()

        def error(message):
            if epoch == self.epoch and not self.closed:
                self._chat_error(message)

        self._run(lambda: respond(settings, history, text, attachment, self.perception), done, error)

    def _chat_error(self, message):
        self.busy = False
        self.send_btn.setEnabled(True)
        self.add_message("连接提示", message, "system")
        self.react("sad", "这次连接没有成功，请查看提示。")
        self._status(message)
        self.voice_chat.reply_finished()

    def react(self, state="idle", text="", *, character="deepseek"):
        self.pet.character = character
        self.pet.react(state, text)
        pixmap = self.sprites.scaled(state, "deepseek", 232, 246)
        if self.portrait.pixmap().cacheKey() != pixmap.cacheKey():
            self.portrait.setPixmap(pixmap)

    def _speech_state(self, active):
        if hasattr(self, "fast_track"):
            self.fast_track.suppress_audio = active
        if not self.closed:
            actor = self.game.character_for(self.game._speaking_actor) if hasattr(self, "game") else None
            self.react(
                "speaking" if active else ("thinking" if self.busy else "idle"),
                character=actor.key if actor and active else "deepseek",
            )

    def _start_voice_precache(self):
        """Warm up local MP3 cache on app launch so auditions, rules & host cues play instantly."""
        if os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen":
            return
        if not hasattr(self.speaker, "precache_async"):
            return
        items: list[tuple[str, object | None, str]] = []
        # 1. All 9 AI characters' audition lines
        for actor in CAST:
            if actor.sample_line:
                items.append((actor.sample_line, actor, "happy"))
        # 2. All 5 Rule Guide slides narrated by Whale-Girl
        whale = get_character("deepseek")
        for slide in RULE_SLIDES:
            items.append((slide.speech, whale, slide.emotion))
        # 3. Standard Host cues for the preview Host character
        host = getattr(self.game, "host_character", HOST_CHARACTER)
        for cue_text in STANDARD_HOST_CUES.values():
            items.append((cue_text, host, "idle"))
        self.speaker.precache_async(items)

    def _apply_mic_device(self, device_name: str):
        name = str(device_name or "")
        self.settings.mic_device = name
        if hasattr(self.recorder, "preferred_device_name"):
            self.recorder.preferred_device_name = name
        if hasattr(self.listener, "preferred_device_name"):
            self.listener.preferred_device_name = name
        if hasattr(self, "fast_track"):
            self.fast_track.preferred_mic_name = name

    def _set_round_table_mode(self, enabled: bool):
        if enabled:
            self.pet.hide()
            self.round_table_pet.show()
            self.round_table_pet.raise_()
        else:
            self.round_table_pet.hide()
            if not self.closed:
                self.pet.show()

    def _update_round_table(self, payload: dict):
        self.round_table_pet.sync_table(**payload)

    def _game_speech(self, text, seat):
        if self.voice_chat.enabled or self.recorder.active or self.transcribing:
            return
        actor = self.game.character_for(seat)
        self.react("speaking", f"{seat}号：{text}", character=actor.key if actor else "deepseek")
        if actor:
            self.speaker.say(text, character=actor, tone=self.game.speech_emotion)
        else:
            self.speaker.say(text)

    def _game_speech_prepared(self, text, seat, audio_path):
        if self.voice_chat.enabled or self.recorder.active or self.transcribing:
            return
        actor = self.game.character_for(seat)
        self.react("speaking", f"{seat}号：{text}", character=actor.key if actor else "deepseek")
        if hasattr(self.speaker, "play_prepared"):
            self.speaker.play_prepared(audio_path, text, character=actor, tone=self.game.speech_emotion)
        elif actor:
            self.speaker.say(text, character=actor, tone=self.game.speech_emotion)
        else:
            self.speaker.say(text)

    def _host_speech(self, text):
        if self.voice_chat.enabled or self.recorder.active or self.transcribing:
            return
        host = getattr(self.game, "host_character", HOST_CHARACTER)
        self.react("speaking", text, character=host.key)
        self.speaker.say(text, character=host)

    def _host_speech_prepared(self, text, host_char, audio_path):
        if self.voice_chat.enabled or self.recorder.active or self.transcribing:
            return
        host = host_char or getattr(self.game, "host_character", HOST_CHARACTER)
        self.react("speaking", text, character=host.key)
        if hasattr(self.speaker, "play_prepared"):
            self.speaker.play_prepared(audio_path, text, character=host, tone="idle")
        else:
            self.speaker.say(text, character=host)

    def _audition_character(self, key: str):
        actor = get_character(key)
        self.react("speaking", actor.sample_line, character=actor.key)
        self.speaker.say(actor.sample_line, character=actor, tone="happy")
        self._status(f"◎ 正在试听 {actor.name}（{actor.voice_style}）")

    def _camera_preview(self, pixmap):
        if self.tabs.currentIndex() == 1:
            self.game.update_camera_preview(pixmap)

    def _game_input(self):
        if self.tabs.currentIndex() != 1:
            return
        mic, camera = self.game.live_check.isChecked(), self.game.camera_check.isChecked()
        if mic or camera:
            if self.recorder.active or self.transcribing:
                self._stop_game_input()
                self.game.live_result.setText("请先结束当前录音或识别。")
                return
            self.game.live_result.setText("⚡ 等待现场输入（MindSpore / CUDA 快轨）…")
            self.fast_track.start(mic, camera)
        else:
            self._stop_game_input()

    def _stop_game_input(self):
        self.fast_track.stop()
        for control in (self.game.live_check, self.game.camera_check):
            control.blockSignals(True)
            control.setChecked(False)
            control.blockSignals(False)
        self.game.clear_fast_reaction()

    def _fast_error(self, message):
        if self.tabs.currentIndex() == 1:
            if not self.fast_track.timer.isActive():
                self._stop_game_input()
            self.game.live_result.setText(message)

    def _game_reaction(self, result):
        if self.tabs.currentIndex() != 1 or not self.fast_track.timer.isActive():
            return
        self.game.fast_reaction(result)
        if not self.speaker.active:
            self.pet.character = "deepseek"
            self.pet.react(result.state)

    def _status(self, text):
        if hasattr(self, "status"):
            self.status.setText(text)

    def open_console(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def open_game(self):
        self._stop_voice_chat("已结束连续对话；狼人杀可用手动录音填写发言草稿。")
        self.open_console()
        self.tabs.setCurrentIndex(1)
        if not getattr(self.game, "game", None) or self.game.game.phase == "ended":
            self.game.start_game()

    def open_rule_guide(self):
        self._stop_voice_chat("已切换到规则讲解模式。")
        self.open_console()
        self.tabs.setCurrentIndex(self.rule_guide_index)
        self.rule_guide.go_to(self.rule_guide.current_index, speak=self.rule_guide.auto_speak_check.isChecked())

    def open_stage(self):
        self._stop_voice_chat("已切换到 MindSpore / CUDA 双轨互动展台。")
        self.open_console()
        self.tabs.setCurrentIndex(self.stage_index)

    def pick_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择一张图片", "", "图片 (*.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            self.attach_image(path)

    def attach_image(self, path):
        if path:
            candidate = Path(path)
            pixmap = QPixmap(str(candidate))
            if pixmap.isNull():
                self._status("这不是可读取的图片。")
                return
            self.attachment = candidate
            self.attached.setText("待发送图片：" + candidate.name + "（可添加问题后一起发送）")
            self.preview.setPixmap(
                pixmap.scaled(228, 110, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            )
            self.tabs.setCurrentIndex(0)
        else:
            self.attachment = None
            self.attached.clear()
            self.preview.clear()
            self.preview.setText("拖入图片或点击左侧添加")

    def open_camera(self):
        self._stop_game_input()
        self.stage.deactivate()
        dialog = CameraDialog(self, device_id=self.fast_track.preferred_camera_id)
        dialog.captured.connect(self.attach_image)
        dialog.exec()

    def toggle_recording(self):
        if self.tabs.currentIndex() == self.stage_index and not self.recorder.active:
            return
        if self.tabs.currentIndex() == 1:
            self._stop_game_input()
        if self.closed:
            return
        if self.transcribing:
            self._status("正在识别上一段语音，请稍候。")
            return
        if self.busy:
            self._status("请等当前回复完成后再开始录音。")
            return
        if self.recorder.active:
            self.recorder.stop()
            return
        if not self.settings.asr_path.is_dir():
            self._record_error("尚未准备本地语音模型。请按 README 运行 scripts/download_asr_model.py，或在连接设置中选择模型目录。")
            return
        self._stop_voice_chat()
        self.speaker.stop()
        self._pause_game_for_audio()
        self._record_destination = self.tabs.currentIndex()
        self.recorder.start(ROOT / "runtime" / "recording.wav")
        if self.recorder.active:
            self.record_btn.setText("■ 停止录音")
            self.react("listening", "我在听，点击停止后会先转成文字。")
            self._status("录音中 · 最长30秒 · 识别后可编辑确认")

    def _transcribe(self, path):
        self.transcribing = True
        self.record_btn.setText("● 录音")
        self.record_btn.setEnabled(False)
        self._status("正在本地识别语音…")
        destination = self._record_destination if self._record_destination is not None else self.tabs.currentIndex()
        self._record_destination = None

        def done(text):
            self.transcribing = False
            self._resume_game_auto()
            if self.closed:
                return
            self.record_btn.setEnabled(self.tabs.currentIndex() != self.stage_index)
            try:
                Path(path).unlink(missing_ok=True)
            except OSError:
                pass
            if not text.strip():
                self._record_error("没有识别出文字，请靠近麦克风再试。")
                return
            if destination == 1:
                self.game.submit_speech_text(text)
            else:
                self.tabs.setCurrentIndex(0)
                self.input.setPlainText(text)
            self.react("happy", "听到啦，请确认识别文字再发送。")
            self._status("识别完成 · 文字可以编辑后再提交")

        def failed(message):
            self.transcribing = False
            self._resume_game_auto()
            if self.closed:
                return
            self.record_btn.setEnabled(self.tabs.currentIndex() != self.stage_index)
            Path(path).unlink(missing_ok=True)
            self._record_error(message)

        model_path = self.settings.asr_path
        if self._asr is None or self._asr.model_path != model_path:
            self._asr = VoskRecognizer(model_path)
        recognizer = self._asr
        self._run(lambda: recognizer.transcribe(path), done, failed)

    def _resume_game_auto(self):
        previous = self._restore_game_auto
        self._restore_game_auto = None
        if previous is not None and not self.closed:
            self.game.auto_check.setChecked(previous)
            self.game.set_input_paused(False)

    def _pause_game_for_audio(self):
        if self._restore_game_auto is None:
            self._restore_game_auto = self.game.auto_check.isChecked()
        self.game.auto_check.setChecked(False)
        self.game.set_input_paused(True)

    def _can_listen(self):
        return (
            not self.closed and not self.busy and not self.transcribing
            and not self.recorder.active and self.tabs.currentIndex() == 0
        )

    def toggle_voice_chat(self):
        if self.voice_chat.enabled:
            self._stop_voice_chat("连续对话已关闭 · 麦克风已停止")
            return
        if self.closed:
            return
        if self.busy or self.transcribing or self.recorder.active:
            self._status("请先结束当前录音、识别或回复，再开启连续对话。")
            return
        if not self.settings.asr_path.is_dir():
            self._record_error("尚未准备本地语音模型。请按 README 下载模型或在设置中选择模型目录。")
            return
        self.tabs.setCurrentIndex(0)
        self.speaker.stop()
        self._pause_game_for_audio()
        self.voice_chat.start(
            self.settings.asr_path,
            silence_ms=self.settings.voice_silence_ms,
            energy_threshold=self.settings.voice_energy_threshold,
            max_utterance_s=self.settings.voice_max_utterance_s,
            endpoint_mode=self.settings.voice_endpoint_mode,
            vad_threshold=self.settings.voice_vad_threshold,
            turn_threshold=self.settings.voice_turn_threshold,
            min_pause_ms=self.settings.voice_min_pause_ms,
            turn_timeout_ms=self.settings.voice_turn_timeout_ms,
            vad_model_path=self.settings.voice_vad_path,
            turn_model_path=self.settings.voice_turn_path,
        )

    def _stop_voice_chat(self, message=None):
        if not self.voice_chat.enabled:
            return
        self.voice_chat.stop()
        self.speaker.stop()
        self._resume_game_auto()
        if message:
            self._status(message)

    def _voice_state(self, state):
        enabled = self.voice_chat.enabled
        self.continuous_btn.setText("■ 结束对话" if enabled else "◎ 连续对话")
        self.voice_preview.setVisible(enabled)
        if state == "off":
            self._resume_game_auto()
        smart = self.settings.voice_endpoint_mode == "smart"
        mode = "智能连续对话" if smart else "基础连续对话"
        listening = (
            f"{mode} · 正在收音，由模型确认说完；最长停顿等待 {self.settings.voice_turn_timeout_ms / 1000:g} 秒"
            if smart else
            f"{mode} · 正在收音，停顿约 {self.settings.voice_silence_ms / 1000:g} 秒后回答"
        )
        messages = {
            "starting": f"{mode} · 正在准备本地识别{'与判停模型' if smart else ''}，尚未收音…",
            "listening": listening,
            "thinking": "连续对话 · 正在回答，收音已暂停",
            "speaking": "连续对话 · 正在朗读，收音已暂停",
            "cooldown": "连续对话 · 即将继续听你说话…",
        }
        if enabled:
            message = messages.get(state, "连续对话")
            self.voice_preview.setText(message)
            self._status(message)
            if state == "listening":
                self.react("listening", "我在听，你说完后我会自动回答。")

    def _voice_partial(self, text):
        if self.voice_chat.enabled and text:
            self.voice_preview.setText("正在听：" + text[-180:])

    def _voice_utterance(self, text):
        if self.voice_chat.enabled:
            self._submit_chat(text, from_voice=True)

    def _voice_error(self, message):
        self.speaker.stop()
        self._resume_game_auto()
        self.react("sad", "连续对话已停止，请查看收音提示。")
        self._status(message)

    def _tab_changed(self, index):
        if index != 0:
            self._stop_voice_chat("离开聊天页，连续对话已关闭。")
        if index != 1:
            self._stop_game_input()
        if index != self.stage_index:
            self.stage.deactivate()
            self.react("idle")
        self.game.set_input_paused(index in {self.stage_index, self.rule_guide_index}, source="stage")
        self.record_btn.setEnabled(not self.transcribing and (index != self.stage_index or self.recorder.active))

    def _record_error(self, message):
        self._resume_game_auto()
        self.record_btn.setText("● 录音")
        self.react("sad", "语音暂时不可用，文字输入仍可使用。")
        self._status(message)

    def _settings_saved(self, initial=False):
        if not initial:
            self._stop_voice_chat()
        identity = self._current_connection_identity()
        connection_changed = identity != self._connection_identity
        self._connection_identity = identity
        if connection_changed:
            self._reset_chat_context()
            self.game.connection_changed()
            mode = "本地演示" if self.settings.is_demo else "API 对话"
            self.add_message("运行模式", f"已切换为{mode}，旧对话上下文已重置。可以直接开始新的聊天。", "system")
        self.mode_badge.setText(
            "本地演示 · 未调用对话 API" if self.settings.is_demo else "● DeepSeek API · " + self.settings.model
        )
        self.speaker.configure()
        self._apply_mic_device(getattr(self.settings, "mic_device", ""))
        self.pet.set_size(self.settings.pet_size)
        self.react("idle")
        if not initial:
            self._status(
                ("连接设置已切换 · 已重置对话上下文" if connection_changed else "设置已保存")
                + " · API Key 仅保留在本次会话"
            )

    def _current_connection_identity(self):
        return (
            self.settings.is_demo,
            self.settings.base_url.strip().rstrip("/"),
            self.settings.model,
            self.settings.vision_model,
            hashlib.sha256(self.settings.api_key.encode("utf-8")).digest(),
        )

    def _reset_chat_context(self):
        self.epoch += 1
        self.history.clear()
        self.busy = False
        self.send_btn.setEnabled(True)
        self.speaker.stop()

    def clear_chat(self):
        self._stop_voice_chat()
        self._reset_chat_context()
        self.transcript.clear()
        self.react("idle", "新的聊天开始啦。")

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and any(u.isLocalFile() for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if urls and urls[0].isLocalFile():
            self.attach_image(urls[0].toLocalFile())
            event.acceptProposedAction()

    def closeEvent(self, event):
        self.closed = True
        self.epoch += 1
        self.voice_chat.stop()
        self.fast_track.shutdown()
        self.recorder.cancel()
        if hasattr(self.speaker, "shutdown"):
            self.speaker.shutdown()
        else:
            self.speaker.stop()
        self.game.cleanup()
        self.round_table_pet.close()
        self.pet.close()
        if self.tray:
            self.tray.hide()
        event.accept()
        QApplication.instance().quit()
