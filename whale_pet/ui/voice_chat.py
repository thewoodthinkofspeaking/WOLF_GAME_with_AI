"""Turn-taking for local streaming ASR, chat generation and loudspeaker TTS."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal


class VoiceChatController(QObject):
    """An explicitly enabled, half-duplex voice conversation.

    The owner sends ``utterance`` as text and calls ``reply_finished`` after
    generation and Speaker.say(). Microphone capture is stopped throughout
    generation and speech. A short cooldown lets loudspeaker sound decay.
    ``generation`` lets the owner discard speech for a stopped conversation.
    """

    changed = Signal(str)
    partial = Signal(str)
    utterance = Signal(str)
    error = Signal(str)

    def __init__(self, listener, speaker, can_listen, parent=None):
        super().__init__(parent)
        self.listener = listener
        self.speaker = speaker
        self.can_listen = can_listen
        self.enabled = False
        self.generation = 0
        self.state = "off"
        self._waiting = False
        self._options = None
        self._resume_generation = None
        self._resume = QTimer(self)
        self._resume.setSingleShot(True)
        self._resume.setInterval(650)
        self._resume.timeout.connect(self._listen)
        listener.ready.connect(self._ready)
        listener.partial.connect(self._partial)
        listener.utterance.connect(self._utterance)
        listener.error.connect(self._error)
        speaker.speaking.connect(self._speaking)

    def start(self, model_path: Path, *, silence_ms=1100, energy_threshold=450,
              max_utterance_s=30.0, endpoint_mode=None, vad_threshold=0.5,
              turn_threshold=0.5, min_pause_ms=400, turn_timeout_ms=3000,
              vad_model_path=None, turn_model_path=None):
        """Start a loop. Omitted endpoint options preserve legacy basic calls.

        The application explicitly passes its selected smart/basic mode. There
        is no automatic downgrade from smart when a model cannot be loaded.
        """
        self.stop()
        self.enabled = True
        options = {"silence_ms": silence_ms, "energy_threshold": energy_threshold,
                   "max_utterance_s": max_utterance_s}
        if endpoint_mode is not None:
            options.update(endpoint_mode=endpoint_mode, vad_threshold=vad_threshold,
                           turn_threshold=turn_threshold, min_pause_ms=min_pause_ms,
                           turn_timeout_ms=turn_timeout_ms, vad_model_path=vad_model_path,
                           turn_model_path=turn_model_path)
        self._options = (model_path, options)
        self._resume_generation = self.generation
        if self.speaker.active:
            self._set_state("speaking")
        else:
            self._listen()

    def stop(self):
        self.enabled = False
        self.generation += 1
        self._waiting = False
        self._resume_generation = None
        self._resume.stop()
        self.listener.stop()
        self.partial.emit("")
        self._set_state("off")

    def request_started(self):
        if self.enabled:
            self._resume.stop()
            self.listener.stop()
            self.partial.emit("")
            self._waiting = True
            self._set_state("thinking")

    def reply_finished(self):
        if not self.enabled:
            return
        self._waiting = False
        if self.speaker.active:
            self._set_state("speaking")
        else:
            self._cooldown()

    def _listen(self):
        if (not self.enabled or self._resume_generation != self.generation
                or self._waiting or self.speaker.active):
            return
        if not self.can_listen():
            self.stop()
            return
        if self.listener.active:
            return
        self._set_state("starting")
        model, options = self._options
        self.listener.start(model, **options)

    def _ready(self):
        if self.enabled and not self._waiting and self.listener.active:
            self._set_state("listening")

    def _partial(self, text):
        if (self.enabled and not self._waiting and self.listener.active
                and self.state in {"starting", "listening"}):
            self.partial.emit(text)

    def _utterance(self, text):
        if not self.enabled or self._waiting or self.state not in {"starting", "listening"}:
            return
        if not self.can_listen() or self.speaker.active:
            self.stop()
            return
        self.listener.stop()
        self.partial.emit("")
        text = text.strip()
        if not text:
            self._cooldown()
            return
        self._waiting = True
        self._set_state("thinking")
        self.utterance.emit(text)

    def _speaking(self, active):
        if not self.enabled:
            return
        if active:
            self._resume.stop()
            self.listener.stop()
            self.partial.emit("")
            self._set_state("speaking")
        elif not self._waiting:
            self._cooldown()

    def _cooldown(self):
        if self.enabled and not self._waiting:
            self._set_state("cooldown")
            self._resume_generation = self.generation
            self._resume.start()

    def _error(self, message):
        if self.enabled:
            self.stop()
            self.error.emit(message)

    def _set_state(self, state):
        if self.state != state:
            self.state = state
            self.changed.emit(state)
