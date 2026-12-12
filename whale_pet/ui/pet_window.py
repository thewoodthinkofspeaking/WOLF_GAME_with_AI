"""Transparent draggable desktop pet + Floating Multi-AI Werewolf Round Table overlay."""
from __future__ import annotations

import json
import math
from collections import OrderedDict
from PySide6.QtCore import Qt, QTimer, Signal, QPointF, QRectF
from PySide6.QtGui import QPainter, QPixmap, QColor, QFont, QLinearGradient, QPen, QPolygonF
from PySide6.QtWidgets import QWidget, QMenu, QApplication
from whale_pet.config import ROOT
from whale_pet.game.cast import CAST, HOST_CHARACTER, Character, get_character
from whale_pet.services.fast_track import STATES


class SpriteStore:
    def __init__(self):
        manifest_path = ROOT / "assets" / "character.json"
        self.manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {"states": {}}
        self.cache: dict[str, QPixmap] = {}
        self._resolved: dict[tuple[str, str], QPixmap] = {}
        self._scaled: OrderedDict[tuple[int, int, int], QPixmap] = OrderedDict()

    def preload(self):
        """Decode the finite pose set before the interactive windows open."""
        for actor in (*CAST, HOST_CHARACTER):
            for state in STATES:
                self.pixmap(state, actor.key)
        for state in self.manifest.get("states", {}):
            self.pixmap(state)

    def pixmap(self, state: str = "idle", character: str = "deepseek") -> QPixmap:
        identity = (state, character)
        if identity in self._resolved:
            return self._resolved[identity]
        cast_dir = ROOT / "assets" / "cast" / character
        path = cast_dir / f"{state}.png"
        if not path.exists():
            alias = {"thinking": "skeptical", "sad": "nervous"}.get(state, "idle")
            path = cast_dir / f"{alias}.png"
        if not path.exists():
            fallback = get_character(character).fallback_key
            fb_dir = ROOT / "assets" / "cast" / fallback
            path = fb_dir / f"{state}.png"
            if not path.exists():
                alias = {"thinking": "skeptical", "sad": "nervous"}.get(state, "idle")
                path = fb_dir / f"{alias}.png"
        if not path.exists():
            name = self.manifest.get("states", {}).get(state, f"states/{state}.png")
            path = ROOT / "assets" / name
        if not path.exists():
            path = ROOT / "assets" / "states" / "idle.png"
        key = str(path)
        if key not in self.cache:
            self.cache[key] = QPixmap(key)
        self._resolved[identity] = self.cache[key]
        return self._resolved[identity]

    def scaled(self, state, character, width, height):
        pixmap = self.pixmap(state, character)
        key = (pixmap.cacheKey(), width, height)
        if key not in self._scaled:
            self._scaled[key] = pixmap.scaled(
                width, height,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        self._scaled.move_to_end(key)
        if len(self._scaled) > 320:
            self._scaled.popitem(last=False)
        return self._scaled[key]


class PetWindow(QWidget):
    open_requested = Signal()
    game_requested = Signal()
    rules_requested = Signal()
    stage_requested = Signal()
    quit_requested = Signal()
    record_requested = Signal()

    def __init__(self, sprites: SpriteStore, size=270, parent=None):
        super().__init__(
            parent,
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("鲸鱼娘 · 双击聊天 / 右键菜单")
        self.sprites = sprites
        animation = sprites.manifest.get("animation", {})
        self.float_amplitude = max(0.0, min(12.0, float(animation.get("amplitude_px", 3.5))))
        self.state = "idle"
        self.character = "deepseek"
        self.bubble = "你好呀！双击陪我聊天，或右键听我讲狼人杀玩法~"
        self.phase = 0.0
        self.drag_offset = None
        self.moved = False
        self.set_size(size)
        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.right() - self.width() - 32, screen.bottom() - self.height() - 22)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(max(20, min(250, int(animation.get("interval_ms", 50)))))
        self.bubble_timer = QTimer(self)
        self.bubble_timer.setSingleShot(True)
        self.bubble_timer.timeout.connect(self._clear_bubble)
        self.setToolTip("左键拖动 · 双击打开主控台 · 右键快捷菜单")

    def set_size(self, size):
        self.pet_size = int(size)
        self.setFixedSize(self.pet_size + 64, self.pet_size + 124)

    def react(self, state="idle", text=""):
        self.state = state
        if text:
            self.bubble = text[:82]
            self.bubble_timer.start(11000)
        self.update()

    def _clear_bubble(self):
        self.bubble = ""
        self.update()

    def _tick(self):
        self.phase += 0.12
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        actor = get_character(self.character)
        accent = QColor(actor.accent)
        if self.bubble:
            rect_w = self.width() - 14
            rect_h = 84
            painter.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 190), 2.0))
            painter.setBrush(QColor(252, 254, 255, 246))
            painter.drawRoundedRect(7, 4, rect_w, rect_h, 16, 16)
            mid_x = self.width() // 2
            triangle = QPolygonF([QPointF(mid_x - 8, 88), QPointF(mid_x + 8, 88), QPointF(mid_x, 97)])
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawPolygon(triangle)
            painter.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 34))
            painter.drawRoundedRect(16, 10, 162, 20, 9, 9)
            painter.setPen(accent.darker(120))
            painter.setFont(QFont("Microsoft YaHei", 8, QFont.Weight.Bold))
            painter.drawText(20, 10, 154, 20, Qt.AlignmentFlag.AlignCenter, actor.name[:14])
            painter.setPen(QColor("#1e293b"))
            painter.setFont(QFont("Microsoft YaHei", 9))
            painter.drawText(
                16, 31, self.width() - 32, 52,
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                self.bubble,
            )
        target = self.sprites.scaled(self.state, self.character, self.pet_size + 26, self.pet_size + 14)
        if not target.isNull():
            y_pos = 100 + int(math.sin(self.phase) * self.float_amplitude)
            painter.drawPixmap((self.width() - target.width()) // 2, y_pos, target)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self.moved = False
            event.accept()

    def mouseMoveEvent(self, event):
        if self.drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self.drag_offset)
            self.moved = True
            event.accept()

    def mouseReleaseEvent(self, event):
        if self.drag_offset is not None:
            self.drag_offset = None
            screen = self.screen().availableGeometry()
            self.move(
                max(screen.left(), min(self.x(), screen.right() - self.width() + 1)),
                max(screen.top(), min(self.y(), screen.bottom() - self.height() + 1)),
            )
            if not self.moved:
                self.react("happy", "我在这里哦！双击打开主舞台，右键可以听我讲规则~")

    def mouseDoubleClickEvent(self, event):
        self.open_requested.emit()

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.addAction("★ 听桌宠讲狼人杀规则", self.rules_requested.emit)
        menu.addAction("◆ 打开狼人杀圆桌舞台", self.game_requested.emit)
        menu.addAction("★ 打开 MindSpore / CUDA 展台", self.stage_requested.emit)
        menu.addAction("◎ 打开鲸鱼娘聊天", self.open_requested.emit)
        menu.addAction("● 录一段语音", self.record_requested.emit)
        menu.addSeparator()
        menu.addAction("退出桌宠", self.quit_requested.emit)
        menu.exec(event.globalPos())


