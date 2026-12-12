"""Speaker lifecycle regressions without network, microphone, or real playback."""
from __future__ import annotations

import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QObject, QLocale, QTimer, Signal
from PySide6.QtMultimedia import QMediaPlayer as RealMediaPlayer
from PySide6.QtTextToSpeech import QTextToSpeech as RealTextToSpeech
from PySide6.QtWidgets import QApplication

from whale_pet.config import Settings
from whale_pet.services.audio import Speaker


class FakeVoice:
    def name(self):
        return "备用中文声音"

    def locale(self):
        return QLocale("zh_CN")


class FakeSystemTTS(QObject):
    State = RealTextToSpeech.State
    stateChanged = Signal(object)
    errorOccurred = Signal(object, str)
    instances = []
    auto_start = True

    def __init__(self, parent=None):
        super().__init__(parent)
        self.available = [FakeVoice()]
        self.spoken = []
        self.stop_count = 0
        self.deleted = False
        self.current_state = self.State.Ready
        type(self).instances.append(self)

    def availableVoices(self):
        return self.available

    def setVoice(self, voice):
        self.voice = voice

    def setRate(self, rate):
        self.rate = rate

    def setVolume(self, volume):
        self.volume = volume

    def state(self):
        return self.current_state

    def set_state(self, state):
        self.current_state = state
        self.stateChanged.emit(state)

    def say(self, text):
        self.spoken.append(text)
        if self.auto_start:
            self.set_state(self.State.Speaking)

    def stop(self):
        self.stop_count += 1
        self.set_state(self.State.Ready)

    def deleteLater(self):
        # Keep stale events injectable until the owning Speaker is destroyed.
        self.deleted = True


class FakeMediaPlayer(QObject):
    MediaStatus = RealMediaPlayer.MediaStatus
    PlaybackState = RealMediaPlayer.PlaybackState
    mediaStatusChanged = Signal(object)
    playbackStateChanged = Signal(object)
    errorOccurred = Signal(object, str)
    instances = []
    fail_on_source = False
    auto_start = True

    def __init__(self, parent=None):
        super().__init__(parent)
        self.play_count = 0
        self.stop_count = 0
        self.deleted = False
        type(self).instances.append(self)

    def setAudioOutput(self, output):
        self.output = output

    def setSource(self, source):
        self.source = source
        if self.fail_on_source:
            self.errorOccurred.emit(1, "mock error")

    def play(self):
        self.play_count += 1
        if self.auto_start:
            self.playbackStateChanged.emit(self.PlaybackState.PlayingState)

    def stop(self):
        self.stop_count += 1
        self.playbackStateChanged.emit(self.PlaybackState.StoppedState)

    def deleteLater(self):
        self.deleted = True


class FakeAudioOutput(QObject):
    def setVolume(self, volume):
        self.volume = volume


class FakePool:
    def __init__(self):
        self.jobs = []

    def start(self, job):
        # A test decides when the result/error arrives. fn is never executed.
        self.jobs.append(job)


class SpeakerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        FakeSystemTTS.instances = []
        FakeSystemTTS.auto_start = True
        FakeMediaPlayer.instances = []
        FakeMediaPlayer.fail_on_source = False
        FakeMediaPlayer.auto_start = True
        for name, replacement in (("QTextToSpeech", FakeSystemTTS),
                                  ("QMediaPlayer", FakeMediaPlayer),
                                  ("QAudioOutput", FakeAudioOutput)):
            patcher = patch("whale_pet.services.audio." + name, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.settings = Settings(voice_enabled=True)
        self.settings.tts_backend = "edge"
        self.speaker = Speaker(self.settings)
        self.pool = FakePool()
        self.speaker._pool = self.pool
        self.states, self.errors = [], []
        self.speaker.speaking.connect(self.states.append)
        self.speaker.error.connect(self.errors.append)
        self.addCleanup(self.cleanup_speaker)

    def cleanup_speaker(self):
        self.speaker.stop()
        self.speaker.deleteLater()
        self.app.processEvents()

    def ready(self, job=None):
        job = job or self.pool.jobs[-1]
        job.signals.result.emit(Path("mock-cached-speech.mp3"))
        self.app.processEvents()

    def fail(self, job=None):
        job = job or self.pool.jobs[-1]
        job.signals.error.emit("模拟网络故障")
        self.app.processEvents()

    def test_pending_is_immediately_active_and_qt_event_loop_keeps_running(self):
        self.assertTrue(self.speaker.say("你好"))
        self.assertTrue(self.speaker.active)
        self.assertEqual(self.speaker._mode, "synthesizing")
        self.assertEqual(self.states, [True])
        fired = []
        QTimer.singleShot(0, lambda: fired.append(True))
        self.app.processEvents()
        self.assertEqual(fired, [True])
        self.assertTrue(self.speaker.active)
        self.assertEqual(FakeMediaPlayer.instances, [])

    def test_disabled_or_blank_input_does_not_start_a_job(self):
        self.assertFalse(self.speaker.say("  "))
        self.settings.voice_enabled = False
        self.assertFalse(self.speaker.say("你好"))
        self.assertEqual(self.pool.jobs, [])
        self.assertFalse(self.speaker.active)

    def test_stop_cancels_pending_and_late_success_or_error_cannot_restart_it(self):
        self.speaker.say("旧句")
        old, cancel = self.pool.jobs[-1], self.speaker._cancel_event
        self.speaker.stop()
        self.assertTrue(cancel.is_set())
        self.ready(old)
        self.fail(old)
        self.assertFalse(self.speaker.active)
        self.assertEqual(self.states, [True, False])
        self.assertEqual(self.errors, [])
        self.assertEqual(FakeMediaPlayer.instances, [])
        self.assertEqual(len(FakeSystemTTS.instances), 1, "只能存在用于枚举的空闲系统引擎")

    def test_new_request_ignores_old_job_success_and_failure(self):
        self.speaker.say("A")
        old, cancel = self.pool.jobs[-1], self.speaker._cancel_event
        self.speaker.say("B")
        self.assertTrue(cancel.is_set())
        self.ready(old)
        self.fail(old)
        self.assertTrue(self.speaker.active)
        self.assertEqual(self.speaker._mode, "synthesizing")
        self.assertEqual(self.errors, [])
        self.assertEqual(FakeMediaPlayer.instances, [])
        self.ready()
        self.assertEqual(len(FakeMediaPlayer.instances), 1)
        self.assertTrue(self.speaker.active)

    def test_stale_player_events_cannot_end_new_playback_or_trigger_fallback(self):
        self.speaker.say("A")
        self.ready()
        old = self.speaker._player
        self.speaker.say("B")
        self.ready()
        current = self.speaker._player
        old.mediaStatusChanged.emit(old.MediaStatus.EndOfMedia)
        old.mediaStatusChanged.emit(old.MediaStatus.InvalidMedia)
        old.errorOccurred.emit(1, "迟到错误")
        old.playbackStateChanged.emit(old.PlaybackState.StoppedState)
        self.assertIs(self.speaker._player, current)
        self.assertTrue(self.speaker.active)
        self.assertEqual(self.speaker._mode, "edge_playing")
        self.assertEqual(self.errors, [])
        self.assertEqual(len(FakeSystemTTS.instances), 1)

    def test_stale_native_events_cannot_end_new_native_utterance(self):
        self.settings.tts_backend = "system"
        self.speaker.say("A")
        old = self.speaker._system_tts
        self.speaker.say("B")
        current = self.speaker._system_tts
        self.assertIsNot(old, current)
        old.set_state(old.State.Ready)
        old.set_state(old.State.Error)
        old.errorOccurred.emit(1, "迟到错误")
        self.assertIs(self.speaker._system_tts, current)
        self.assertTrue(self.speaker.active)
        self.assertEqual(self.errors, [])
        current.set_state(current.State.Ready)
        self.assertFalse(self.speaker.active)

    def test_network_fallback_happens_once_without_inactive_gap(self):
        self.speaker.say("原始回应")
        job = self.pool.jobs[-1]
        self.fail(job)
        native = self.speaker._system_tts
        self.assertEqual(native.spoken, ["原始回应"])
        self.assertEqual(self.states, [True])
        self.assertTrue(self.speaker.active)
        self.fail(job)
        self.ready(job)
        self.assertIs(self.speaker._system_tts, native)
        self.assertEqual(len(FakeSystemTTS.instances), 2)
        self.assertEqual(len(self.errors), 1)
        native.set_state(native.State.Ready)
        self.assertEqual(self.states, [True, False])

    def test_synchronous_player_error_does_not_play_after_native_fallback(self):
        FakeMediaPlayer.fail_on_source = True
        self.speaker.say("播放失败回退")
        self.ready()
        player = FakeMediaPlayer.instances[-1]
        self.assertEqual(player.play_count, 0)
        self.assertTrue(player.deleted)
        self.assertEqual(self.speaker._mode, "system")
        self.assertEqual(self.states, [True])
        self.assertEqual(self.speaker._system_tts.spoken, ["播放失败回退"])
        player.errorOccurred.emit(1, "重复错误")
        self.assertEqual(len(self.errors), 1)

    def test_missing_native_voice_releases_pending_state_on_failure(self):
        self.speaker.tts.available = []
        self.speaker.say("你好")
        self.fail()
        self.assertFalse(self.speaker.active)
        self.assertEqual(self.states, [True, False])
        self.assertIsNone(self.speaker._system_tts)
        self.assertEqual(len(self.errors), 1)
        self.assertIn("没有可用", self.errors[0])

    def test_end_of_media_releases_state_and_disposes_player(self):
        self.speaker.say("你好")
        self.ready()
        player = self.speaker._player
        self.assertEqual(player.play_count, 1)
        player.mediaStatusChanged.emit(player.MediaStatus.EndOfMedia)
        self.assertFalse(self.speaker.active)
        self.assertTrue(player.deleted)
        self.assertIsNone(self.speaker._player)
        self.assertEqual(self.states, [True, False])
        player.mediaStatusChanged.emit(player.MediaStatus.EndOfMedia)
        self.assertEqual(self.states, [True, False])

    def test_configure_retires_pending_synthesis_and_keeps_voice_interface(self):
        self.assertEqual(self.speaker.voices(), [("备用中文声音", "zh_CN")])
        self.speaker.say("旧设置")
        job, cancel = self.pool.jobs[-1], self.speaker._cancel_event
        self.speaker.configure()
        self.assertTrue(cancel.is_set())
        self.assertFalse(self.speaker.active)
        self.ready(job)
        self.fail(job)
        self.assertFalse(self.speaker.active)
        self.assertEqual(FakeMediaPlayer.instances, [])

    def test_native_ready_before_playback_start_does_not_finish_early(self):
        self.settings.tts_backend = "system"
        FakeSystemTTS.auto_start = False
        self.speaker.say("等设备启动")
        native = self.speaker._system_tts
        native.set_state(native.State.Ready)
        self.assertTrue(self.speaker.active)
        self.assertEqual(self.states, [True])
        native.set_state(native.State.Speaking)
        native.set_state(native.State.Ready)
        self.assertFalse(self.speaker.active)

    def test_media_start_timeout_falls_back_once_and_native_timeout_finishes(self):
        FakeMediaPlayer.auto_start = False
        FakeSystemTTS.auto_start = False
        self.speaker.say("启动超时")
        self.ready()
        self.speaker._start_timeout()
        self.assertEqual(self.speaker._mode, "system")
        self.assertEqual(self.states, [True])
        self.speaker._start_timeout()
        self.assertFalse(self.speaker.active)
        self.assertEqual(self.states, [True, False])
        self.assertIn("没有开始播放", self.errors[-1])

    def test_game_does_not_advance_when_synthesis_exceeds_start_grace(self):
        from whale_pet.ui.game_panel import GamePanel

        panel = GamePanel(self.settings, self.speaker)
        try:
            self.speaker.say("这一席还在合成")
            panel._awaiting_speech = True
            panel._speech_started = time.monotonic() - 0.6
            with patch.object(panel, "_schedule") as schedule:
                panel._check_speech()
                self.assertTrue(panel._awaiting_speech)
                schedule.assert_not_called()
                self.ready()
                panel._check_speech()
                self.assertTrue(panel._awaiting_speech)
                schedule.assert_not_called()
                player = self.speaker._player
                player.mediaStatusChanged.emit(player.MediaStatus.EndOfMedia)
                self.assertFalse(panel._awaiting_speech)
                schedule.assert_called_once()
        finally:
            panel.cleanup()
            panel.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
