"""PyCharm run target: python main.py [--demo] [--smoke-test]."""
from __future__ import annotations

import argparse
import os
import sys


def main():
    parser = argparse.ArgumentParser(description="鲸鱼娘多模态桌宠")
    parser.add_argument("--demo", action="store_true", help="不调用对话 API，使用示例回复；配音方式另行设置")
    parser.add_argument("--smoke-test", action="store_true", help="自动导出界面截图并退出，不录音或调用API")
    args = parser.parse_args()
    if args.smoke_test:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        print("请先在当前 Python 环境中安装依赖：python -m pip install -r requirements.txt")
        return 1
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QFont, QFontDatabase
    from whale_pet.config import ROOT, Settings
    from whale_pet.ui.main_window import MainWindow

    app = QApplication(sys.argv[:1])
    # The offscreen Qt plugin does not discover Windows fonts on its own.
    # Load installed fonts for the same Chinese rendering in UI and screenshots.
    for font_file in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/seguiemj.ttf"):
        if os.path.exists(font_file):
            QFontDatabase.addApplicationFont(font_file)
    app.setFont(QFont("Microsoft YaHei", 10))
    app.setApplicationName("鲸鱼娘桌宠")
    app.setOrganizationName("HCI Classroom")
    settings = Settings.load()
    if args.demo or args.smoke_test:
        settings.demo_mode = True
    window = MainWindow(settings)
    window.show()
    window.pet.show()
    if args.smoke_test:
        from whale_pet.game.rule_guide import RULE_SLIDES

        out = ROOT / "runtime" / "screenshots"
        out.mkdir(parents=True, exist_ok=True)

        def capture():
            window.grab().save(str(out / "companion.png"))
            window.pet.grab().save(str(out / "desktop-pet.png"))
            window.tabs.setCurrentIndex(1)
            window.grab().save(str(out / "werewolf.png"))
            window.tabs.setCurrentIndex(window.stage_index)
            window.grab().save(str(out / "reaction-stage.png"))
            window.tabs.setCurrentIndex(window.rule_guide_index)
            capture_rule(0)

        def capture_rule(index):
            window.rule_guide.go_to(index, speak=False)
            window.rule_guide.anim_stage.t = 1.9

            def save():
                picture = window.grab()
                picture.save(str(out / f"rule-{index + 1:02}.png"))
                if index == 0:
                    picture.save(str(out / "rule-guide.png"))
                if index + 1 < len(RULE_SLIDES):
                    capture_rule(index + 1)
                else:
                    capture_table()

            QTimer.singleShot(60, save)

        def capture_table():
            from whale_pet.game.cast import draw_host_and_cast
            from whale_pet.ui.role_dialogs import RoleCardDialog
            host, drawn = draw_host_and_cast(5)
            cast_map = dict(zip(range(2, 7), drawn))
            window.round_table_pet.sync_table(
                host=host,
                cast=cast_map,
                seat_states={2: "skeptical", 3: "speaking", 4: "nervous", 5: "happy", 6: "listening"},
                alive_seats={1, 2, 3, 4, 5, 6},
                speaking_seat=3,
                bubble_name=f"3号·{cast_map[3].name}",
                bubble_text=cast_map[3].sample_line,
                bubble_accent=cast_map[3].accent,
            )
            window.round_table_pet.show()
            app.processEvents()
            window.round_table_pet.grab().save(str(out / "round-table-pet.png"))
            role_dlg = RoleCardDialog(1, "seer", host=host, parent=window)
            role_dlg.show()
            app.processEvents()
            role_dlg.grab().save(str(out / "role-card-popup.png"))
            role_dlg.close()
            window.close()
            app.quit()
        QTimer.singleShot(1600, capture)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