class RoundTablePetWindow(QWidget):
    """Floating transparent multi-AI Round Table desktop pet shown during Werewolf matches."""

    open_requested = Signal()
    single_pet_requested = Signal()
    quit_requested = Signal()

    def __init__(self, sprites: SpriteStore, parent=None):
        super().__init__(
            parent,
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("AI 圆桌桌宠舞台 · 拖动移动 / 双击回主窗")
        self.sprites = sprites
        self.setFixedSize(720, 290)
        self.host: Character = HOST_CHARACTER
        self.host_state: str = "idle"
        self.cast: dict[int, Character] = {}
        self.seat_states: dict[int, str] = {}
        self.alive_seats: set[int] = set(range(1, 7))
        self.active_speaker_seat: int | None = None
        self.host_speaking: bool = False
        self.bubble_name: str = ""
        self.bubble_text: str = ""
        self.bubble_accent: str = "#38bdf8"
        self.phase = 0.0
        self.drag_offset = None
        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.right() - self.width() - 28, screen.bottom() - self.height() - 18)
        self.timer = QTimer(self, interval=55)
        self.timer.timeout.connect(self._tick)
        self.timer.start()
        self.bubble_timer = QTimer(self)
        self.bubble_timer.setSingleShot(True)
        self.bubble_timer.timeout.connect(self._clear_bubble)
        self.setToolTip("AI 桌宠圆桌 · 左键拖动 · 双击打开主控台 · 右键切回单桌宠")

    def sync_table(
        self,
        *,
        host: Character,
        cast: dict[int, Character],
        seat_states: dict[int, str],
        alive_seats: set[int],
        speaking_seat: int | None = None,
        host_speaking: bool = False,
        bubble_name: str = "",
        bubble_text: str = "",
        bubble_accent: str = "",
    ):
        self.host = host
        self.cast = dict(cast)
        self.seat_states = dict(seat_states)
        self.alive_seats = set(alive_seats)
        self.active_speaker_seat = speaking_seat
        self.host_speaking = host_speaking
        self.host_state = "speaking" if host_speaking else "idle"
        if bubble_text:
            self.bubble_name = bubble_name
            self.bubble_text = bubble_text[:92]
            self.bubble_accent = bubble_accent or host.accent
            self.bubble_timer.start(12000)
        self.update()

    def _clear_bubble(self):
        self.bubble_text = ""
        self.update()

    def _tick(self):
        if self.isVisible():
            self.phase += 0.11
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        w, h = self.width(), self.height()

        # Translucent Moonlit Round Table base
        table_grad = QLinearGradient(0, h - 108, 0, h - 8)
        table_grad.setColorAt(0.0, QColor(15, 23, 42, 205))
        table_grad.setColorAt(1.0, QColor(30, 58, 95, 225))
        p.setBrush(table_grad)
        p.setPen(QPen(QColor(56, 189, 248, 170), 2.0))
        p.drawRoundedRect(16, h - 102, w - 32, 92, 44, 44)

        # Subtle table title pill
        p.setPen(QColor(186, 230, 253, 210))
        p.setFont(QFont("Microsoft YaHei", 8, QFont.Weight.Bold))
        p.drawText(QRectF(0, h - 28, w, 18), Qt.AlignmentFlag.AlignCenter, "★ 月夜 AI 桌宠圆桌 · 实时微反应舞台")

        # Top speech bubble (Host or active AI speaker)
        if self.bubble_text:
            accent = QColor(self.bubble_accent)
            p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 210), 2.0))
            p.setBrush(QColor(252, 254, 255, 246))
            p.drawRoundedRect(38, 6, w - 76, 66, 15, 15)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 34))
            p.drawRoundedRect(50, 12, 180, 18, 8, 8)
            p.setPen(accent.darker(120))
            p.setFont(QFont("Microsoft YaHei", 8, QFont.Weight.Bold))
            p.drawText(54, 12, 172, 18, Qt.AlignmentFlag.AlignCenter, self.bubble_name[:18])
            p.setPen(QColor("#0f172a"))
            p.setFont(QFont("Microsoft YaHei", 9))
            p.drawText(
                52, 32, w - 104, 36,
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap,
                self.bubble_text,
            )

        # Layout: Host AI on far-left golden spot + all participating AI players across the round table arc
        entries: list[tuple[str, Character, str, bool, bool]] = []
        entries.append(("主持", self.host, self.host_state, True, self.host_speaking))
        for seat in sorted(self.cast):
            actor = self.cast[seat]
            alive = seat in self.alive_seats
            speaking = self.active_speaker_seat == seat
            state = "eliminated" if not alive else ("speaking" if speaking else self.seat_states.get(seat, "idle"))
            entries.append((f"{seat}号", actor, state, alive, speaking))

        count = len(entries)
        if count == 0:
            return
        usable_w = w - 70
        step = usable_w / max(1, count)
        for idx, (seat_tag, actor, state, alive, speaking) in enumerate(entries):
            cx = 35 + step * (idx + 0.5)
            is_host = idx == 0
            arc_lift = -10 if (0 < idx < count - 1) else 0
            bob = int(math.sin(self.phase + idx * 1.1) * (3.5 if alive else 0.0))
            size = 114 if speaking else (102 if is_host else 96)
            cy_top = 84 + arc_lift + bob - (8 if speaking else 0)

            # Spotlight halo for speaking or host
            accent = QColor("#f59e0b" if is_host else actor.accent)
            if speaking:
                p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 65))
                p.setPen(QPen(accent, 2.5))
                p.drawEllipse(QPointF(cx, cy_top + size * 0.56), size * 0.50, size * 0.50)

            pix = self.sprites.scaled(state, actor.key, size, size)
            if not pix.isNull():
                p.drawPixmap(int(cx - pix.width() / 2), int(cy_top), pix)

            # Name + live pose tag pill on the table rim
            pill_w = min(108, int(step - 6))
            pill_x = int(cx - pill_w / 2)
            pill_y = h - 78
            p.setBrush(QColor(15, 23, 42, 225) if not speaking else accent)
            p.setPen(QPen(accent, 1.5))
            p.drawRoundedRect(pill_x, pill_y, pill_w, 36, 9, 9)
            p.setPen(QColor("#ffffff"))
            p.setFont(QFont("Microsoft YaHei", 8, QFont.Weight.Bold))
            p.drawText(QRectF(pill_x + 2, pill_y + 2, pill_w - 4, 16), Qt.AlignmentFlag.AlignCenter, f"{seat_tag}·{actor.brand}")
            p.setPen(QColor("#fef08a") if speaking else QColor("#94a3b8" if not alive else "#bae6fd"))
            p.setFont(QFont("Microsoft YaHei", 7))
            pose_lbl = "正在主持" if (is_host and speaking) else ("主持人" if is_host else ("已出局" if not alive else STATES.get(state, state)))
            p.drawText(QRectF(pill_x + 2, pill_y + 18, pill_w - 4, 15), Qt.AlignmentFlag.AlignCenter, pose_lbl)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if self.drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self.drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event):
        self.drag_offset = None

    def mouseDoubleClickEvent(self, event):
        self.open_requested.emit()

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.addAction("◆ 打开狼人杀主舞台", self.open_requested.emit)
        menu.addAction("◎ 切回单鲸鱼娘桌宠", self.single_pet_requested.emit)
        menu.addSeparator()
        menu.addAction("退出桌宠", self.quit_requested.emit)
        menu.exec(event.globalPos())
