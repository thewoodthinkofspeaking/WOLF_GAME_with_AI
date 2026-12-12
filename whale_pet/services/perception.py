"""Extension contract for later face/gesture perception plugins.

No expression recognition or gesture inference is claimed by this placeholder.
Future plugins should report observable signals, not certainty about emotions.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class PerceptionEvent:
    kind: str
    label: str
    confidence: float
    source: str


@runtime_checkable
class PerceptionPlugin(Protocol):
    def analyze(self, image_path: Path) -> list[PerceptionEvent]:
        ...


class NoopPerceptionPlugin:
    """Explicitly disabled perception; useful until a real plugin is installed."""

    def analyze(self, image_path: Path) -> list[PerceptionEvent]:
        return []
