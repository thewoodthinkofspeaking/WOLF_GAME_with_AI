"""Interactive Werewolf Gameplay Rule Guide with Live Animated Mini-Table Theater."""
from __future__ import annotations

import copy
import math
from PySide6.QtCore import Qt, QPointF, QRectF, QThreadPool, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

from whale_pet.game.cast import CAST, get_character
from whale_pet.game.rule_guide import QUICK_RULE_QUESTIONS, RULE_SLIDES, ask_pet_rule_question
from whale_pet.workers import Job


def _rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r}, {g}, {b}, {alpha:.2f})"


class RuleAnimationStage(QWidget):
    """Animated 6-seat Werewolf mini-table theater visualizing each gameplay rule."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.scene = "camps"
        self.t = 0.0
        self.playing = True
        self.setMinimumHeight(182)
        self.setMaximumHeight(196)
        self._timer = QTimer(self, interval=40)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def set_scene(self, scene: str):
        self.scene = scene
        self.t = 0.0
        self.update()

    def set_playing(self, playing: bool):
        self.playing = playing
        if playing and not self._timer.isActive():
            self._timer.start()
        elif not playing:
            self._timer.stop()

    def replay(self):
        self.t = 0.0
        self.set_playing(True)
        self.update()

    def _tick(self):
        if self.playing and self.isVisible():
            self.t = (self.t + 0.04) % 10.0
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()

        # Scene sky gradient (night dark indigo vs day luminous twilight)
        is_night = self.scene in {"night", "camps", "roles"}
        grad = QLinearGradient(0, 0, w, h)
        if is_night:
            grad.setColorAt(0.0, QColor("#0f172a"))
            grad.setColorAt(1.0, QColor("#1e293b"))
        else:
            grad.setColorAt(0.0, QColor("#1e3a5f"))
            grad.setColorAt(1.0, QColor("#0369a1"))
        p.setBrush(grad)
        p.setPen(QPen(QColor("#334155"), 1.5))
        p.drawRoundedRect(2, 2, w - 4, h - 4, 14, 14)

        # Center round table ellipse
        cx, cy = w * 0.5, h * 0.48
        rx, ry = min(w * 0.28, 165), min(h * 0.22, 38)
        p.setBrush(QColor(30, 58, 95, 165))
        p.setPen(QPen(QColor("#38bdf8"), 1.5))
        p.drawEllipse(QPointF(cx, cy), rx, ry)

        # Host node at top center
        host_pulse = 1.0 + 0.08 * math.sin(self.t * 4.0)
        p.setBrush(QColor("#f59e0b"))
        p.setPen(QPen(QColor("#fef3c7"), 2.0))
        p.drawEllipse(QPointF(cx, 24), 13 * host_pulse, 13 * host_pulse)
        p.setPen(QColor("#0f172a"))
        p.setFont(QFont("Microsoft YaHei", 8, QFont.Weight.Bold))
        p.drawText(QRectF(cx - 18, 12, 36, 24), Qt.AlignmentFlag.AlignCenter, "主持")

        # 6 seat coordinates cleanly spaced left/right & upper/lower arcs (zero overlap with Host or caption)
        seat_angles = (-158, -122, -58, -22, 24, 156)
        seats: list[tuple[int, float, float]] = []
        for idx, deg in enumerate(seat_angles, 1):
            rad = math.radians(deg)
            sx = cx + math.cos(rad) * (rx + 46)
            sy = cy + math.sin(rad) * (ry + 24)
            seats.append((idx, sx, sy))

        # Scene-specific choreography
        caption = ""
        if self.scene == "camps":
            caption = "动画演示：2 名红框狼人潜伏 vs 4 名蓝框好人（预言家/女巫/平民），主持人中立控场"
            for sid, sx, sy in seats:
                is_wolf = sid in (2, 5)
                col = QColor("#ef4444") if is_wolf else QColor("#38bdf8")
                r = 16 + (2.5 * math.sin(self.t * 3.5 + sid) if is_wolf else 0)
                self._draw_seat(p, sx, sy, r, col, f"{sid}号", "狼人" if is_wolf else "好人")
        elif self.scene == "roles":
            phase = int(self.t / 2.5) % 4
            role_labels = [
                ("狼人技能：暗夜商议袭击目标", 2, "#ef4444", "狼"),
                ("预言家技能：每晚查验一人真实阵营", 3, "#3b82f6", "预"),
                ("女巫技能：1 瓶解药救人 + 1 瓶毒药淘汰", 4, "#a855f7", "巫"),
                ("平民职责：白天听发言、识破谎言、投票放逐", 1, "#f59e0b", "民"),
            ]
            caption, active_seat, col_hex, badge = role_labels[phase]
            for sid, sx, sy in seats:
                active = sid == active_seat
                col = QColor(col_hex) if active else QColor("#475569")
                r = 19 if active else 14
                lbl = badge if active else f"{sid}号"
                self._draw_seat(p, sx, sy, r, col, lbl, "技能发动!" if active else "")
                if active:
                    # Pulsing wave ring
                    ring_r = 22 + ((self.t * 28) % 24)
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.setPen(QPen(QColor(col.red(), col.green(), col.blue(), 150), 2.0))
                    p.drawEllipse(QPointF(sx, sy), ring_r, ring_r)
        elif self.scene == "night":
            step = int(self.t / 3.3) % 3
            if step == 0:
                caption = "夜晚 ①：狼人睁眼 → 2号与5号暗中锁定袭击 6号！"
                self._draw_beam(p, seats[1][1:], seats[5][1:], QColor("#ef4444"), self.t)
                self._draw_beam(p, seats[4][1:], seats[5][1:], QColor("#ef4444"), self.t)
            elif step == 1:
                caption = "夜晚 ②：预言家睁眼 → 3号查验 2号 → 得知【狼人】！"
                self._draw_beam(p, seats[2][1:], seats[1][1:], QColor("#38bdf8"), self.t)
            else:
                caption = "夜晚 ③：女巫睁眼 → 4号使用解药成功救活 6号（平安夜）！"
                self._draw_beam(p, seats[3][1:], seats[5][1:], QColor("#10b981"), self.t)
            for sid, sx, sy in seats:
                col = QColor("#ef4444") if (step == 0 and sid in (2, 5)) else QColor("#38bdf8") if (step == 1 and sid == 3) else QColor("#10b981") if (step == 2 and sid in (4, 6)) else QColor("#334155")
                self._draw_seat(p, sx, sy, 15, col, f"{sid}号", "")
        elif self.scene == "day":
            order = [4, 2, 6, 1, 5, 3]
            idx = int(self.t / 1.6) % len(order)
            speaker = order[idx]
            caption = f"天亮抽序发言：4→2→6→1→5→3，当前轮到【{speaker}号】发言，其余玩家即时微反应！"
            for i in range(idx):
                s_from = seats[order[i] - 1][1:]
                s_to = seats[order[i + 1] - 1][1:]
                p.setPen(QPen(QColor(125, 211, 252, 130), 2.0, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(*s_from), QPointF(*s_to))
            for sid, sx, sy in seats:
                is_sp = sid == speaker
                col = QColor("#f59e0b") if is_sp else QColor("#38bdf8")
                self._draw_seat(p, sx, sy, 19 if is_sp else 14, col, f"{sid}号", "发言中!" if is_sp else "倾听")
        else:  # vote
            step = int(self.t / 3.3) % 3
            if step == 0:
                caption = "投票 ①：所有存活玩家秘密投票，多数票指向嫌疑最大的 2号！"
                for sid in (1, 3, 4, 6):
                    self._draw_beam(p, seats[sid - 1][1:], seats[1][1:], QColor("#fbbf24"), self.t)
            elif step == 1:
                caption = "投票 ②：2号获得最高票，被放逐出局（变灰石化）！"
            else:
                caption = "胜负判定：若狼人全灭 → 好人胜！若存活狼人数 ≥ 好人数 → 狼人胜！"
            for sid, sx, sy in seats:
                elim = sid == 2 and step >= 1
                col = QColor("#64748b") if elim else (QColor("#ef4444") if sid == 2 else QColor("#22c55e" if step == 2 else "#38bdf8"))
                self._draw_seat(p, sx, sy, 15, col, f"{sid}号", "出局" if elim else ("好人胜!" if step == 2 and sid != 2 else ""))

        # Caption banner inside theater bottom
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(15, 23, 42, 195))
        p.drawRoundedRect(10, h - 28, w - 20, 22, 7, 7)
        p.setPen(QColor("#e0f2fe"))
        p.setFont(QFont("Microsoft YaHei", 9, QFont.Weight.Bold))
        p.drawText(QRectF(14, h - 28, w - 28, 22), Qt.AlignmentFlag.AlignCenter, caption)

    @staticmethod
    def _draw_seat(p: QPainter, x: float, y: float, r: float, color: QColor, title: str, tag: str):
        p.setBrush(color)
        p.setPen(QPen(QColor("#f8fafc"), 1.8))
        p.drawEllipse(QPointF(x, y), r, r)
        p.setPen(QColor("#ffffff"))
        p.setFont(QFont("Microsoft YaHei", 8, QFont.Weight.Bold))
        p.drawText(QRectF(x - r, y - r, r * 2, r * 2), Qt.AlignmentFlag.AlignCenter, title)
        if tag:
            p.setPen(QColor("#fde68a"))
            p.setFont(QFont("Microsoft YaHei", 8, QFont.Weight.Bold))
            p.drawText(QRectF(x - 36, y + r + 1, 72, 15), Qt.AlignmentFlag.AlignCenter, tag)

    @staticmethod
    def _draw_beam(p: QPainter, start: tuple[float, float], end: tuple[float, float], color: QColor, t: float):
        p.setPen(QPen(color, 2.4))
        p.drawLine(QPointF(*start), QPointF(*end))
        frac = (t * 0.9) % 1.0
        px = start[0] + (end[0] - start[0]) * frac
        py = start[1] + (end[1] - start[1]) * frac
        p.setBrush(QColor("#ffffff"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(px, py), 4.0, 4.0)


class RuleGuidePanel(QWidget):
    """Pure Werewolf gameplay tutorial with animated theater, voice narration & Q&A."""

    start_game_requested = Signal()
    pet_react = Signal(str, str)

    def __init__(self, settings, speaker, sprites, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.speaker = speaker
        self.sprites = sprites
        self.current_index = 0
        self._busy = False
        self._jobs: set[Job] = set()
        self._pool = QThreadPool.globalInstance()
        self._make_ui()
        self._render_slide(speak=False)

    def _make_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 10)
        root.setSpacing(16)

        # Left column: Whale-Girl narrator card
        tutor_card = QFrame()
        tutor_card.setObjectName("glassCard")
        tutor_card.setFixedWidth(290)
        tutor_layout = QVBoxLayout(tutor_card)
        tutor_layout.setContentsMargins(16, 16, 16, 16)
        tutor_layout.setSpacing(10)

        badge = QLabel("★ 狼人杀玩法小导师 · DeepSeek 鲸鱼娘")
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setStyleSheet(
            "background: #e0f2fe; color: #0369a1; font-weight: 700; font-size: 12px;"
            "border-radius: 12px; padding: 6px 10px;"
        )
        tutor_layout.addWidget(badge)

        self.bubble_label = QLabel()
        self.bubble_label.setWordWrap(True)
        self.bubble_label.setStyleSheet(
            "background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 14px;"
            "padding: 11px; color: #1e293b; font-size: 13px; line-height: 1.5;"
        )
        tutor_layout.addWidget(self.bubble_label)

        self.portrait = QLabel()
        self.portrait.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.portrait.setFixedHeight(215)
        tutor_layout.addWidget(self.portrait)

        voice_row = QHBoxLayout()
        self.speak_btn = QPushButton("◎ 语音讲解本幕")
        self.speak_btn.setObjectName("primary")
        self.speak_btn.clicked.connect(self.speak_current_slide)
        self.stop_voice_btn = QPushButton("■ 静音")
        self.stop_voice_btn.clicked.connect(self.speaker.stop)
        voice_row.addWidget(self.speak_btn, 1)
        voice_row.addWidget(self.stop_voice_btn)
        tutor_layout.addLayout(voice_row)

        self.auto_speak_check = QCheckBox("翻页自动语音讲解（派蒙甜妹声）")
        self.auto_speak_check.setChecked(True)
        tutor_layout.addWidget(self.auto_speak_check)

        self.play_now_btn = QPushButton("◆ 学会啦！立刻去开一局")
        self.play_now_btn.setStyleSheet(
            "QPushButton { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #0f766e, stop:1 #0d9488);"
            "color: white; font-weight: 700; border: 0; border-radius: 10px; padding: 10px 14px; }"
            "QPushButton:hover { background: #0f766e; }"
        )
        self.play_now_btn.clicked.connect(self.start_game_requested.emit)
        tutor_layout.addWidget(self.play_now_btn)
        tutor_layout.addStretch()
        root.addWidget(tutor_card)

        # Right column: Step tabs + Live Animated Theater + Pure Gameplay Bullets + Cast Audition + Q&A
        right_scroll = QScrollArea()
        right_scroll.setWidgetResizable(True)
        right_scroll.setFrameShape(QFrame.Shape.NoFrame)
        right_body = QWidget()
        right_body.setObjectName("gameBoard")
        right = QVBoxLayout(right_body)
        right.setContentsMargins(2, 0, 8, 4)
        right.setSpacing(10)

        nav_row = QHBoxLayout()
        nav_row.setSpacing(6)
        self.step_buttons: list[QPushButton] = []
        for idx, slide in enumerate(RULE_SLIDES):
            btn = QPushButton(f"{idx + 1}. {slide.title[:6]}")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, i=idx: self.go_to(i, speak=self.auto_speak_check.isChecked()))
            nav_row.addWidget(btn)
            self.step_buttons.append(btn)
        right.addLayout(nav_row)

        # Main gameplay slide + animated mini-table theater card
        slide_card = QFrame()
        slide_card.setObjectName("glassCard")
        slide_layout = QVBoxLayout(slide_card)
        slide_layout.setContentsMargins(18, 14, 18, 14)
        slide_layout.setSpacing(8)

        head_row = QHBoxLayout()
        self.slide_badge = QLabel()
        self.slide_badge.setStyleSheet(
            "background: #eef2ff; color: #4338ca; font-weight: 700; font-size: 12px;"
            "border-radius: 9px; padding: 4px 10px;"
        )
        head_row.addWidget(self.slide_badge)
        head_row.addStretch()
        self.anim_toggle_btn = QPushButton("暂停动画")
        self.anim_toggle_btn.setFixedHeight(28)
        self.anim_toggle_btn.setStyleSheet("padding: 3px 10px; font-size: 12px;")
        self.anim_toggle_btn.clicked.connect(self._toggle_anim)
        self.anim_replay_btn = QPushButton("重播演示")
        self.anim_replay_btn.setFixedHeight(28)
        self.anim_replay_btn.setStyleSheet("padding: 3px 10px; font-size: 12px;")
        self.anim_replay_btn.clicked.connect(lambda: self.anim_stage.replay())
        self.page_counter = QLabel()
        self.page_counter.setObjectName("muted")
        head_row.addWidget(self.anim_toggle_btn)
        head_row.addWidget(self.anim_replay_btn)
        head_row.addWidget(self.page_counter)
        slide_layout.addLayout(head_row)

        self.slide_title = QLabel()
        self.slide_title.setStyleSheet("font-size: 19px; font-weight: 700; color: #0f172a;")
        slide_layout.addWidget(self.slide_title)

        self.anim_stage = RuleAnimationStage(self)
        slide_layout.addWidget(self.anim_stage)

        bullets = QVBoxLayout()
        bullets.setSpacing(6)
        self.bullet_labels = []
        for _ in range(max(len(slide.bullets) for slide in RULE_SLIDES)):
            label = QLabel()
            label.setWordWrap(True)
            label.setStyleSheet(
                "background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 9px;"
                "padding: 7px 11px; color: #1e293b; font-size: 12px;"
            )
            bullets.addWidget(label)
            self.bullet_labels.append(label)
        slide_layout.addLayout(bullets)

        self.highlight_box = QLabel()
        self.highlight_box.setWordWrap(True)
        self.highlight_box.setStyleSheet(
            "background: #fefce8; border: 1px solid #fde047; border-radius: 10px;"
            "padding: 9px 12px; color: #854d0e; font-weight: 600; font-size: 12px;"
        )
        slide_layout.addWidget(self.highlight_box)

        pager = QHBoxLayout()
        self.prev_btn = QPushButton("< 上一幕")
        self.prev_btn.clicked.connect(self._prev)
        self.next_btn = QPushButton("下一幕 >")
        self.next_btn.setObjectName("primary")
        self.next_btn.clicked.connect(self._next)
        pager.addWidget(self.prev_btn)
        pager.addStretch()
        pager.addWidget(self.next_btn)
        slide_layout.addLayout(pager)
        right.addWidget(slide_card)

        # 9-AI Clan showcase + click-to-audition natural voice
        clan_card = QFrame()
        clan_card.setObjectName("glassCard")
        clan_layout = QVBoxLayout(clan_card)
        clan_layout.setContentsMargins(14, 10, 14, 10)
        clan_layout.setSpacing(6)
        clan_title = QLabel("★ 认识本局可能抽到的九位 AI 牌友（点击名字可立即试听她的配音声线！）")
        clan_title.setStyleSheet("font-weight: 700; color: #1e293b; font-size: 12px;")
        clan_layout.addWidget(clan_title)

        roster_row = QHBoxLayout()
        roster_row.setSpacing(5)
        for actor in CAST:
            chip = QFrame()
            chip.setStyleSheet(
                f"QFrame {{ background: #f8fafc; border: 1px solid {_rgba(actor.accent, 0.50)}; border-radius: 10px; }}"
            )
            cl = QVBoxLayout(chip)
            cl.setContentsMargins(4, 4, 4, 4)
            cl.setSpacing(2)
            pic = QLabel()
            pic.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pic.setPixmap(self.sprites.scaled("idle", actor.key, 40, 40))
            cl.addWidget(pic)
            nm = QPushButton(f"◎ {actor.brand or actor.name}")
            nm.setCursor(Qt.CursorShape.PointingHandCursor)
            nm.setStyleSheet(
                f"QPushButton {{ font-size: 11px; font-weight: 700; color: {actor.accent};"
                "border: 0; background: transparent; padding: 1px; }}"
                "QPushButton:hover { text-decoration: underline; }"
            )
            nm.clicked.connect(lambda _checked=False, k=actor.key: self._audition_cast(k))
            cl.addWidget(nm)
            vtag = QLabel(actor.voice_style[:5])
            vtag.setAlignment(Qt.AlignmentFlag.AlignCenter)
            vtag.setStyleSheet("font-size: 9px; color: #64748b; border: 0; background: transparent;")
            cl.addWidget(vtag)
            chip.setToolTip(f"{actor.name} · {actor.voice_style}\n点击试听：「{actor.sample_line}」")
            roster_row.addWidget(chip)
        clan_layout.addLayout(roster_row)
        right.addWidget(clan_card)

        # Live Gameplay Q&A
        qa_card = QFrame()
        qa_card.setObjectName("glassCard")
        qa_layout = QVBoxLayout(qa_card)
        qa_layout.setContentsMargins(14, 12, 14, 12)
        qa_layout.setSpacing(8)
        qa_title = QLabel("◎ 还有规则不明白？直接问鲸鱼娘！")
        qa_title.setStyleSheet("font-weight: 700; color: #0f172a; font-size: 13px;")
        qa_layout.addWidget(qa_title)

        chips_row = QHBoxLayout()
        chips_row.setSpacing(6)
        for q in QUICK_RULE_QUESTIONS[:3]:
            btn = QPushButton(q)
            btn.setStyleSheet(
                "QPushButton { background: #eff6ff; color: #1d4ed8; border: 1px solid #bfdbfe;"
                "border-radius: 14px; padding: 5px 10px; font-size: 12px; }"
                "QPushButton:hover { background: #dbeafe; }"
            )
            btn.clicked.connect(lambda _checked=False, text=q: self.ask_question(text))
            chips_row.addWidget(btn)
        qa_layout.addLayout(chips_row)

        chips_row2 = QHBoxLayout()
        chips_row2.setSpacing(6)
        for q in QUICK_RULE_QUESTIONS[3:]:
            btn = QPushButton(q)
            btn.setStyleSheet(
                "QPushButton { background: #f5f3ff; color: #6d28d9; border: 1px solid #ddd6fe;"
                "border-radius: 14px; padding: 5px 10px; font-size: 12px; }"
                "QPushButton:hover { background: #ede9fe; }"
            )
            btn.clicked.connect(lambda _checked=False, text=q: self.ask_question(text))
            chips_row2.addWidget(btn)
        chips_row2.addStretch()
        qa_layout.addLayout(chips_row2)

        input_row = QHBoxLayout()
        self.qa_input = QLineEdit()
        self.qa_input.setPlaceholderText("输入任何关于狼人杀玩法、职业技能或胜负规则的问题…")
        self.qa_input.returnPressed.connect(lambda: self.ask_question(self.qa_input.text()))
        self.ask_btn = QPushButton("问大肥鱼 ↗")
        self.ask_btn.setObjectName("primary")
        self.ask_btn.clicked.connect(lambda: self.ask_question(self.qa_input.text()))
        input_row.addWidget(self.qa_input, 1)
        input_row.addWidget(self.ask_btn)
        qa_layout.addLayout(input_row)

        self.qa_answer = QLabel("点击上方快捷问题或打字提问，大肥鱼会用语音为你解答狼人杀玩法哦~")
        self.qa_answer.setWordWrap(True)
        self.qa_answer.setStyleSheet(
            "background: #f8fafc; border-radius: 10px; padding: 9px 12px; color: #334155; font-size: 12px;"
        )
        qa_layout.addWidget(self.qa_answer)
        right.addWidget(qa_card)
        right.addStretch()

        right_scroll.setWidget(right_body)
        root.addWidget(right_scroll, 1)

    def _toggle_anim(self):
        next_state = not self.anim_stage.playing
        self.anim_stage.set_playing(next_state)
        self.anim_toggle_btn.setText("暂停动画" if next_state else "继续动画")

    def go_to(self, index: int, *, speak: bool = False):
        self.current_index = max(0, min(len(RULE_SLIDES) - 1, index))
        self._render_slide(speak=speak)

    def _prev(self):
        self.go_to(self.current_index - 1, speak=self.auto_speak_check.isChecked())

    def _next(self):
        self.go_to(self.current_index + 1, speak=self.auto_speak_check.isChecked())

    def _audition_cast(self, key: str):
        actor = get_character(key)
        self.bubble_label.setText(f"【{actor.name} · {actor.voice_style}】\n「{actor.sample_line}」")
        self.portrait.setPixmap(self.sprites.scaled("speaking", actor.key, 210, 212))
        self.pet_react.emit("speaking", f"{actor.brand}：{actor.sample_line[:60]}")
        self.speaker.say(actor.sample_line, character=actor, tone="happy")

    def _render_slide(self, *, speak: bool = False):
        slide = RULE_SLIDES[self.current_index]
        self.slide_badge.setText(slide.badge)
        self.page_counter.setText(f"{self.current_index + 1} / {len(RULE_SLIDES)}")
        self.slide_title.setText(slide.title)
        self.bubble_label.setText(f"「{slide.speech}」")
        self.highlight_box.setText(slide.highlight)
        self.portrait.setPixmap(self.sprites.scaled(slide.emotion, "deepseek", 210, 212))
        self.anim_stage.set_scene(slide.scene)
        self.prev_btn.setEnabled(self.current_index > 0)
        self.next_btn.setEnabled(self.current_index < len(RULE_SLIDES) - 1)

        for index, label in enumerate(self.bullet_labels):
            label.setText(slide.bullets[index] if index < len(slide.bullets) else "")
            label.setVisible(index < len(slide.bullets))

        for idx, btn in enumerate(self.step_buttons):
            if idx == self.current_index:
                btn.setStyleSheet(
                    "QPushButton { background: #2563eb; color: white; border: 0; font-weight: 700;"
                    "border-radius: 9px; padding: 6px 10px; font-size: 12px; }"
                )
            else:
                btn.setStyleSheet(
                    "QPushButton { background: white; color: #475569; border: 1px solid #cbd5e1;"
                    "border-radius: 9px; padding: 6px 10px; font-size: 12px; }"
                    "QPushButton:hover { background: #eff6ff; color: #1d4ed8; }"
                )
        self.pet_react.emit(slide.emotion, slide.speech[:72])
        if speak:
            self.speak_current_slide()

    def speak_current_slide(self):
        slide = RULE_SLIDES[self.current_index]
        self.portrait.setPixmap(self.sprites.scaled("speaking", "deepseek", 210, 212))
        self.pet_react.emit("speaking", slide.speech[:72])
        self.speaker.say(slide.speech, character=get_character("deepseek"), tone=slide.emotion)

    def ask_question(self, text: str):
        question = str(text or "").strip()
        if not question or self._busy:
            return
        self._busy = True
        self.ask_btn.setEnabled(False)
        self.qa_input.clear()
        self.qa_answer.setText(f"正在思考你的问题「{question}」…")
        self.portrait.setPixmap(self.sprites.scaled("thinking", "deepseek", 210, 212))
        self.pet_react.emit("thinking", "让大肥鱼想想怎么讲最清楚…")
        settings_copy = copy.deepcopy(self.settings)

        def done(result):
            answer, emotion, _source = result
            self._busy = False
            self.ask_btn.setEnabled(True)
            self.qa_answer.setText(f"鲸鱼娘解答：{answer}")
            self.bubble_label.setText(f"「{answer}」")
            self.portrait.setPixmap(self.sprites.scaled(emotion, "deepseek", 210, 212))
            self.pet_react.emit(emotion, answer[:72])
            self.speaker.say(answer, character=get_character("deepseek"), tone=emotion)

        def fail(message):
            self._busy = False
            self.ask_btn.setEnabled(True)
            self.qa_answer.setText(f"回答暂未完成：{message}")
            self.portrait.setPixmap(self.sprites.scaled("idle", "deepseek", 210, 212))

        job = Job(lambda: ask_pet_rule_question(question, settings_copy))
        self._jobs.add(job)
        job.signals.result.connect(done, Qt.ConnectionType.QueuedConnection)
        job.signals.error.connect(fail, Qt.ConnectionType.QueuedConnection)
        job.signals.finished.connect(lambda j=job: self._jobs.discard(j), Qt.ConnectionType.QueuedConnection)
        self._pool.start(job)
