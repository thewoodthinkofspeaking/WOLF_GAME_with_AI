"""Optional Edge neural speech synthesis for background workers.

Only completed MP3 files are cached. File names contain a SHA-256 digest;
neither text nor provider errors are written to a metadata file.
"""
from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import threading


UNAVAILABLE_MESSAGE = "联网语音合成暂不可用，将尝试本地系统声音。"
CANCELLED_MESSAGE = "语音合成已取消。"
_CACHE_COMMIT_LOCK = threading.Lock()


class TTSUnavailable(RuntimeError):
    """An unavailable dependency, connection, output file, or synthesis service."""

    def __init__(self):
        super().__init__(UNAVAILABLE_MESSAGE)


class TTSCancelled(RuntimeError):
    """The caller stopped or superseded this speech request."""

    def __init__(self):
        super().__init__(CANCELLED_MESSAGE)


@dataclass(frozen=True)
class VoiceOptions:
    voice: str = "zh-CN-XiaoyiNeural"
    rate: str = "+10%"
    pitch: str = "+28Hz"
    volume: str = "+0%"
    timeout: float = 20.0


class NeuralTTS:
    """Synchronous worker boundary; never invoke synthesize on the Qt UI thread."""

    def __init__(self, options: VoiceOptions):
        self.options = options

    @staticmethod
    def _check_cancelled(cancelled: threading.Event | None) -> None:
        if cancelled is not None and cancelled.is_set():
            raise TTSCancelled()

    def _cache_name(self, text: str) -> str:
        payload = json.dumps(
            [self.options.voice, self.options.rate, self.options.pitch, self.options.volume, text],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(payload).hexdigest() + ".mp3"

    @staticmethod
    def _complete(path: Path) -> bool:
        try:
            return path.is_file() and path.stat().st_size > 0
        except OSError:
            return False

    async def _download(self, text: str, destination: Path, cancelled: threading.Event | None) -> None:
        # Lazy import keeps system speech and offline tests usable without this extra.
        import edge_tts

        communicate = edge_tts.Communicate(
            text,
            voice=self.options.voice,
            rate=self.options.rate,
            pitch=self.options.pitch,
            volume=self.options.volume,
            connect_timeout=5,
            receive_timeout=10,
        )
        task = asyncio.create_task(communicate.save(str(destination)))

        async def wait_for_completion():
            while not task.done():
                self._check_cancelled(cancelled)
                await asyncio.wait({task}, timeout=0.1)
            self._check_cancelled(cancelled)
            await task

        try:
            # wait_for also supports the project's Python 3.10 minimum.
            await asyncio.wait_for(wait_for_completion(), timeout=self.options.timeout)
        finally:
            if not task.done():
                task.cancel()
            # Consume errors/cancellation and finish closing the network session.
            with suppress(asyncio.CancelledError, Exception):
                await task

    def synthesize(
        self,
        text: str,
        output_dir: Path,
        cancelled: threading.Event | None = None,
    ) -> Path:
        """Return a complete cached MP3, or raise a sanitized public exception.

        Cancellation is checked even on a cache hit, every 100 ms during network
        work, and immediately before publishing the complete temporary file.
        The playback owner must also discard an already completed old request.
        """
        temporary: Path | None = None
        try:
            self._check_cancelled(cancelled)
            if not isinstance(text, str) or not text.strip():
                raise TTSUnavailable()
            text = text.strip()
            timeout = self.options.timeout
            if not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
                raise TTSUnavailable()
            output_dir = Path(output_dir)
            output_dir.mkdir(parents=True, exist_ok=True)
            target = output_dir / self._cache_name(text)
            if self._complete(target):
                self._check_cancelled(cancelled)
                return target
            self._check_cancelled(cancelled)
            # A unique file in the same directory permits atomic replacement and
            # prevents concurrent syntheses from writing each other's downloads.
            fd, name = tempfile.mkstemp(prefix=".tts-", suffix=".part", dir=output_dir)
            os.close(fd)
            temporary = Path(name)
            asyncio.run(self._download(text, temporary, cancelled))
            self._check_cancelled(cancelled)
            if not temporary.is_file() or temporary.stat().st_size == 0:
                raise TTSUnavailable()
            # A stopped request and its replacement may finish together. Reuse
            # the first complete cache instead of replacing an MP3 now playing.
            with _CACHE_COMMIT_LOCK:
                self._check_cancelled(cancelled)
                if not self._complete(target):
                    try:
                        os.replace(temporary, target)
                        temporary = None
                    except OSError:
                        # Another application process may have published the
                        # same cache while this process held its own lock.
                        if not self._complete(target):
                            raise
            self._check_cancelled(cancelled)
            return target
        except TTSCancelled:
            raise
        except Exception:
            # Provider errors may contain URLs or submitted text. Never expose them.
            self._check_cancelled(cancelled)
            raise TTSUnavailable() from None
        finally:
            if temporary is not None:
                with suppress(OSError):
                    temporary.unlink(missing_ok=True)
