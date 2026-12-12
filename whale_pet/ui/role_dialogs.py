"""Illustrated Werewolf Role Card popup and Host-guided Night / Vote Action popups."""
from __future__ import annotations

import math
from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import (
    QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient,
)
from PySide6.QtWidgets import (
    QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from whale_pet.game.cast import Character, HOST_CHARACTER


ROLE_META: dict[str, dict[str, str]] = {
    "wolf": {
        "title": "狼人 · WEREWOLF",
        "camp": "狼人阵营",
        "camp_color": "#dc2626",
        "bg1": "#3b0a18",
        "bg2": "#180914",
        "accent": "#fb7185",
        "summary": "暗夜潜伏的狩猎者，白天伪装成好人混淆视听。",
        "skill": "夜间技能：每晚与狼队友共同商议，秘密袭击一名非狼人存活玩家。",
        "goal": "获胜条件：让存活狼人数达到或超过存活好人数。",
    },
    "seer": {
        "title": "预言家 · SEER",
        "camp": "好人阵营 · 神职",
        "camp_color": "#2563eb",
        "bg1": "#172554",
        "bg2": "#0c142c",
        "accent": "#60a5fa",
        "summary": "手握星辉水晶球的信息核心，引领好人阵营找出狼人。",
        "skill": "夜间技能：每晚秘密查验一名其他存活玩家，得知其为【好人】或【狼人】。",
        "goal": "获胜条件：与好人配合将全部狼人放逐出局。",
    },
    "witch": {
        "title": "女巫 · WITCH",
        "camp": "好人阵营 · 神职",
        "camp_color": "#7c3aed",
        "bg1": "#2e1065",
        "bg2": "#120a2a",
        "accent": "#c084fc",
        "summary": "掌控生死双药的神秘药剂师，一念改写夜间战局。",
        "skill": "夜间技能：拥有 1 瓶解药（救当夜倒牌者）和 1 瓶毒药（毒杀一名存活者），各限一次。",
        "goal": "获胜条件：善用双药保护神职、淘汰狼人，助好人阵营获胜。",
    },
    "villager": {
        "title": "平民 · VILLAGER",
        "camp": "好人阵营",
        "camp_color": "#d97706",
        "bg1": "#451a03",
        "bg2": "#1c1208",
        "accent": "#fbbf24",
        "summary": "虽无夜间特殊技能，却拥有最宝贵的推理发言与投票裁决权。",
        "skill": "白天行动：倾听全场发言、捕捉矛盾与神态破绽，投出关键一票！",
        "goal": "获胜条件：识破狼人伪装，将全部狼人投票放逐。",
    },
}


class RoleArtWidget(QWidget):
    """Custom illustrated tarot-style emblem drawn cleanly with QPainter."""

    def __init__(self, role: str, parent=None):
        super().__init__(parent)
        self.role = role if role in ROLE_META else "villager"
        self.setFixedSize(196, 224)

    def paintEvent(self, event):
        meta = ROLE_META[self.role]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()

        # Card background gradient
        grad = QLinearGradient(0, 0, w, h)
        grad.setColorAt(0.0, QColor(meta["bg1"]))
        grad.setColorAt(1.0, QColor(meta["bg2"]))
        p.setBrush(grad)
        p.setPen(QPen(QColor(meta["accent"]), 2.5))
        p.drawRoundedRect(4, 4, w - 8, h - 8, 16, 16)

        # Inner ornate tarot frame
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 65), 1.0))
        p.drawRoundedRect(12, 12, w - 24, h - 24, 11, 11)

        # Ambient radial glow
        cx, cy = w / 2.0, h * 0.44
        glow = QRadialGradient(cx, cy, 78)
        accent = QColor(meta["accent"])
        glow.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), 110))
        glow.setColorAt(1.0, QColor(accent.red(), accent.green(), accent.blue(), 0))
        p.setBrush(glow)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx, cy), 78, 78)

        if self.role == "wolf":
            self._draw_wolf(p, cx, cy)
        elif self.role == "seer":
            self._draw_seer(p, cx, cy)
        elif self.role == "witch":
            self._draw_witch(p, cx, cy)
        else:
            self._draw_villager(p, cx, cy)

        # Role title ribbon at bottom
        p.setPen(QColor("#f8fafc"))
        p.setFont(QFont("Microsoft YaHei", 11, QFont.Weight.Bold))
        p.drawText(QRectF(14, h - 46, w - 28, 28), Qt.AlignmentFlag.AlignCenter, meta["title"].split(" · ")[0])
        p.setPen(QColor(meta["accent"]))
        p.setFont(QFont("Microsoft YaHei", 8, QFont.Weight.Bold))
        p.drawText(QRectF(14, h - 24, w - 28, 16), Qt.AlignmentFlag.AlignCenter, meta["camp"])

    def _draw_wolf(self, p: QPainter, cx: float, cy: float):
        # Crimson full moon behind wolf
        p.setBrush(QColor("#e11d48"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx, cy - 12), 46, 46)
        # Stylized wolf head silhouette
        head = QPolygonF([
            QPointF(cx, cy + 44),
            QPointF(cx - 34, cy + 12),
            QPointF(cx - 42, cy - 12),
            QPointF(cx - 32, cy - 48),  # left ear tip
            QPointF(cx - 12, cy - 22),
            QPointF(cx + 12, cy - 22),
            QPointF(cx + 32, cy - 48),  # right ear tip
            QPointF(cx + 42, cy - 12),
            QPointF(cx + 34, cy + 12),
        ])
        p.setBrush(QColor("#1e1b2e"))
        p.setPen(QPen(QColor("#fda4af"), 2.0))
        p.drawPolygon(head)
        # Glowing fierce amber eyes
        p.setBrush(QColor("#fbbf24"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(QPolygonF([QPointF(cx - 22, cy - 6), QPointF(cx - 8, cy - 1), QPointF(cx - 18, cy + 5)]))
        p.drawPolygon(QPolygonF([QPointF(cx + 22, cy - 6), QPointF(cx + 8, cy - 1), QPointF(cx + 18, cy + 5)]))
        # Sharp white fangs
        p.setBrush(QColor("#f8fafc"))
        p.drawPolygon(QPolygonF([QPointF(cx - 11, cy + 19), QPointF(cx - 7, cy + 31), QPointF(cx - 3, cy + 19)]))
        p.drawPolygon(QPolygonF([QPointF(cx + 3, cy + 19), QPointF(cx + 7, cy + 31), QPointF(cx + 11, cy + 19)]))

    def _draw_seer(self, p: QPainter, cx: float, cy: float):
        # Golden crystal stand
        p.setBrush(QColor("#f59e0b"))
        p.setPen(QPen(QColor("#fef08a"), 1.5))
        stand = QPolygonF([
            QPointF(cx - 34, cy + 44), QPointF(cx + 34, cy + 44),
            QPointF(cx + 22, cy + 28), QPointF(cx - 22, cy + 28),
        ])
        p.drawPolygon(stand)
        # Crystal orb
        orb = QRadialGradient(cx - 12, cy - 16, 46)
        orb.setColorAt(0.0, QColor("#e0f2fe"))
        orb.setColorAt(0.45, QColor("#38bdf8"))
        orb.setColorAt(1.0, QColor("#1e3a8a"))
        p.setBrush(orb)
        p.setPen(QPen(QColor("#bae6fd"), 2.2))
        p.drawEllipse(QPointF(cx, cy - 4), 40, 40)
        # Mystic all-seeing eye inside orb
        eye_path = QPainterPath()
        eye_path.moveTo(cx - 24, cy - 4)
        eye_path.quadTo(cx, cy - 22, cx + 24, cy - 4)
        eye_path.quadTo(cx, cy + 14, cx - 24, cy - 4)
        p.setBrush(QColor(255, 255, 255, 225))
        p.setPen(QPen(QColor("#1d4ed8"), 1.8))
        p.drawPath(eye_path)
        p.setBrush(QColor("#1d4ed8"))
        p.drawEllipse(QPointF(cx, cy - 4), 8, 8)
        p.setBrush(QColor("#fef08a"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx + 2, cy - 6), 3, 3)
        # Surrounding stars
        for ang in range(0, 360, 60):
            rad = math.radians(ang)
            sx, sy = cx + math.cos(rad) * 54, cy - 4 + math.sin(rad) * 50
            p.drawEllipse(QPointF(sx, sy), 2.8, 2.8)

    def _draw_witch(self, p: QPainter, cx: float, cy: float):
        # Twin potion flasks: left green heal potion, right purple poison potion
        for dx, liquid, rim in ((-24, "#10b981", "#6ee7b7"), (24, "#a855f7", "#e9d5ff")):
            fx, fy = cx + dx, cy + 10
            # Flask neck
            p.setBrush(QColor(255, 255, 255, 45))
            p.setPen(QPen(QColor(rim), 2.0))
            p.drawRoundedRect(int(fx - 7), int(fy - 38), 14, 20, 4, 4)
            p.drawRoundedRect(int(fx - 10), int(fy - 42), 20, 6, 3, 3)
            # Flask bulb
            p.drawEllipse(QPointF(fx, fy + 4), 24, 24)
            # Glowing liquid fill (lower half)
            p.setBrush(QColor(liquid))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawChord(QRectF(fx - 21, fy - 17, 42, 42), 180 * 16, 180 * 16)
            p.drawEllipse(QPointF(fx - 6, fy + 6), 4, 4)
            p.drawEllipse(QPointF(fx + 5, fy - 2), 3, 3)
        # Cute little witch hat crest above
        hat = QPolygonF([QPointF(cx, cy - 58), QPointF(cx - 24, cy - 28), QPointF(cx + 24, cy - 28)])
        p.setBrush(QColor("#1e1b4b"))
        p.setPen(QPen(QColor("#f59e0b"), 1.8))
        p.drawPolygon(hat)
        p.drawLine(QPointF(cx - 34, cy - 28), QPointF(cx + 34, cy - 28))

    def _draw_villager(self, p: QPainter, cx: float, cy: float):
        # Protective village shield + warm glowing lantern
        shield = QPolygonF([
            QPointF(cx - 38, cy - 34), QPointF(cx + 38, cy - 34),
            QPointF(cx + 34, cy + 12), QPointF(cx, cy + 44), QPointF(cx - 34, cy + 12),
        ])
        p.setBrush(QColor("#92400e"))
        p.setPen(QPen(QColor("#fcd34d"), 2.5))
        p.drawPolygon(shield)
        # Warm glowing lantern core
        lantern = QRadialGradient(cx, cy - 2, 24)
        lantern.setColorAt(0.0, QColor("#fef9c3"))
        lantern.setColorAt(0.6, QColor("#fbbf24"))
        lantern.setColorAt(1.0, QColor("#d97706"))
        p.setBrush(lantern)
        p.setPen(QPen(QColor("#fffbeb"), 1.5))
        p.drawRoundedRect(int(cx - 14), int(cy - 18), 28, 34, 8, 8)
        p.setPen(QPen(QColor("#fcd34d"), 2.0))
        p.drawArc(int(cx - 10), int(cy - 30), 20, 18, 0, 180 * 16)


class RoleCardDialog(QDialog):
    """Popup identity card shown automatically right after role draw."""

    def __init__(
        self,
        seat: int,
        role: str,
        *,
        host: Character | None = None,
        wolf_teammates: list[int] | None = None,
        require_flip: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self.role = role
        self.meta = ROLE_META.get(role, ROLE_META["villager"])
        self.setWindowTitle(f"你的身份牌 · {seat} 号席位")
        self.setModal(True)
        self.setFixedWidth(520)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        host_name = host.name if host else HOST_CHARACTER.name
        top = QLabel(f"★ 主持人【{host_name}】已为 {seat} 号玩家秘密发放身份牌")
        top.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.setStyleSheet(
            "background: #1e293b; color: #fde68a; font-weight: 700; font-size: 13px;"
            "border-radius: 10px; padding: 8px 12px;"
        )
        root.addWidget(top)

        self.veil_widget = QWidget()
        veil_l = QVBoxLayout(self.veil_widget)
        veil_l.setSpacing(12)
        veil_tip = QLabel(f"当前为同机多人模式，请确认仅【{seat} 号玩家】本人在看屏幕，其余玩家请回避！")
        veil_tip.setWordWrap(True)
        veil_tip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        veil_tip.setStyleSheet("font-size: 14px; font-weight: 600; color: #334155; padding: 24px 8px;")
        flip_btn = QPushButton(f"翻开 {seat} 号身份牌")
        flip_btn.setObjectName("primary")
        flip_btn.setFixedHeight(40)
        flip_btn.clicked.connect(self._reveal)
        veil_l.addWidget(veil_tip)
        veil_l.addWidget(flip_btn)
        root.addWidget(self.veil_widget)

        self.card_widget = QWidget()
        card_row = QHBoxLayout(self.card_widget)
        card_row.setContentsMargins(0, 0, 0, 0)
        card_row.setSpacing(16)

        art = RoleArtWidget(role, self)
        card_row.addWidget(art)

        info_col = QVBoxLayout()
        info_col.setSpacing(8)
        title = QLabel(self.meta["title"])
        title.setStyleSheet(f"font-size: 19px; font-weight: 700; color: {self.meta['camp_color']};")
        camp = QLabel(f"阵营：{self.meta['camp']} · 席位：{seat} 号")
        camp.setStyleSheet(
            f"background: {self.meta['camp_color']}; color: white; font-weight: 700;"
            "font-size: 12px; border-radius: 8px; padding: 4px 10px;"
        )
        summary = QLabel(self.meta["summary"])
        summary.setWordWrap(True)
        summary.setStyleSheet("color: #334155; font-size: 13px;")

        skill = QLabel(self.meta["skill"])
        skill.setWordWrap(True)
        skill.setStyleSheet(
            "background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 9px;"
            "padding: 9px 10px; color: #0f172a; font-size: 12px; font-weight: 600;"
        )

        goal = QLabel(self.meta["goal"])
        goal.setWordWrap(True)
        goal.setStyleSheet("color: #475569; font-size: 12px;")

        info_col.addWidget(title)
        info_col.addWidget(camp)
        info_col.addWidget(summary)
        info_col.addWidget(skill)
        info_col.addWidget(goal)

        if wolf_teammates:
            mate = QLabel("你的狼人队友：" + "、".join(f"{t} 号" for t in wolf_teammates))
            mate.setStyleSheet(
                "background: #fef2f2; color: #b91c1c; border: 1px solid #fecaca;"
                "border-radius: 8px; padding: 6px 10px; font-weight: 700; font-size: 12px;"
            )
            info_col.addWidget(mate)
        info_col.addStretch()
        card_row.addLayout(info_col, 1)
        root.addWidget(self.card_widget)

        self.confirm_btn = QPushButton("记好身份牌，听从主持人进入黑夜")
        self.confirm_btn.setObjectName("primary")
        self.confirm_btn.setFixedHeight(40)
        self.confirm_btn.clicked.connect(self.accept)
        root.addWidget(self.confirm_btn)

        self.veil_widget.setVisible(require_flip)
        self.card_widget.setVisible(not require_flip)
        self.confirm_btn.setVisible(not require_flip)

    def _reveal(self):
        self.veil_widget.hide()
        self.card_widget.show()
        self.confirm_btn.show()


class TurnActionDialog(QDialog):
    """Host-guided popup for human Night Role Actions (wolf/seer/witch) and Voting."""

    def __init__(
        self,
        action: str,
        seat: int,
        role: str,
        legal_targets: list[int],
        names: dict[int, str],
        cast: dict[int, Character],
        sprites,
        *,
        host: Character | None = None,
        extra_info: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self.selected_target: int | None = None
        self.action = action
        self.setModal(True)
        self.setMinimumWidth(520)

        titles = {
            "attack": "狼人暗夜行动 · 请选择袭击目标",
            "inspect": "预言家暗夜行动 · 请选择查验目标",
            "heal": "女巫暗夜行动 · 是否使用解药",
            "poison": "女巫暗夜行动 · 是否使用毒药",
            "vote": "圆桌放逐投票 · 请选择投票目标",
        }
        self.setWindowTitle(titles.get(action, "回合行动"))

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        host_char = host or HOST_CHARACTER
        banner = QFrame()
        banner.setStyleSheet(
            "QFrame { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #1e293b, stop:1 #1e3a5f);"
            "border-radius: 12px; }"
        )
        bl = QHBoxLayout(banner)
        bl.setContentsMargins(12, 10, 12, 10)
        bl.setSpacing(10)
        hpic = QLabel()
        hpic.setFixedSize(56, 56)
        hpic.setPixmap(sprites.scaled("speaking", host_char.key, 54, 54))
        bl.addWidget(hpic)
        hcol = QVBoxLayout()
        htitle = QLabel(f"★ 主持人【{host_char.name}】指示 · {seat} 号玩家")
        htitle.setStyleSheet("color: #fbbf24; font-weight: 700; font-size: 13px; background: transparent;")
        prompt_map = {
            "attack": "狼人请睁眼！请点击下方头像，秘密选择今晚要袭击的目标：",
            "inspect": "预言家请睁眼！请点击下方头像，秘密查验一名玩家的真实阵营：",
            "heal": "女巫请睁眼！请决定是否使用唯一一瓶解药救活倒牌玩家：",
            "poison": "女巫请决定：今晚是否使用毒药淘汰一名存活玩家？",
            "vote": "本轮发言结束！请点击下方头像，投出你的放逐票（不可投自己）：",
        }
        hdesc = QLabel(prompt_map.get(action, "请选择你的目标："))
        hdesc.setWordWrap(True)
        hdesc.setStyleSheet("color: #f8fafc; font-size: 13px; background: transparent;")
        hcol.addWidget(htitle)
        hcol.addWidget(hdesc)
        bl.addLayout(hcol, 1)
        root.addWidget(banner)

        if extra_info:
            info_lbl = QLabel(extra_info)
            info_lbl.setWordWrap(True)
            info_lbl.setStyleSheet(
                "background: #fefce8; border: 1px solid #fde047; color: #854d0e;"
                "border-radius: 9px; padding: 8px 12px; font-weight: 600; font-size: 13px;"
            )
            root.addWidget(info_lbl)

        grid = QGridLayout()
        grid.setSpacing(10)
        for idx, target in enumerate(legal_targets):
            actor = cast.get(target)
            btn = QPushButton()
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumHeight(88)
            btn.setStyleSheet(
                "QPushButton { background: #ffffff; border: 2px solid #cbd5e1; border-radius: 12px; padding: 8px; }"
                "QPushButton:hover { background: #eff6ff; border-color: #2563eb; }"
            )
            bl_btn = QHBoxLayout(btn)
            bl_btn.setContentsMargins(8, 6, 8, 6)
            pic = QLabel()
            pic.setFixedSize(60, 60)
            pic.setAlignment(Qt.AlignmentFlag.AlignCenter)
            if actor is not None:
                pic.setPixmap(sprites.scaled("idle", actor.key, 58, 58))
            else:
                pic.setText("真人")
                pic.setStyleSheet("background: #e0f2fe; color: #0369a1; font-weight: 700; border-radius: 10px;")
            lbl_text = f"使用解药救 {names[target]}" if action == "heal" else names[target]
            name_lbl = QLabel(lbl_text)
            name_lbl.setWordWrap(True)
            name_lbl.setStyleSheet("font-weight: 700; color: #0f172a; font-size: 13px; background: transparent;")
            bl_btn.addWidget(pic)
            bl_btn.addWidget(name_lbl, 1)
            btn.clicked.connect(lambda _checked=False, t=target: self._pick(t))
            grid.addWidget(btn, idx // 2, idx % 2)
        root.addLayout(grid)

        if action in {"heal", "poison"}:
            skip_btn = QPushButton("跳过，本夜不使用此药水")
            skip_btn.setFixedHeight(38)
            skip_btn.clicked.connect(lambda: self._pick(None))
            root.addWidget(skip_btn)

    def _pick(self, target: int | None):
        self.selected_target = target
        self.accept()
