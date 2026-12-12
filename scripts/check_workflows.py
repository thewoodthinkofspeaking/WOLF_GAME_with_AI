"""Exercise the real Qt workflow without network, microphone or camera access."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from whale_pet.config import Settings
from whale_pet.game.agents import fallback_action
from whale_pet.ui.main_window import MainWindow


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audio-sample", type=Path, help="可选16k单声道PCM WAV，只在本地识别")
    args = parser.parse_args()
    app = QApplication.instance() or QApplication([])
    for font_path in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/msyhbd.ttc"):
        if Path(font_path).exists():
            QFontDatabase.addApplicationFont(font_path)
    app.setFont(QFont("Microsoft YaHei", 10))
    window = MainWindow(Settings(demo_mode=True, voice_enabled=False))
    window.show()
    window.pet.show()

    def wait_until(predicate, timeout=15.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            if predicate():
                return
            QTest.qWait(15)
        raise AssertionError("工作流未在期限内完成")

    try:
        out = ROOT / "runtime" / "screenshots"
        out.mkdir(parents=True, exist_ok=True)
        window.input.setPlainText("你好，今天一起做个人机交互项目吧。")
        window.send_chat()
        wait_until(lambda: not window.busy)
        assert "本地演示" in window.transcript.toPlainText()
        assert len(window.history) == 2
        window.grab().save(str(out / "chat-demo.png"))

        window.attach_image(ROOT / "assets" / "states" / "idle.png")
        window.input.setPlainText("描述这张图。")
        window.send_chat()
        wait_until(lambda: not window.busy)
        assert "没有调用视觉模型" in window.transcript.toPlainText()
        assert "base64" not in str(window.history)

        if args.audio_sample:
            sample = ROOT / "runtime" / "qa-speech.wav"
            shutil.copy2(args.audio_sample.resolve(), sample)
            window._transcribe(str(sample))
            wait_until(lambda: not window.transcribing, 30.0)
            assert window.input.toPlainText().strip(), "本地语音识别未回填文字"
            print("ASR:", window.input.toPlainText())

        window.input.setPlainText("开一局狼人杀")
        window.send_chat()
        assert window.tabs.currentIndex() == 1
        panel = window.game
        panel.auto_check.setChecked(False)
        assert panel.game is not None
        steps = 0
        while panel.game.phase != "ended" and steps < 140:
            wait_until(lambda: not panel._busy and not panel._awaiting_speech)
            game = panel.game
            if game.is_human(game.current_actor):
                action = fallback_action(game.observe(1))
                if action["action"] == "speak":
                    panel.speech_input.setPlainText("我是1号，请结合公开记录判断，我会认真听大家的发言。")
                    window.game.grab().save(str(out / "werewolf-in-game.png"))
                else:
                    index = panel.target_combo.findData(action["target"])
                    assert index >= 0
                    panel.target_combo.setCurrentIndex(index)
                panel._submit_human()
            else:
                panel._advance(manual=True)
                wait_until(lambda: not panel._busy)
            steps += 1
        assert panel.game.phase == "ended", "教学局未完整结束"
        assert panel.game.winner in {"wolf", "villagers"}
        assert "revealed_roles" in panel.game.state
        window.grab().save(str(out / "game-ended.png"))
        window.tabs.setCurrentIndex(2)
        window.grab().save(str(out / "settings.png"))
        print(f"WORKFLOWS_OK: text, image, game intent, {steps} game actions, winner={panel.game.winner}")
    finally:
        window.close()
        wait_until(lambda: not window.jobs and not window.game._jobs)
        app.processEvents()


if __name__ == "__main__":
    main()
