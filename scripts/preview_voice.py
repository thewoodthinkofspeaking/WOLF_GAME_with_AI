"""Generate three local audition MP3s; does not play audio or use DeepSeek."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from whale_pet.services.neural_tts import NeuralTTS, TTSUnavailable, VoiceOptions


PRESETS = {
    "sweet_playful": VoiceOptions(),
    "gentle": VoiceOptions(voice="zh-CN-XiaoxiaoNeural", rate="+4%", pitch="+16Hz"),
    "lively": VoiceOptions(rate="+15%", pitch="+38Hz"),
}
DEFAULT_TEXT = (
    "嘿嘿，我是大肥鱼！今天也要元气满满哦。"
    "你先忙你的，我就在旁边乖乖陪你……才不会偷偷捣乱呢！"
    "要不要一起开一局狼人杀呀？"
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "runtime" / "voice_samples")
    parser.add_argument("--text", default=DEFAULT_TEXT, help="所有预设使用相同的试听文本")
    args = parser.parse_args(argv)
    text = args.text.strip()
    if not text:
        parser.error("试听文本不能为空")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    samples = []
    try:
        for name, options in PRESETS.items():
            cached = NeuralTTS(options).synthesize(text, ROOT / "runtime" / "tts_cache")
            output = args.output_dir / f"{name}.mp3"
            shutil.copyfile(cached, output)
            samples.append({"preset": name, "file": output.name, "options": asdict(options)})
            print(f"已生成：{output.resolve()}")
    except TTSUnavailable as exc:
        print(str(exc), file=sys.stderr)
        return 1
    # Do not duplicate user-entered text in the manifest.
    manifest = {
        "provider": "Microsoft Edge online TTS via edge-tts",
        "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "text_length": len(text),
        "samples": samples,
    }
    manifest_path = args.output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"试听清单：{manifest_path.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
