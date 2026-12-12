"""Create a source+sprites archive, excluding keys, caches and local environments."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]
EXCLUDE_DIRS = {".venv", ".git", ".idea", "__pycache__", "runtime", ".backend-qa", "dist", "build"}
EXCLUDE_FILES = {"config.local.json", ".env"}


def package(destination: Path, include_model: bool = False, include_turn_models: bool = False) -> int:
    destination = Path(os.path.abspath(destination))
    destination.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(ROOT.rglob("*")):
            relative = path.relative_to(ROOT)
            if not path.is_file() or path.resolve() == destination:
                continue
            if any(part in EXCLUDE_DIRS for part in relative.parts):
                continue
            if relative.name in EXCLUDE_FILES or relative.name.endswith((".pyc", ".zip")):
                continue
            if not include_model and "models" in relative.parts:
                if not include_turn_models or relative.as_posix() not in {
                    "models/silero-vad/silero_vad.onnx", "models/smart-turn/smart-turn-v3.2-cpu.onnx"
                }:
                    continue
            archive.write(path, Path("deepseek_pet") / relative)
            count += 1
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--include-model", action="store_true")
    parser.add_argument("--include-turn-models", action="store_true", help="附带两份小型CPU判停模型，不包含Vosk")
    args = parser.parse_args()
    count = package(args.output, args.include_model, args.include_turn_models)
    print(f"打包完成：{args.output.resolve()}（{count} 个文件；不含 Key、聊天记录或 Python 环境）")


if __name__ == "__main__":
    main()
