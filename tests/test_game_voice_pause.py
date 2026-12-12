"""Audio-input exclusivity must not silently consume a Werewolf turn."""

from __future__ import annotations

from contextlib import contextmanager
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from whale_pet.config import Settings
from whale_pet.game import GameEngine, fallback_action
from whale_pet.ui.game_panel import GamePanel


ROLES = {1: "villager", 2: "wolf", 3: "seer", 4: "villager", 5: "villager", 6: "villager"}


class FakeSpeaker(QObject):
    speaking = Signal(bool)
    active = False

    def stop(self):
        self.active = False
        self.speaking.emit(False)


class DeferredPool:
    def __init__(self):
        self.jobs = []

    def start(self, job):
        self.jobs.append(job)


class GameVoicePauseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @contextmanager
    def panel(self, roles=None):
        speaker = FakeSpeaker()
        panel = GamePanel(Settings(), speaker)
        panel._pool = DeferredPool()
        panel.game = GameEngine()
        panel.game.start(roles or ROLES)
        panel._refresh()
        try:
            yield panel
        finally:
            panel.cleanup()
            panel.deleteLater()
            self.app.processEvents()

    def test_pause_retires_pending_ai_and_preserves_truth_and_auto_preference(self):
        with self.panel() as panel:
            game = panel.game
            before = game.state
            own_roles = [game.observe(seat)["role"] for seat in range(1, 7)]
            panel._advance(manual=True)
            self.assertTrue(panel._busy)
            old_job = panel._pool.jobs[-1]
            old_epoch = panel._epoch
            panel.set_input_paused(True)
            self.assertFalse(panel._busy)
            self.assertGreater(panel._epoch, old_epoch)
            self.assertTrue(panel.auto_check.isChecked())
            self.assertFalse(panel._next_timer.isActive())
            self.assertFalse(panel.next_button.isEnabled())
            self.assertEqual(game.state, before)
            self.assertEqual([game.observe(seat)["role"] for seat in range(1, 7)], own_roles)
            action = fallback_action(game.observe(2))
            old_job.signals.result.emit(action)
            old_job.signals.error.emit("迟到错误")
            old_job.signals.finished.emit()
            self.app.processEvents()
            self.assertEqual(game.state, before)
            self.assertEqual(game.current_actor, 2)
            self.assertIn("暂停", panel.status_label.text())

    def test_paused_manual_next_schedule_and_direct_callback_cannot_advance(self):
        with self.panel() as panel:
            panel.set_input_paused(True)
            game = panel.game
            before = game.state
            panel._advance(manual=True)
            panel._schedule(0)
            panel.auto_check.setChecked(False)
            panel.auto_check.setChecked(True)
            self.assertFalse(panel._next_timer.isActive())
            self.assertEqual(panel._pool.jobs, [])
            panel._ai_ready(panel._epoch, game, 2, fallback_action(game.observe(2)))
            self.assertEqual(game.state, before)
            self.assertEqual(game.current_actor, 2)

    def test_pause_blocks_human_submission_even_when_called_directly(self):
        human_wolf = dict(ROLES)
        human_wolf[1], human_wolf[2] = human_wolf[2], human_wolf[1]
        with self.panel(human_wolf) as panel:
            self.assertEqual(panel.game.current_actor, 1)
            before = panel.game.state
            panel.set_input_paused(True)
            self.assertFalse(panel.submit_button.isEnabled())
            self.assertFalse(panel.input_box.isEnabled())
            panel._submit_human()
            self.assertEqual(panel.game.state, before)
            self.assertEqual(panel.game.current_actor, 1)
            panel.set_input_paused(False)
            self.assertTrue(panel.submit_button.isEnabled())
            panel._submit_human()
            self.assertEqual(panel.game.current_actor, 3)

    def test_resume_retries_current_actor_and_old_result_stays_stale(self):
        with self.panel() as panel:
            panel._advance(manual=True)
            old_epoch = panel._epoch
            old_job = panel._pool.jobs[-1]
            game = panel.game
            action = fallback_action(game.observe(2))
            panel.set_input_paused(True)
            panel.set_input_paused(False)
            self.assertTrue(panel.auto_check.isChecked())
            self.assertTrue(panel._next_timer.isActive())
            panel._next_timer.stop()
            panel._advance(manual=True)
            self.assertEqual(len(panel._pool.jobs), 2)
            self.assertTrue(panel._busy)
            old_job.signals.result.emit(action)
            self.app.processEvents()
            self.assertTrue(panel._busy, "旧结果不能解除新回合的忙碌状态")
            self.assertEqual(game.current_actor, 2)
            self.assertGreater(panel._epoch, old_epoch)
            new_job = panel._pool.jobs[-1]
            new_job.signals.result.emit(action)
            self.app.processEvents()
            self.assertFalse(panel._busy)
            self.assertEqual(game.current_actor, 3)

    def test_resume_preserves_manual_auto_preference(self):
        with self.panel() as panel:
            panel.auto_check.setChecked(False)
            panel.set_input_paused(True)
            panel.set_input_paused(False)
            self.assertFalse(panel.auto_check.isChecked())
            self.assertFalse(panel._next_timer.isActive())
            self.assertTrue(panel.next_button.isEnabled())


if __name__ == "__main__":
    unittest.main()
