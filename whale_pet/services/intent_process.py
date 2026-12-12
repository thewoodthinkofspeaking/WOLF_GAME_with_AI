"""Keep MindSpore / CUDA inference on a dedicated Python subprocess main thread."""
from __future__ import annotations

import json
import os
from queue import Empty, Queue
import subprocess
import sys
import threading

from whale_pet.config import ROOT
from .fast_track import MindSporeIntent, Reaction


class IntentProcess:
    def __init__(self):
        self.backend = "MindSpore / CUDA · 等待首次推理"
        self._process = None
        self._messages = None
        self._closed = False
        self._lock = threading.Lock()

    @staticmethod
    def _read(process, messages):
        with process.stdout:
            for line in process.stdout:
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict) and ("reaction" in message or "error" in message):
                    messages.put(message)
        messages.put(None)
        process.wait()
        process.stdin.close()

    def _connection(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("感知计算已关闭。")
            cold = self._process is None or self._process.poll() is not None
            if cold:
                flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                self._process = subprocess.Popen(
                    [sys.executable, "-u", "-m", "whale_pet.services.intent_process"],
                    cwd=ROOT,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=flags,
                )
                self._messages = Queue()
                threading.Thread(
                    target=self._read,
                    args=(self._process, self._messages),
                    name="intent-process-output",
                    daemon=True,
                ).start()
            return self._process, self._messages, cold

    def _retire(self, process):
        with self._lock:
            if self._process is process:
                self._process = self._messages = None
        if process is not None and process.poll() is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass

    def classify(self, features, mask=(1, 1, 1, 1, 1)):
        process, messages, cold = self._connection()
        request = {"features": [float(value) for value in features], "mask": [float(value) for value in mask]}
        try:
            process.stdin.write(json.dumps(request) + "\n")
            process.stdin.flush()
            response = messages.get(timeout=35 if cold else 5)
            if response is None:
                raise RuntimeError("感知计算进程已退出。")
            if "error" in response:
                raise RuntimeError(response["error"])
        except (OSError, Empty, RuntimeError) as exc:
            self._retire(process)
            if isinstance(exc, Empty):
                raise RuntimeError("感知计算超时，请重新选择样例或开启现场感知。") from None
            raise
        result = response["reaction"]
        self.backend = result["backend"]
        result["scores"] = tuple(result["scores"])
        return Reaction(**result)

    def close(self):
        with self._lock:
            self._closed = True
            process = self._process
        self._retire(process)


def _serve():
    from dataclasses import asdict

    model = None
    sys.stdout.reconfigure(encoding="utf-8")
    for line in sys.stdin:
        try:
            request = json.loads(line)
            if model is None:
                model = MindSporeIntent()
            response = {"reaction": asdict(model.classify(request["features"], request["mask"]))}
        except Exception as exc:
            response = {"error": str(exc) or type(exc).__name__}
        print(json.dumps(response), flush=True)


if __name__ == "__main__":
    _serve()
