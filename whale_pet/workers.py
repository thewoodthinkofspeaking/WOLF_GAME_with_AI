"""Small, reusable background-job boundary for blocking I/O."""
from __future__ import annotations

from PySide6.QtCore import QObject, QRunnable, Signal, Slot


class JobSignals(QObject):
    result = Signal(object)
    error = Signal(str)
    finished = Signal()


class Job(QRunnable):
    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.signals = JobSignals()

    @Slot()
    def run(self):
        try:
            self.signals.result.emit(self.fn())
        except Exception as exc:
            # Provider exceptions are sanitized before reaching this boundary.
            self.signals.error.emit(str(exc) or type(exc).__name__)
        finally:
            self.signals.finished.emit()
