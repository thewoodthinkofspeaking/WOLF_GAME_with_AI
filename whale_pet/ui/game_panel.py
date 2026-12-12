"""Six-seat Werewolf Arena with Drawn AI Host, Role Card & Action Popups, Strict Audio-Text Sync & Floating Round Table."""
from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import re
import time

from PySide6.QtCore import Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QMessageBox, QPlainTextEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from whale_pet.game import (
    CAST, Character, GameEngine, ROLE_NAMES,
    build_roster_summary, draw_host_and_cast, generate_host_narration, get_next_ai_action,
)
from whale_pet.game.engine import TARGET_ACTIONS
from whale_pet.services.fast_track import (
    INTENTS, STATES, infer_intent_from_text, reaction_for_character,
)
from whale_pet.services.llm import LLMClient
from whale_pet.workers import Job
from .pet_window import SpriteStore
from .role_dialogs import RoleCardDialog, TurnActionDialog


def _rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r}, {g}, {b}, {alpha:.2f})"


def _label(text: str = "", *, wrap: bool = False) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    return label


class GamePanel(QWidget):
    """One to three human seats with independently observed AI seats + drawn non-playing AI Host."""

    speech = Signal(str, int)
    speech_prepared = Signal(str, int, object)
    host_speech = Signal(str)
    host_speech_prepared = Signal(str, object, object)
    state_changed = Signal(str)
    rules_requested = Signal()
    voice_record_requested = Signal()
    audition_requested = Signal(str)
    round_table_active = Signal(bool)
    round_table_updated = Signal(dict)

    def __init__(self, settings, speaker, parent=None, *, sprites=None):
        super().__init__(parent)
        self.settings = settings
        self.speaker = speaker
        self.game: GameEngine | None = None
        self.sprites = sprites or SpriteStore()
        self.cast: dict[int, Character] = {}
        self._preview_host, self._preview_cast = draw_host_and_cast(5)
        self.host_character: Character = self._preview_host
        self.enable_popups = os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen"
        self.private_seat = None
        self._speaking_actor = None
        self._host_speaking = False
        self._host_pending = False
        self._host_after = None
        self._voice_publish = None
        self._announced_turns = set()
        self._action_dialog = None
        self._last_lineup = None
        self.speech_emotion = "idle"
        self._live_pose = "idle"
        self._seat_poses: dict[int, str] = {}
        self._seat_bubbles: dict[int, str] = {}
        self._latest_human_cue: str = ""
        self._prompted_turn_key: tuple[int, str, int | None, str | None] | None = None
        self._last_seer_notice_count: dict[int, int] = {}
        self._host_line: str = (
            f"本局已抽选【{self.host_character.name}】担任主持人（不参与游戏）！"
            "点击「开一局狼人杀」暗箱发身份牌，听我语音指引即可开玩！"
        )
        self._epoch = 0
        self._host_epoch = 0
        self._busy = False
        self._closed = False
        self._input_paused = False
        self._pause_reasons = set()
        self._jobs: dict[int, Job] = {}
        self._host_jobs: dict[int, Job] = {}
        self._pool = QThreadPool.globalInstance()
        self._host_pool = QThreadPool(self)
        self._host_pool.setMaxThreadCount(1)
        self._awaiting_speech = False
        self._speech_started = 0.0
        self._next_timer = QTimer(self)
        self._next_timer.setSingleShot(True)
        self._next_timer.timeout.connect(self._advance)
        self._speech_timer = QTimer(self)
        self._speech_timer.setInterval(180)
        self._speech_timer.timeout.connect(self._check_speech)
        self._pose_timer = QTimer(self, interval=1800, singleShot=True)
        self._pose_timer.timeout.connect(self._clear_peer_poses)
        self._make_ui()
        if hasattr(self.speaker, "speaking"):
            self.speaker.speaking.connect(self._speaker_changed)
        if hasattr(self.speaker, "playback_started"):
            self.speaker.playback_started.connect(self._publish_voice)
        self._refresh()

    def _make_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 10)
        root.setSpacing(10)

        top_card = QFrame()
        top_card.setObjectName("glassCard")
        top_layout = QVBoxLayout(top_card)
        top_layout.setContentsMargins(14, 10, 14, 10)
        top_layout.setSpacing(8)

        heading = QHBoxLayout()
        title = _label("◆ 月夜六人狼人杀 · AI 族圆桌舞台")
        title.setStyleSheet("font-size: 18px; font-weight: 700; color: #0f172a;")
        self.mode_label = _label()
        self.mode_label.setStyleSheet(
            "background: #ecfeff; color: #0e7490; font-weight: 700; font-size: 12px;"
            "border: 1px solid #a5f3fc; border-radius: 10px; padding: 4px 10px;"
        )
        heading.addWidget(title)
        heading.addStretch()
        heading.addWidget(self.mode_label)
        top_layout.addLayout(heading)

        controls = QHBoxLayout()
        controls.setSpacing(8)
        self.human_count = QComboBox()
        for count in (1, 2, 3):
            self.human_count.addItem(f"{count} 位真人 + {6 - count} AI", count)
        self.board_mode = QComboBox()
        self.board_mode.addItem("经典局 · 2狼 1预 1女巫 2民", True)
        self.board_mode.addItem("教学局 · 1狼 1预 4民", False)
        self.redraw_button = QPushButton("★ 重抽主持与 AI 阵容")
        self.redraw_button.setToolTip("从九大 AI 族中随机抽选 1 位主持人（不参战）+ 若干 AI 玩家")
        self.redraw_button.clicked.connect(self.redraw_ai_roster)
        self.rules_button = QPushButton("★ 桌宠讲规则")
        self.rules_button.clicked.connect(self.rules_requested.emit)
        self.start_button = QPushButton("● 开一局狼人杀")
        self.start_button.setObjectName("primary")
        self.start_button.clicked.connect(self.start_game)
        self.stop_button = QPushButton("■ 停止")
        self.stop_button.clicked.connect(self.stop_game)
        self.auto_check = QCheckBox("自动推进 AI")
        self.auto_check.setChecked(True)
        self.auto_check.toggled.connect(self._auto_changed)
        self.next_button = QPushButton("继续 AI 回合")
        self.next_button.clicked.connect(lambda: self._advance(manual=True))

        for w in (self.human_count, self.board_mode, self.redraw_button, self.rules_button,
                  self.start_button, self.stop_button):
            controls.addWidget(w)
        controls.addStretch()
        controls.addWidget(self.auto_check)
        controls.addWidget(self.next_button)
        top_layout.addLayout(controls)

        # 9-AI Clan Pool Strip (shows who is drawn as Host + who are drawn as Players)
        pool_row = QHBoxLayout()
        pool_row.setSpacing(6)
        pool_lbl = _label("★ AI 族卡池:")
        pool_lbl.setStyleSheet("font-size: 12px; font-weight: 700; color: #475569;")
        pool_row.addWidget(pool_lbl)
        self._clan_pills: dict[str, QLabel] = {}
        for actor in CAST:
            pill = QLabel(actor.brand or actor.name)
            pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pill.setToolTip(f"{actor.name} · {actor.voice_style}\n{actor.archetype}")
            pool_row.addWidget(pill)
            self._clan_pills[actor.key] = pill
        pool_row.addStretch()
        top_layout.addLayout(pool_row)
        root.addWidget(top_card)

        # Drawn Host AI Spotlight Banner + Drawn Speaking Order Ribbon
        host_card = QFrame()
        host_card.setObjectName("hostBanner")
        host_card.setStyleSheet(
            "QFrame#hostBanner { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #1e293b, stop:1 #1e3a5f);"
            "border-radius: 14px; border: 1px solid #334155; }"
        )
        host_layout = QHBoxLayout(host_card)
        host_layout.setContentsMargins(14, 10, 14, 10)
        host_layout.setSpacing(12)

        self.host_avatar = QLabel()
        self.host_avatar.setFixedSize(64, 64)
        self.host_avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        host_layout.addWidget(self.host_avatar)

        host_text_col = QVBoxLayout()
        host_text_col.setSpacing(4)
        host_top_row = QHBoxLayout()
        self.host_name_label = QLabel()
        self.host_name_label.setStyleSheet("color: #fbbf24; font-weight: 700; font-size: 13px; background: transparent;")
        self.host_voice_check = QCheckBox("主持语音指引")
        self.host_voice_check.setChecked(True)
        self.host_voice_check.setStyleSheet("color: #e2e8f0; font-size: 12px; font-weight: 600;")
        self.host_audition_btn = QPushButton("◎ 试听主持")
        self.host_audition_btn.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,0.14); color: #fef3c7; border: 1px solid rgba(251,191,36,0.5);"
            "border-radius: 8px; padding: 3px 9px; font-size: 11px; }"
            "QPushButton:hover { background: rgba(255,255,255,0.24); }"
        )
        self.host_audition_btn.clicked.connect(lambda: self.audition_requested.emit(self.host_character.key))
        self.phase_label = _label("尚未开局")
        self.phase_label.setStyleSheet(
            "background: #334155; color: #e2e8f0; font-weight: 700; font-size: 12px;"
            "border-radius: 9px; padding: 3px 10px;"
        )
        host_top_row.addWidget(self.host_name_label)
        host_top_row.addStretch()
        host_top_row.addWidget(self.host_voice_check)
        host_top_row.addWidget(self.host_audition_btn)
        host_top_row.addWidget(self.phase_label)
        host_text_col.addLayout(host_top_row)

        self.host_speech_label = _label(self._host_line, wrap=True)
        self.host_speech_label.setStyleSheet("color: #f8fafc; font-size: 13px; background: transparent;")
        host_text_col.addWidget(self.host_speech_label)

        self.order_ribbon = _label("★ 发言顺序：开局天亮后由本局主持人随机抽签并语音点名", wrap=True)
        self.order_ribbon.setStyleSheet("color: #7dd3fc; font-size: 12px; font-weight: 600; background: transparent;")
        host_text_col.addWidget(self.order_ribbon)
        host_layout.addLayout(host_text_col, 1)
        root.addWidget(host_card)

        # 6-Seat Round Table Showcase Grid
        board = QGridLayout()
        board.setSpacing(10)
        self.seat_frames: dict[int, QFrame] = {}
        self.seat_labels: dict[int, QLabel] = {}
        self.seat_badges: dict[int, QLabel] = {}
        self.seat_pictures: dict[int, QLabel] = {}
        self.seat_audition_buttons: dict[int, QPushButton] = {}
        for seat in range(1, 7):
            card = QFrame()
            card.setObjectName("seatCard")
            card.setMinimumHeight(100)
            layout = QHBoxLayout(card)
            layout.setContentsMargins(10, 7, 10, 7)
            layout.setSpacing(10)

            picture = _label()
            picture.setFixedSize(78, 78)
            picture.setAlignment(Qt.AlignmentFlag.AlignCenter)

            info_col = QVBoxLayout()
            info_col.setSpacing(3)
            top_seat_row = QHBoxLayout()
            top_seat_row.setSpacing(4)
            text = _label(f"{seat} 号", wrap=True)
            text.setStyleSheet("font-size: 13px; font-weight: 700; color: #0f172a; background: transparent;")
            aud_btn = QPushButton("◎ 试听")
            aud_btn.setFixedHeight(22)
            aud_btn.setStyleSheet(
                "QPushButton { background: #eff6ff; color: #1d4ed8; border: 1px solid #bfdbfe;"
                "border-radius: 7px; padding: 1px 7px; font-size: 11px; font-weight: 600; }"
                "QPushButton:hover { background: #dbeafe; }"
            )
            aud_btn.clicked.connect(lambda _checked=False, s=seat: self._audition_seat(s))
            top_seat_row.addWidget(text, 1)
            top_seat_row.addWidget(aud_btn, 0, Qt.AlignmentFlag.AlignTop)
            badge = _label("待机呼吸", wrap=True)
            badge.setStyleSheet("font-size: 11px; color: #475569; background: transparent;")
            info_col.addLayout(top_seat_row)
            info_col.addWidget(badge)
            info_col.addStretch()

            layout.addWidget(picture)
            layout.addLayout(info_col, 1)
            self.seat_frames[seat] = card
            self.seat_labels[seat] = text
            self.seat_badges[seat] = badge
            self.seat_pictures[seat] = picture
            self.seat_audition_buttons[seat] = aud_btn
            board.addWidget(card, (seat - 1) // 3, (seat - 1) % 3)
        root.addLayout(board)

        # Bottom Dual-Column Stage
        body = QHBoxLayout()
        body.setSpacing(12)
        private_column = QVBoxLayout()
        private_column.setSpacing(8)
        public_column = QVBoxLayout()
        public_column.setSpacing(8)
        body.addLayout(private_column, 5)
        body.addLayout(public_column, 6)
        root.addLayout(body, 1)

        self.private_box = QGroupBox("■ 私有身份牌（仅限本人查看）")
        private_layout = QVBoxLayout(self.private_box)
        private_layout.setSpacing(6)
        handoff = QHBoxLayout()
        self.private_picker = QComboBox()
        self.reveal_button = QPushButton("◎ 查看所选席位")
        self.reveal_button.clicked.connect(self._toggle_private)
        self.role_card_button = QPushButton("★ 弹出身份牌")
        self.role_card_button.clicked.connect(self.show_current_role_card)
        self.private_picker.currentIndexChanged.connect(self._hide_private)
        handoff.addWidget(self.private_picker)
        handoff.addWidget(self.reveal_button)
        handoff.addWidget(self.role_card_button)
        handoff.addStretch()
        private_layout.addLayout(handoff)
        self.private_label = _label("开局后会自动弹出专属身份牌，也可随时点击「弹出身份牌」回顾。", wrap=True)
        self.private_label.setStyleSheet("color: #1e293b; font-size: 13px;")
        private_layout.addWidget(self.private_label)
        private_column.addWidget(self.private_box)

        self.input_box = QGroupBox("• 你的回合行动台")
        input_layout = QVBoxLayout(self.input_box)
        input_layout.setSpacing(6)
        self.turn_label = _label("点击「开一局狼人杀」开始，听从主持人语音指示游玩即可！", wrap=True)
        self.turn_label.setStyleSheet("font-weight: 600; color: #1e3a8a;")
        input_layout.addWidget(self.turn_label)
        self.speech_input = QPlainTextEdit()
        self.speech_input.setPlaceholderText("轮到你发言时，直接点下方「麦克风语音发言」或输入文字提交…")
        self.speech_input.setFixedHeight(64)
        input_layout.addWidget(self.speech_input)
        action_row = QHBoxLayout()
        self.target_label = _label("选择目标")
        self.target_combo = QComboBox()
        self.popup_action_button = QPushButton("★ 弹出选择窗")
        self.popup_action_button.clicked.connect(self._open_turn_action_dialog)
        self.mic_speech_button = QPushButton("● 麦克风语音发言")
        self.mic_speech_button.clicked.connect(self.voice_record_requested.emit)
        self.submit_button = QPushButton("提交行动")
        self.submit_button.setObjectName("primary")
        self.submit_button.clicked.connect(self._submit_human)
        action_row.addWidget(self.target_label)
        action_row.addWidget(self.target_combo, 1)
        action_row.addWidget(self.popup_action_button)
        action_row.addWidget(self.mic_speech_button)
        action_row.addWidget(self.submit_button)
        input_layout.addLayout(action_row)
        private_column.addWidget(self.input_box, 1)

        # Public Blackboard + Memory Isolation Audit Tabs
        self.board_tabs = QTabWidget()
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(140)
        self.log.setStyleSheet(
            "QPlainTextEdit { background: #ffffff; border: 0; padding: 10px; font-size: 13px; color: #1e293b; }"
        )
        self.board_tabs.addTab(self.log, "◆ 公共黑板（音画同步）")

        self.isolation_view = QPlainTextEdit()
        self.isolation_view.setReadOnly(True)
        self.isolation_view.setMinimumHeight(140)
        self.isolation_view.setStyleSheet(
            "QPlainTextEdit { background: #f8fafc; border: 0; padding: 10px; font-size: 12px; color: #334155; }"
        )
        self.board_tabs.addTab(self.isolation_view, "■ 记忆隔离透视")
        public_column.addWidget(self.board_tabs, 1)

        # Fast-track MindSpore / CUDA live bar
        live_card = QFrame()
        live_card.setStyleSheet("QFrame { background: #f1f5f9; border: 1px solid #cbd5e1; border-radius: 10px; }")
        live_row = QHBoxLayout(live_card)
        live_row.setContentsMargins(10, 6, 10, 6)
        live_row.setSpacing(8)
        self.cam_mini_preview = QLabel("摄像头\n待机")
        self.cam_mini_preview.setFixedSize(84, 50)
        self.cam_mini_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cam_mini_preview.setStyleSheet(
            "background: #0f172a; color: #94a3b8; border-radius: 7px; font-size: 10px;"
        )
        live_row.addWidget(self.cam_mini_preview)
        live_controls_col = QVBoxLayout()
        live_controls_col.setSpacing(3)
        live_toggles = QHBoxLayout()
        ft_lbl = _label("★ 多模态感知（麦克风声音 + 摄像头表情）")
        ft_lbl.setStyleSheet("font-weight: 700; color: #0f172a; font-size: 12px;")
        self.live_check = QCheckBox("麦克风声音")
        self.camera_check = QCheckBox("摄像头表情")
        live_toggles.addWidget(ft_lbl)
        live_toggles.addWidget(self.live_check)
        live_toggles.addWidget(self.camera_check)
        live_toggles.addStretch()
        self.live_result = _label("勾选即可启用摄像头表情识别与麦克风声音识别，实时驱动圆桌 AI 微反应", wrap=True)
        self.live_result.setStyleSheet("color: #0e7490; font-size: 11px; font-weight: 600;")
        live_controls_col.addLayout(live_toggles)
        live_controls_col.addWidget(self.live_result)
        live_row.addLayout(live_controls_col, 1)
        public_column.addWidget(live_card)

        self.status_label = _label("开局自动抽选主持人与 AI 玩家，并弹出身份牌；AI 发言采用音画严格同步。", wrap=True)
        self.status_label.setStyleSheet("color: #64748b; font-size: 12px;")
        public_column.addWidget(self.status_label)

        self.human_count.currentIndexChanged.connect(self._human_count_changed)

    def _emit_round_table(self, *, bubble_name: str = "", bubble_text: str = "", bubble_accent: str = ""):
        if not self.game or not self.cast:
            return
        self.round_table_updated.emit({
            "host": self.host_character,
            "cast": dict(self.cast),
            "seat_states": dict(self._seat_poses),
            "alive_seats": set(self.game.alive_seats),
            "speaking_seat": self._speaking_actor,
            "host_speaking": self._host_speaking,
            "bubble_name": bubble_name,
            "bubble_text": bubble_text,
            "bubble_accent": bubble_accent,
        })

    def _human_count_changed(self):
        if not self.game:
            count = self.human_count.currentData()
            self._preview_host, self._preview_cast = draw_host_and_cast(6 - count)
            self.host_character = self._preview_host
        self._refresh()

    def redraw_ai_roster(self):
        """Randomly draw 1 AI Host (non-playing) + N distinct AI players from the 9-AI clan."""
        count = self.human_count.currentData()
        self._preview_host, self._preview_cast = draw_host_and_cast(6 - count)
        names = "、".join(c.name for c in self._preview_cast)
        if self.game and self.game.phase != "ended":
            self.status_label.setText(
                f"已为下一局预抽主持人【{self._preview_host.name}】及玩家：{names}。点击「重新开局」生效。"
            )
        else:
            self.host_character = self._preview_host
            self._host_line = (
                f"★ 抽签完毕！本局由【{self.host_character.name}】担任主持人（不参战），"
                f"抽中 {names} 上桌，点击「开一局狼人杀」立即发身份牌！"
            )
            self.host_speech_label.setText(self._host_line)
            self.status_label.setText(f"已抽选主持人【{self.host_character.name}】与 {len(self._preview_cast)} 位 AI 玩家。")
        self._refresh()

    def _hide_private(self):
        self.private_seat = None
        self.speech_input.clear()
        self._refresh()

    def _toggle_private(self):
        if self.private_seat is not None:
            self._hide_private()
        else:
            self.private_seat = self.private_picker.currentData()
            self._refresh()
            if self.enable_popups and self.game and self.private_seat == self.game.current_actor:
                QTimer.singleShot(0, self._open_turn_action_dialog)

    def show_current_role_card(self):
        if not self.game or not self.enable_popups:
            return
        seat = self._private_seat() or self.private_picker.currentData() or min(self.game.human_seats)
        view = self.game.observe(seat)
        dlg = RoleCardDialog(
            seat,
            view["role"],
            host=self.host_character,
            wolf_teammates=view.get("wolf_teammates"),
            require_flip=len(self.game.human_seats) > 1,
            parent=self,
        )
        dlg.exec()
        self.private_seat = seat
        self._refresh()

    def character_for(self, seat):
        return self.cast.get(seat)

    def _audition_seat(self, seat: int):
        preview_map = dict(zip(range(self.human_count.currentData() + 1, 7), self._preview_cast))
        actor = self.character_for(seat) if self.game else preview_map.get(seat)
        if actor is not None:
            self.audition_requested.emit(actor.key)

    def update_camera_preview(self, pixmap: QPixmap):
        if pixmap is not None and not pixmap.isNull():
            self.cam_mini_preview.setPixmap(
                pixmap.scaled(
                    self.cam_mini_preview.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    def fast_reaction(self, result):
        cam_txt = f"表情:{result.camera_expression}" if getattr(result, "camera_expression", "") else ""
        mic_txt = f"声音:{result.mic_tone}" if getattr(result, "mic_tone", "") else ""
        sensor_tag = " · ".join(x for x in (cam_txt, mic_txt) if x)
        if result.index is None:
            self.live_result.setText(f"MindSpore / CUDA 感知中… {sensor_tag}".strip())
            self._live_pose = "idle"
            self._paint_cast()
            return
        intent_name = INTENTS[result.index]
        pose_name = STATES[result.state]
        conf = round(result.scores[result.index] * 100) if result.scores else 0
        extra = f" | {sensor_tag}" if sensor_tag else ""
        self.live_result.setText(f"{intent_name} ({conf}%) → {pose_name} · {result.ms:.2f} ms{extra}")
        self._latest_human_cue = f"{intent_name}·{result.camera_expression or pose_name}"
        self._live_pose = result.state
        if self.game and self.game.phase == "discussion":
            human_seat = self._private_seat()
            if human_seat and human_seat == self.game.current_actor:
                self.game.record_observable_cue(human_seat, intent_name, result.camera_expression or pose_name, conf / 100.0)
            for seat, actor in self.cast.items():
                if seat in self.game.alive_seats and seat != self._speaking_actor:
                    self._seat_poses[seat] = reaction_for_character(result.index, actor.key)
            self._pose_timer.start()
            self._emit_round_table()
        self._paint_cast()

    def clear_fast_reaction(self):
        self._live_pose = "idle"
        self._latest_human_cue = ""
        self.cam_mini_preview.setPixmap(QPixmap())
        self.cam_mini_preview.setText("摄像头\n待机")
        self.live_result.setText("勾选即可启用摄像头表情识别与麦克风声音识别，实时驱动圆桌 AI 微反应")
        self._paint_cast()

    def _trigger_peer_reactions(self, speaker_seat: int, text: str, emotion: str):
        if not self.game:
            return
        intent_idx = infer_intent_from_text(text, emotion)
        mentioned_seats = {int(m) for m in re.findall(r"([1-6])\s*号", text)}
        for seat, actor in self.cast.items():
            if seat == speaker_seat or seat not in self.game.alive_seats:
                continue
            targeted = seat in mentioned_seats or (actor.brand and actor.brand.lower() in text.lower())
            self._seat_poses[seat] = reaction_for_character(intent_idx, actor.key, is_targeted=targeted)
        self._seat_bubbles[speaker_seat] = text[:32] + ("…" if len(text) > 32 else "")
        self._pose_timer.start()

    def _clear_peer_poses(self):
        self._seat_poses.clear()
        self._seat_bubbles.clear()
        self._paint_cast()
        self._emit_round_table()

    def _paint_cast(self):
        game = self.game
        alive = set(game.alive_seats) if game else set()
        cast = self.cast if game else dict(zip(range(self.human_count.currentData() + 1, 7), self._preview_cast))
        for seat, picture in self.seat_pictures.items():
            mascot = cast.get(seat)
            if mascot:
                if game and seat not in alive:
                    state = "eliminated"
                elif self._speaking_actor == seat:
                    state = "speaking"
                else:
                    state = self._seat_poses.get(seat, self._live_pose)
                pixmap = self.sprites.scaled(state, mascot.key, 76, 76)
                if picture.pixmap().cacheKey() != pixmap.cacheKey():
                    picture.setPixmap(pixmap)
            else:
                picture.setPixmap(QPixmap())
                picture.setText("真人\n玩家")
                picture.setStyleSheet(
                    "background: #e0f2fe; color: #0369a1; font-weight: 700; border-radius: 12px; font-size: 13px;"
                )

    def _update_clan_pills(self):
        active_host = self.host_character if self.game else self._preview_host
        active_cast = self.cast if self.game else dict(zip(range(self.human_count.currentData() + 1, 7), self._preview_cast))
        key_to_seat = {actor.key: seat for seat, actor in active_cast.items()}
        for actor in CAST:
            pill = self._clan_pills[actor.key]
            seat = key_to_seat.get(actor.key)
            if actor.key == active_host.key:
                pill.setText(f"★ {actor.brand}·主持")
                pill.setStyleSheet(
                    "background: rgba(245, 158, 11, 0.20); color: #b45309; border: 1.5px solid #f59e0b;"
                    "border-radius: 9px; padding: 3px 8px; font-size: 11px; font-weight: 700;"
                )
            elif seat is not None:
                pill.setText(f"✓ {actor.brand}·{seat}号")
                pill.setStyleSheet(
                    f"background: {_rgba(actor.accent, 0.14)}; color: {actor.accent}; border: 1px solid {actor.accent};"
                    "border-radius: 9px; padding: 3px 8px; font-size: 11px; font-weight: 700;"
                )
            else:
                pill.setText(actor.brand or actor.name)
                pill.setStyleSheet(
                    "background: #f1f5f9; color: #94a3b8; border: 1px solid #e2e8f0;"
                    "border-radius: 9px; padding: 3px 8px; font-size: 11px;"
                )

    def _request_host_narration(
        self,
        event_kind: str,
        payload: dict,
        *,
        speak_aloud: bool = False,
        after_done=None,
    ):
        """Read rule-engine announcements without waiting for a cloud narrator."""
        if self._closed:
            return
        self._host_epoch += 1
        h_epoch = self._host_epoch
        game_ref = self.game
        host_char = self.host_character
        self._host_pending = True
        self._next_timer.stop()
        want_voice = speak_aloud and self.host_voice_check.isChecked()

        def work():
            text, source = generate_host_narration(event_kind, payload, host_character=host_char)
            audio_path = None
            if want_voice and hasattr(self.speaker, "prepare_speech"):
                audio_path = self.speaker.prepare_speech(text, character=host_char, tone="idle")
            return text, source, audio_path

        def publish(text):
            self._host_line = text
            self.host_speech_label.setText(text)
            if self.game is not None:
                self.game.add_host_note(text, event=f"host_{event_kind}")
                self._refresh_logs_only()
            if want_voice and getattr(self.speaker, "active", False):
                self._host_speaking = True
                self.host_avatar.setPixmap(self.sprites.scaled("speaking", host_char.key, 62, 62))
            self._emit_round_table(bubble_name=f"主持人 · {host_char.name}", bubble_text=text, bubble_accent="#f59e0b")

        def done(result):
            text, _source, audio_path = result
            if self._closed or h_epoch != self._host_epoch or game_ref is not self.game:
                return
            if want_voice and not self._input_paused and hasattr(self.speaker, "playback_started"):
                self._play_synced(audio_path, text, host_char, "idle", lambda: publish(text), after_done or (lambda: None))
            else:
                publish(text)
                self._host_completed(after_done)

        def fail(_err):
            if h_epoch == self._host_epoch:
                self._host_completed(after_done)

        if not want_voice or not getattr(self.settings, "voice_enabled", False):
            done(work())
            return

        job = Job(work)
        self._host_jobs[id(job)] = job
        job.signals.result.connect(done, Qt.ConnectionType.QueuedConnection)
        job.signals.error.connect(fail, Qt.ConnectionType.QueuedConnection)
        job.signals.finished.connect(
            lambda key=id(job): self._host_jobs.pop(key, None), Qt.ConnectionType.QueuedConnection
        )
        self._host_pool.start(job)

    def _play_synced(self, audio, text, actor, tone, publish, after_host=None):
        self.speaker.stop()
        self._voice_publish = publish
        self._host_after = after_host
        if not self.speaker.play_prepared(audio, text, character=actor, tone=tone):
            self._speaker_changed(False)

    def _publish_voice(self):
        publish, self._voice_publish = self._voice_publish, None
        if publish:
            publish()

    def _host_completed(self, callback=None):
        self._host_pending = False
        self._refresh()
        if callback:
            callback()
        self._schedule()

    def start_game(self):
        if self._closed:
            return
        self._retire_current()
        count = self.human_count.currentData()
        classic = bool(self.board_mode.currentData())
        host, drawn = self._preview_host, self._preview_cast
        if len(drawn) != 6 - count or self._last_lineup == (host, tuple(drawn)):
            host, drawn = draw_host_and_cast(6 - count)
            self._preview_host, self._preview_cast = host, drawn
        self._last_lineup = (host, tuple(drawn))
        self.host_character = host
        self.cast = dict(zip(range(count + 1, 7), drawn))
        self._seat_poses = {seat: "idle" for seat in range(1, 7)}
        self._seat_bubbles.clear()
        self._latest_human_cue = ""
        self._prompted_turn_key = None
        self._announced_turns.clear()
        self._last_seer_notice_count = {}
        names = {seat: f"{seat}号·{actor.name}" for seat, actor in self.cast.items()}
        for seat in range(1, count + 1):
            names[seat] = f"{seat}号·真人" if count > 1 else f"{seat}号·你"
        self.game = GameEngine(
            human_seats=range(1, count + 1),
            names=names,
            classic=classic,
            personality_cards={seat: actor.cards for seat, actor in self.cast.items()},
            random_order=True,
        )
        self.game.start()
        self.private_picker.blockSignals(True)
        self.private_picker.clear()
        for seat in sorted(self.game.human_seats):
            self.private_picker.addItem(f"{seat} 号真人", seat)
        self.private_picker.blockSignals(False)
        self.private_seat = 1 if count == 1 else None
        self.speech_input.clear()
        lineup_text = "2 狼人 / 1 预言家 / 1 女巫 / 2 平民" if classic else "1 狼人 / 1 预言家 / 4 平民"
        roster = build_roster_summary(self.cast)
        self._host_line = f"★ 本局由【{host.name}】主持！已抽选 {'、'.join(roster)} 上桌，正在发放身份牌…"
        self.host_speech_label.setText(self._host_line)
        self.status_label.setText("新局已开始！请先查看弹出的身份牌，然后听从主持人语音指引即可游玩。")
        self.state_changed.emit("thinking")
        self._refresh()
        # Activate Floating Multi-AI Round Table Desktop Pet!
        self.round_table_active.emit(True)
        self._emit_round_table(
            bubble_name=f"主持人 · {host.name}",
            bubble_text=f"欢迎来到月夜圆桌！我是本局主持人 {host.name}，请先查看你的身份牌~",
            bubble_accent="#f59e0b",
        )
        # Pop up illustrated Role Cards for every human player right after drawing!
        if self.enable_popups:
            for h_seat in sorted(self.game.human_seats):
                view = self.game.observe(h_seat)
                dlg = RoleCardDialog(
                    h_seat,
                    view["role"],
                    host=host,
                    wolf_teammates=view.get("wolf_teammates"),
                    require_flip=(count > 1),
                    parent=self,
                )
                dlg.exec()
        self._refresh()
        self._request_host_narration(
            "opening",
            {"ai_roster": roster, "lineup_text": lineup_text, "human_count": count},
            speak_aloud=True,
            after_done=lambda: self._request_host_narration(
                "night", {"day": self.game.day}, speak_aloud=True, after_done=self._check_human_turn_guidance
            ),
        )
        self._schedule(700)

    def stop_game(self):
        self._retire_current()
        self._host_epoch += 1
        self._host_speaking = False
        self.game = None
        self.private_seat = None
        self.cast.clear()
        self._seat_poses.clear()
        self._seat_bubbles.clear()
        self._prompted_turn_key = None
        self._host_line = "本局已结束，点击「重抽主持与 AI 阵容」或「开一局狼人杀」随时开始新对局！"
        self.host_speech_label.setText(self._host_line)
        self.status_label.setText("本局已停止，已切回单鲸鱼娘桌宠。")
        self.state_changed.emit("idle")
        self.round_table_active.emit(False)
        self._refresh()

    def set_input_paused(self, paused: bool, *, source="audio"):
        if paused:
            self._pause_reasons.add(source)
        else:
            self._pause_reasons.discard(source)
        paused = bool(self._pause_reasons)
        if self._closed or paused == self._input_paused:
            return
        self._input_paused = paused
        if paused:
            self._retire_current()
            self.status_label.setText("游戏行动已暂停，稍后可从当前回合继续。")
        else:
            self.status_label.setText("游戏可继续。")
        self._refresh()
        if not paused:
            self._check_human_turn_guidance()
            self._schedule()

    def connection_changed(self):
        self._retire_current()
        self._refresh()
        if self.game and self.game.phase != "ended":
            self.status_label.setText("连接设置已更新，当前未提交的 AI 回合将使用新设置重新生成。")
            self._schedule()

    def _retire_current(self):
        self._epoch += 1
        self._host_epoch += 1
        self._host_pending = False
        self._host_after = self._voice_publish = None
        self._busy = False
        self._awaiting_speech = False
        self._speaking_actor = None
        self._host_speaking = False
        self._next_timer.stop()
        self._speech_timer.stop()
        self._pose_timer.stop()
        self.speaker.stop()

    def submit_speech_text(self, text: str):
        seat = self._private_seat()
        if self.game and seat and self.game.phase != "ended" and self.game.observe(seat)["alive"]:
            self.speech_input.setPlainText(text)
            self.status_label.setText("麦克风语音已转为发言草稿；确认无误后点击「提交发言」即可！")

    def _private_seat(self):
        if self.game and not self.cast:
            return 1
        return self.private_seat

    def _check_seer_dawn_notice(self):
        """Show private Seer inspection result popup at Dawn so human player never misses it."""
        if not self.game or not self.enable_popups or self.game.phase != "discussion":
            return
        for h_seat in sorted(self.game.human_seats):
            view = self.game.observe(h_seat)
            insps = view.get("inspections") or []
            prev_n = self._last_seer_notice_count.get(h_seat, 0)
            if len(insps) > prev_n:
                self._last_seer_notice_count[h_seat] = len(insps)
                latest = insps[-1]
                camp = "【狼人】" if latest["is_wolf"] else "【好人】"
                QMessageBox.information(
                    self,
                    f"预言家私有查验结果 · {h_seat} 号",
                    f"第 {latest['night']} 夜你查验了 {self.game.names[latest['target']]}，\n"
                    f"查验结果：Ta 是 {camp}！（仅你自己可见）",
                )

    def _check_human_turn_guidance(self):
        """Act like a real Werewolf Host: call out the human's role/turn & pop up action UI."""
        if self._closed or self._input_paused or self._host_pending or not self.game or not self.cast:
            return
        game = self.game
        actor = game.current_actor
        if actor is None or not game.is_human(actor) or game.phase == "ended":
            return
        expected = game.expected_action(actor)
        turn_key = (game.day, game.phase, actor, expected)
        if self._prompted_turn_key == turn_key:
            return
        self._prompted_turn_key = turn_key

        self.private_seat = actor if len(game.human_seats) == 1 else None
        self._refresh()

        if expected in TARGET_ACTIONS:
            def prompt():
                if self.enable_popups:
                    QTimer.singleShot(0, lambda: self._open_turn_action_dialog(expected_turn=turn_key))

            if not self._announce_turn(game, actor, prompt):
                prompt()
        elif expected == "speak":
            self._request_host_narration(
                "turn_call",
                {"speaker_name": game.names[actor], "is_human": True},
                speak_aloud=True,
            )
            self.speech_input.setFocus()

    def _open_turn_action_dialog(self, *, expected_turn=None):
        if self._closed or self._input_paused or self._host_pending or not self.game or self._busy or self._action_dialog:
            return
        game = self.game
        actor = game.current_actor
        if actor is None or not game.is_human(actor):
            return
        expected = game.expected_action(actor)
        if expected not in TARGET_ACTIONS:
            return
        if expected_turn is not None and expected_turn != (game.day, game.phase, actor, expected):
            return
        if len(game.human_seats) > 1 and self.private_seat != actor:
            self._action_dialog = QMessageBox(self)
            self._action_dialog.setWindowTitle("交接设备")
            self._action_dialog.setText("请将设备交给主持人刚点到的玩家，再打开私有行动。")
            self._action_dialog.setStandardButtons(QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
            accepted = self._action_dialog.exec() == QMessageBox.StandardButton.Ok
            self._action_dialog = None
            if not accepted or self.game is not game or game.current_actor != actor:
                return
        view = game.observe(actor)
        extra = ""
        if expected == "heal":
            victim = view.get("attack_victim")
            extra = f"今晚 {game.names[victim]} 被狼人袭击！你还有唯一一瓶解药。"
        elif expected == "attack" and view.get("wolf_proposals"):
            props = "、".join(f"{s}号提议刀{t}号" for s, t in view["wolf_proposals"].items())
            extra = f"你的狼队友提议：{props}"
        elif expected == "vote" and game.phase == "revote":
            extra = "本轮为平票加赛重投，仅能在平票候选人中选择！"
        dlg = TurnActionDialog(
            expected,
            actor,
            view["role"],
            view["legal_targets"],
            game.names,
            self.cast,
            self.sprites,
            host=self.host_character,
            extra_info=extra,
            parent=self,
        )
        self._action_dialog = dlg
        accepted = dlg.exec() == TurnActionDialog.DialogCode.Accepted
        self._action_dialog = None
        if accepted and self.game is game and game.current_actor == actor and not self._input_paused:
            self.private_seat = actor
            previous_phase = game.phase
            try:
                game.submit(actor, {"action": expected, "target": dlg.selected_target, "say": "", "emotion": "idle"})
            except ValueError as exc:
                self.status_label.setText(str(exc))
                return
            self.status_label.setText("你的选择已提交，等待主持人继续推进…")
            if len(game.human_seats) > 1:
                self.private_seat = None
            if self.cast:
                self._on_phase_transition(previous_phase)
            self._refresh()
            self._check_seer_dawn_notice()
            self._check_human_turn_guidance()
            self._schedule()

    def _refresh_logs_only(self):
        if not self.game:
            return
        self.log.setPlainText("\n".join(entry["text"] for entry in self.game.public_log))
        bar = self.log.verticalScrollBar()
        bar.setValue(bar.maximum())
        self._refresh_isolation_view()

    def _refresh_isolation_view(self):
        if not self.game:
            self.isolation_view.setPlainText(
                "■ AI 记忆隔离机制：\n"
                "• 公共黑板：仅包含阶段公告、抽签发言序、白天公开发言、实时神态线索与投票结果。\n"
                "• 私有记忆库：每名 AI 仅读取自己的真实身份、私有夜间信息及自己的内心笔记，绝不互通。\n"
                "• 终局自动解密全部身份与内心独白，供复盘验证！"
            )
            return
        summary = self.game.isolation_summary(include_secrets=True)
        lines = [
            f"◆ 公共黑板条目：{summary['public_entries']} 条  |  ★ 实时表情/语调线索：{summary['observable_cues']} 条",
            "■ 记忆状态：" + ("终局已解密 · 可核验各 AI 私有视野" if summary["secrets_revealed"] else "对局进行中 · 私有身份与内心笔记严格隔离"),
            "─" * 44,
        ]
        for s in summary["seats"]:
            kind = "真人" if s["is_human"] else "AI"
            status = "存活" if s["alive"] else "已出局"
            if summary["secrets_revealed"]:
                role_txt = s.get("role_name", "?")
                lines.append(f"• {s['name']}（{kind} · {role_txt} · {status}）")
                for note in s.get("private_notes", []):
                    lines.append(f"    [第{note['day']}天私有笔记] {note['note']}")
                for insp in s.get("inspections", []):
                    res = "狼人" if insp["is_wolf"] else "好人"
                    lines.append(f"    [第{insp['night']}夜私有查验] {insp['target']}号 → {res}")
            else:
                lines.append(f"• {s['name']}（{kind} · {status}）")
        self.isolation_view.setPlainText("\n".join(lines))

    def _refresh_order_ribbon(self):
        game = self.game
        if not game:
            self.order_ribbon.setText("★ 发言顺序：开局天亮后由本局主持人随机抽签并语音点名")
            return
        order = game.speaking_order
        if not order:
            if game.phase == "night":
                self.order_ribbon.setText(f"第 {game.day} 夜保密行动中，请听主持人唤醒各职业")
            elif game.phase == "ended":
                self.order_ribbon.setText("本局已结束 · 切换至「■ 记忆隔离透视」可查看全体身份与内心独白")
            else:
                self.order_ribbon.setText("正在结算本轮投票")
            return
        spoken = set(game.spoken_today)
        parts = []
        for s in order:
            actor = self.cast.get(s)
            short = actor.brand if actor else ("你" if len(game.human_seats) == 1 else "真人")
            if game.phase == "discussion" and game.current_actor == s:
                parts.append(f"【● {s}号{short}】")
            elif s in spoken:
                parts.append(f"✓{s}号{short}")
            else:
                parts.append(f"{s}号{short}")
        self.order_ribbon.setText("★ 主持抽签发言序：" + " → ".join(parts))

    def _refresh(self):
        is_demo = bool(getattr(self.settings, "is_demo", True))
        self.mode_label.setText(
            "本地演示策略（无 API）" if is_demo else f"DeepSeek API · {self.settings.model} · 音画同步"
        )
        host = self.host_character if self.game else self._preview_host
        self.host_name_label.setText(f"★ 本局抽签主持人（不参战）：{host.name} · {host.voice_style}")
        self.host_avatar.setPixmap(self.sprites.scaled("speaking" if self._host_speaking else "idle", host.key, 62, 62))
        self._update_clan_pills()
        self._refresh_order_ribbon()

        game = self.game
        active = bool(game and game.phase != "ended")
        self.start_button.setText("● 重新开局" if game else "● 开一局狼人杀")
        self.stop_button.setEnabled(bool(game))
        seat = self._private_seat()
        self.reveal_button.setEnabled(bool(game))
        self.role_card_button.setEnabled(bool(game))
        self.reveal_button.setText("收起并交接" if seat is not None else "◎ 查看所选席位")
        human_turn = bool(active and seat is not None and seat == game.current_actor)
        ai_turn = bool(active and game.current_actor is not None and not game.is_human(game.current_actor))
        self.next_button.setEnabled(ai_turn and not self._busy and not self._awaiting_speech and not self._input_paused and not self._host_pending)
        self.input_box.setEnabled(human_turn and not self._busy and not self._input_paused and not self._host_pending)
        self.target_combo.clear()

        if not game:
            self.phase_label.setText("尚未开局")
            self.private_label.setText("开局后自动弹出身份牌，也可随时点击「弹出身份牌」查看。")
            self.turn_label.setText("点击「开一局狼人杀」开始，听从主持人语音指示即可游玩！")
            self.log.clear()
        else:
            public = game.state
            view = game.observe(seat) if seat is not None else None
            self.phase_label.setText(f"第 {game.day} 轮 · {public['phase_name']}")
            private = "请由所选席位的真人玩家点击「查看所选席位」或「弹出身份牌」。"
            if view:
                private = f"{seat} 号身份：【{view['role_name']}】 · {'存活' if view['alive'] else '已出局'}"
                if view.get("wolf_teammates"):
                    private += "\n狼队友：" + "、".join(f"{t}号" for t in view["wolf_teammates"])
                if view.get("wolf_proposals"):
                    private += "\n队友提议：" + "、".join(f"{s}号→{t}号" for s, t in view["wolf_proposals"].items())
                if "witch_stock" in view:
                    stock = {"heal": "解药", "poison": "毒药"}
                    private += "\n存药：" + ("、".join(stock[item] for item in view["witch_stock"]) or "已用完")
            if view and view["inspections"]:
                private += "\n私有查验：" + "；".join(
                    f"第{item['night']}夜 {item['target']}号={'狼人' if item['is_wolf'] else '好人'}"
                    for item in view["inspections"]
                )
            self.private_label.setText(private)
            self.log.setPlainText("\n".join(entry["text"] for entry in game.public_log))
            bar = self.log.verticalScrollBar()
            bar.setValue(bar.maximum())
            if game.phase == "ended":
                winner = "好人阵营" if game.winner == "villagers" else "狼人阵营"
                self.phase_label.setText(f"本局结束 · {winner}获胜")
                self.turn_label.setText("全体身份与 AI 私有记忆已在终局解密，可查看「记忆隔离透视」复盘！")
                self.status_label.setText("本局结束。再次开局将重新抽选主持人、AI 玩家与身份牌。")
            elif human_turn:
                required = view["expected_action"]
                prompts = {
                    "attack": "狼人请睁眼：请在弹出窗口或下方选择今晚要袭击的目标。",
                    "inspect": "预言家请睁眼：请在弹出窗口或下方选择要查验的玩家。",
                    "heal": f"女巫请睁眼：今晚 {view.get('attack_victim')} 号被袭击，请选择是否使用解药。",
                    "poison": "女巫请决定：是否使用毒药淘汰一名存活玩家？",
                    "speak": "轮到你发言！直接点「麦克风语音发言」或输入文字后提交。",
                    "vote": "轮到你投票！请在弹出窗口或下方选择放逐目标（不可投自己）。",
                }
                self.turn_label.setText(prompts.get(required, "请提交你的行动。"))
                if required in {"heal", "poison"}:
                    self.target_combo.addItem("跳过用药", None)
                for target in view["legal_targets"]:
                    self.target_combo.addItem(game.names[target], target)
            elif game.phase == "night":
                self.turn_label.setText(
                    "夜晚行动：请轮到的真人玩家在弹窗或私有区提交行动。" if not ai_turn
                    else "天黑请闭眼，主持人正在依次唤醒夜间角色…"
                )
            elif view and not view["alive"]:
                self.turn_label.setText("你已出局，正在观战；可继续观看 AI 圆桌飙戏与复盘。")
            else:
                cur_name = game.names.get(game.current_actor, f"{game.current_actor}号")
                self.turn_label.setText(f"等待 {cur_name} 整理发言与语音…")

        self._refresh_isolation_view()

        required = game.expected_action(seat) if human_turn else None
        self.speech_input.setVisible(human_turn and required == "speak")
        self.speech_input.setEnabled(human_turn and required == "speak" and not self._input_paused)
        self.mic_speech_button.setVisible(human_turn and required == "speak")
        self.mic_speech_button.setEnabled(human_turn and required == "speak" and not self._input_paused)
        show_target = human_turn and required in TARGET_ACTIONS
        self.target_label.setVisible(show_target)
        self.target_combo.setVisible(show_target)
        self.popup_action_button.setVisible(show_target)
        self.popup_action_button.setEnabled(show_target and not self._busy and not self._input_paused)
        self.submit_button.setText("提交发言 ↗" if required == "speak" else "确认提交 ✓")
        self.submit_button.setEnabled(human_turn and not self._busy and not self._input_paused)

        public = game.state if game else None
        preview_map = dict(zip(range(self.human_count.currentData() + 1, 7), self._preview_cast))
        for seat_id, card in self.seat_frames.items():
            living = not game or seat_id in game.alive_seats
            selected = bool(game and game.phase != "night" and game.current_actor == seat_id)
            speaking_now = self._speaking_actor == seat_id
            role = ""
            if game and game.phase == "ended":
                role = " · 【" + ROLE_NAMES[public["revealed_roles"][seat_id]] + "】"
            character = self.character_for(seat_id) if game else preview_map.get(seat_id)
            if game:
                name = character.name if character else ("你（真人）" if len(game.human_seats) == 1 else "真人玩家") if game.is_human(seat_id) else "AI"
            else:
                name = character.name if character else "真人席位"
            status_word = "存活" if living else "已出局"
            self.seat_labels[seat_id].setText(
                f"{seat_id}号 · {name}\n{status_word}{role}" if game else f"{seat_id}号 · {name}"
            )
            if game and not living:
                badge_text = "× 出局石化"
            elif speaking_now:
                snip = self._seat_bubbles.get(seat_id, "")
                badge_text = f"• 发言中：{snip}" if snip else "• 激情发言中…"
            elif selected and self._busy:
                badge_text = "◎ 正在组织台词与配音…"
            elif character:
                pose = self._seat_poses.get(seat_id, self._live_pose)
                badge_text = f"◎ {character.voice_style} · {STATES.get(pose, pose)}"
            else:
                badge_text = f"★ 实时线索：{self._latest_human_cue}" if self._latest_human_cue else "● 人类玩家（麦克风+摄像头）"
            self.seat_badges[seat_id].setText(badge_text)
            self.seat_audition_buttons[seat_id].setVisible(character is not None)

            accent = character.accent if character else "#0284c7"
            if speaking_now or selected:
                bg = "#eff6ff"
                border = f"2px solid {accent}"
            elif living:
                bg = "#ffffff"
                border = f"1px solid {_rgba(accent, 0.45)}"
            else:
                bg = "#f1f5f9"
                border = "1px solid #cbd5e1"
            card.setStyleSheet(f"QFrame#seatCard {{ background: {bg}; border: {border}; border-radius: 12px; }}")
        self._paint_cast()

    def _on_phase_transition(self, previous_phase: str):
        if not self.game or self.game.phase == previous_phase:
            return
        game = self.game
        speak = self.host_voice_check.isChecked()
        if game.phase == "discussion":
            last_day = next((e for e in reversed(game.public_log) if e.get("event") == "day_started"), {})
            death_seats = last_day.get("eliminated_seats") or []
            deaths = [game.names[s] for s in death_seats]
            order_text = " → ".join(f"{s}号" for s in game.speaking_order)
            first_speaker = game.names[game.speaking_order[0]] if game.speaking_order else ""
            self._request_host_narration(
                "dawn",
                {"day": game.day, "deaths": deaths, "speaking_order_text": order_text, "first_speaker": first_speaker},
                speak_aloud=speak,
                after_done=self._after_dawn_host,
            )
        elif game.phase == "vote":
            self._request_host_narration("vote", {"day": game.day}, speak_aloud=speak, after_done=self._check_human_turn_guidance)
        elif game.phase == "revote":
            cands = [game.names[s] for s in game.state.get("revote_candidates", [])]
            self._request_host_narration("revote", {"day": game.day, "candidates": cands}, speak_aloud=speak, after_done=self._check_human_turn_guidance)
        elif game.phase == "night":
            self._request_host_narration("night", {"day": game.day}, speak_aloud=speak, after_done=self._check_human_turn_guidance)
        elif game.phase == "ended":
            self._request_host_narration("ended", {"winner": game.winner}, speak_aloud=speak)

    def _after_dawn_host(self):
        self._check_seer_dawn_notice()
        self._check_human_turn_guidance()

    def _submit_human(self):
        seat = self._private_seat()
        if not self.game or seat is None or self.game.current_actor != seat or self._busy or self._input_paused or self._host_pending:
            return
        previous_phase = self.game.phase
        action = self.game.expected_action(seat)
        say = self.speech_input.toPlainText().strip() if action == "speak" else ""
        target = self.target_combo.currentData() if action != "speak" else None
        payload = {"action": action, "target": target, "say": say, "emotion": "speaking"}
        if action == "speak" and self._latest_human_cue:
            payload["cue"] = f"神情/语气:{self._latest_human_cue}"
        try:
            self.game.submit(seat, payload)
        except ValueError as exc:
            self.status_label.setText(str(exc))
            return
        if action == "speak":
            self.speech_input.clear()
            self._trigger_peer_reactions(seat, say, "speaking")
            self._emit_round_table(bubble_name=self.game.names[seat], bubble_text=say, bubble_accent="#0284c7")
        if len(self.game.human_seats) > 1:
            self.private_seat = None
            self.speech_input.clear()
        self.status_label.setText("你的行动已提交。")
        if self.cast:
            self._on_phase_transition(previous_phase)
        self._refresh()
        self._check_human_turn_guidance()
        self._schedule()

    def _auto_changed(self, enabled: bool):
        if enabled:
            self._schedule()
        else:
            self._next_timer.stop()

    def _schedule(self, delay: int = 380):
        if not self._closed and not self._input_paused and not self._host_pending and self.auto_check.isChecked() and not self._busy and not self._awaiting_speech:
            game = self.game
            if game and game.current_actor is not None and not game.is_human(game.current_actor):
                self._next_timer.start(delay)

    def _announce_turn(self, game, actor, callback):
        expected = game.expected_action(actor)
        if game.phase == "night":
            event = {"attack": "wolf_wake", "inspect": "seer_wake",
                     "heal": "witch_heal", "poison": "witch_poison"}.get(expected)
            key = (game.day, "night", event)
            payload = {}
        elif expected == "speak":
            event = "turn_call"
            key = (game.day, "discussion", actor)
            payload = {"speaker_name": game.names[actor], "is_human": game.is_human(actor)}
        else:
            return False
        if not event or key in self._announced_turns:
            return False
        self._announced_turns.add(key)
        self._request_host_narration(event, payload, speak_aloud=True, after_done=callback)
        return True

    def _advance(self, manual: bool = False):
        if self._closed or self._input_paused or self._host_pending or self._busy or self._awaiting_speech:
            return
        if not manual and not self.auto_check.isChecked():
            return
        game = self.game
        if not game or game.phase == "ended" or game.current_actor is None or game.is_human(game.current_actor):
            return
        if getattr(self.speaker, "active", False):
            self.status_label.setText("等待当前语音播放完毕…")
            if manual:
                return
            self._schedule(260)
            return
        if self.cast and self._announce_turn(game, game.current_actor, lambda: self._advance(manual=manual)):
            return
        self._busy = True
        epoch, actor = self._epoch, game.current_actor
        actor_char = self.cast.get(actor)
        is_discussion = game.phase == "discussion"
        game_settings = deepcopy(self.settings)
        game_settings.timeout = min(game_settings.timeout, 12.0)
        client = LLMClient(game_settings)
        self.status_label.setText(
            "正在秘密处理夜间行动…" if game.phase == "night"
            else f"{game.names.get(actor, f'{actor}号')} 正在组织发言与配音（音画同步）…"
        )
        self.state_changed.emit("thinking")
        self._refresh()

        def worker_fn():
            action = (
                get_next_ai_action(game, client, character=actor_char)
                if actor_char is not None else get_next_ai_action(game, client)
            )
            # Pre-synthesize MP3 BEFORE returning so voice & text appear at the EXACT same instant!
            if is_discussion and action.get("say") and hasattr(self.speaker, "prepare_speech"):
                mp3_path = self.speaker.prepare_speech(
                    action["say"], character=actor_char, tone=action.get("emotion", "idle")
                )
                if mp3_path is not None:
                    action = dict(action)
                    action["_prepared_audio"] = str(mp3_path)
            return action

        job = Job(worker_fn)
        self._jobs[id(job)] = job
        job.signals.result.connect(
            lambda result, e=epoch, g=game, s=actor: self._ai_ready(e, g, s, result),
            Qt.ConnectionType.QueuedConnection,
        )
        job.signals.error.connect(
            lambda error, e=epoch, g=game: self._ai_failed(e, g, error),
            Qt.ConnectionType.QueuedConnection,
        )
        job.signals.finished.connect(
            lambda key=id(job): self._jobs.pop(key, None), Qt.ConnectionType.QueuedConnection,
        )
        self._pool.start(job)

    def _ai_ready(self, epoch: int, game: GameEngine, actor: int, action: dict):
        if self._closed or self._input_paused or epoch != self._epoch or game is not self.game or actor != game.current_actor:
            return
        if self.cast and game.phase == "discussion" and action.get("say") and hasattr(self.speaker, "playback_started"):
            audio_path = action.get("_prepared_audio")
            self._play_synced(
                Path(audio_path) if audio_path else None, action["say"], self.cast.get(actor),
                action.get("emotion", "idle"), lambda: self._publish_ai(epoch, game, actor, action, synced=True),
            )
        else:
            self._publish_ai(epoch, game, actor, action)

    def _publish_ai(self, epoch, game, actor, action, *, synced=False):
        if self._closed or self._input_paused or epoch != self._epoch or game is not self.game or actor != game.current_actor:
            return
        self._busy = False
        previous_phase = game.phase
        action_copy = dict(action)
        prepared_audio = action_copy.pop("_prepared_audio", None)
        if previous_phase == "discussion" and action_copy.get("emotion"):
            pose_cn = STATES.get(action_copy["emotion"], "")
            if pose_cn and not action_copy.get("cue"):
                action_copy["cue"] = f"神态:{pose_cn}"
        try:
            game.submit(actor, action_copy)
        except ValueError:
            self.status_label.setText("AI 动作未通过规则校验，请点击「继续 AI 回合」重试。")
            self._refresh()
            return

        local = action.get("source") != "model"
        mode = "本地演示策略" if local else "DeepSeek API 扮演"
        self.status_label.setText(
            f"本回合来源：{mode}。" + (action.get("reason", "") if local else "音画同步演出中。")
        )
        self.state_changed.emit("idle" if previous_phase == "night" else action.get("emotion", "idle"))
        if previous_phase == "discussion" and action.get("say"):
            self._speaking_actor = actor
            self.speech_emotion = action.get("emotion", "idle")
            self._awaiting_speech = True
            self._speech_started = time.monotonic()
            self._trigger_peer_reactions(actor, action["say"], action.get("emotion", "speaking"))
            actor_char = self.cast.get(actor)
            self._emit_round_table(
                bubble_name=game.names.get(actor, f"{actor}号"),
                bubble_text=action["say"],
                bubble_accent=actor_char.accent if actor_char else "#38bdf8",
            )
            self._refresh()
            # Start pre-cached MP3 IMMEDIATELY at the exact same moment text appears!
            if not synced:
                if prepared_audio:
                    self.speech_prepared.emit(action["say"], actor, Path(prepared_audio))
                else:
                    self.speech.emit(action["say"], actor)
            self._speech_timer.start()
        else:
            if self.cast:
                self._on_phase_transition(previous_phase)
            self._refresh()
            self._check_seer_dawn_notice()
            self._check_human_turn_guidance()
            self._schedule()

    def _ai_failed(self, epoch: int, game: GameEngine, error: str):
        if self._closed or self._input_paused or epoch != self._epoch or game is not self.game:
            return
        self._busy = False
        self.status_label.setText("AI 回合暂未完成，请点击「继续 AI 回合」重试。")
        self.state_changed.emit("idle")
        self._refresh()

    def _speaker_changed(self, speaking: bool):
        if not speaking:
            self._publish_voice()
            if self._host_speaking:
                self._host_speaking = False
                self.host_avatar.setPixmap(self.sprites.scaled("idle", self.host_character.key, 62, 62))
                self._emit_round_table()
            if self._host_pending and self._host_after:
                callback, self._host_after = self._host_after, None
                self._host_completed(callback)
            if self._awaiting_speech:
                self._check_speech()

    def _check_speech(self):
        if self._input_paused:
            self._awaiting_speech = False
            self._speech_timer.stop()
            return
        if not self._awaiting_speech:
            self._speech_timer.stop()
            return
        if time.monotonic() - self._speech_started < 0.4 or getattr(self.speaker, "active", False):
            return
        self._awaiting_speech = False
        self._speaking_actor = None
        self._speech_timer.stop()
        self.state_changed.emit("idle")
        # If discussion just transitioned to vote/ended while speaking finished, trigger Host!
        if self.game and self.game.phase in {"vote", "revote", "ended"} and self.cast:
            self._on_phase_transition("discussion")
        self._refresh()
        self._emit_round_table()
        self._check_human_turn_guidance()
        self._schedule()

    def cleanup(self):
        if self._closed:
            return
        self._closed = True
        self._host_epoch += 1
        self._retire_current()
        if hasattr(self.speaker, "speaking"):
            try:
                self.speaker.speaking.disconnect(self._speaker_changed)
            except (RuntimeError, TypeError):
                pass

    def closeEvent(self, event):
        self.cleanup()
        super().closeEvent(event)
