"""Download the official 42 MB Chinese Vosk model. Never starts the desktop app."""
from __future__ import annotations

import argparse
from pathlib import Path, PurePosixPath
import shutil
import stat
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile

MODEL_NAME = "vosk-model-small-cn-0.22"
MODEL_URL = f"https://alphacephei.com/vosk/models/{MODEL_NAME}.zip"
MAX_DOWNLOAD_BYTES = 150 * 1024 * 1024
MAX_UNPACKED_BYTES = 300 * 1024 * 1024


def safe_extract(archive: Path, destination: Path) -> None:
    """Reject traversal, drive letters, symlinks and unexpected archive roots."""
    destination = destination.resolve()
    with zipfile.ZipFile(archive) as package:
        infos = package.infolist()
        if len(infos) > 2000 or sum(info.file_size for info in infos) > MAX_UNPACKED_BYTES:
            raise ValueError("模型压缩包异常，解压大小或文件数超出限制。")
        for info in infos:
            path = PurePosixPath(info.filename.replace("\\", "/"))
            mode = info.external_attr >> 16
            if path.is_absolute() or not path.parts or path.parts[0] != MODEL_NAME or ".." in path.parts or any(":" in part for part in path.parts) or stat.S_ISLNK(mode):
                raise ValueError("模型压缩包含有不安全路径，已停止解压。")
            target = (destination / Path(*path.parts)).resolve()
            if not target.is_relative_to(destination):
                raise ValueError("模型解压路径超出目标目录。")
        package.extractall(destination)


def download_model(models_dir: Path) -> Path:
    models_dir = models_dir.expanduser().resolve()
    models_dir.mkdir(parents=True, exist_ok=True)
    target = models_dir / MODEL_NAME
    if (target / "am" / "final.mdl").is_file() and (target / "conf" / "model.conf").is_file():
        print(f"模型已安装：{target}")
        return target
    if target.exists():
        raise ValueError(f"模型目录已存在但不完整，请先将其移走后重试：{target}")
    print("正在从 Vosk 官方网站下载中文小模型（约 42 MB，Apache 2.0）……")
    with tempfile.TemporaryDirectory(prefix="vosk-download-", dir=models_dir) as temp:
        stage = Path(temp)
        archive = stage / "model.zip"
        request = urllib.request.Request(MODEL_URL, headers={"User-Agent": "WhalePet/0.1 (local classroom project)"})
        with urllib.request.urlopen(request, timeout=60) as response, archive.open("wb") as output:
            if response.geturl().split(":", 1)[0] != "https":
                raise ValueError("模型下载发生了非 HTTPS 跳转，已停止。")
            downloaded = 0
            next_report = 5 * 1024 * 1024
            while chunk := response.read(256 * 1024):
                downloaded += len(chunk)
                if downloaded > MAX_DOWNLOAD_BYTES:
                    raise ValueError("模型下载超过预期大小，已停止。")
                output.write(chunk)
                if downloaded >= next_report:
                    print(f"已下载 {downloaded / 1024 / 1024:.0f} MB", flush=True)
                    next_report += 5 * 1024 * 1024
        safe_extract(archive, stage)
        unpacked = stage / MODEL_NAME
        if not (unpacked / "am" / "final.mdl").is_file() or not (unpacked / "conf" / "model.conf").is_file():
            raise ValueError("模型文件不完整，请检查网络后重新下载。")
        shutil.move(str(unpacked), str(target))
    print(f"中文语音模型已安装：{target}")
    print("现在可以返回桌宠使用麦克风；本脚本不会自动启动桌宠。")
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models-dir", type=Path, default=Path(__file__).resolve().parents[1] / "models", help="下载目录，默认项目 models 文件夹")
    args = parser.parse_args()
    try:
        download_model(args.models_dir)
        return 0
    except ValueError as error:
        print(f"安装未完成：{error}", file=sys.stderr)
        return 1
    except (urllib.error.URLError, TimeoutError, OSError, zipfile.BadZipFile):
        print("下载或安装失败。请检查网络、磁盘空间及模型目录权限后重试。", file=sys.stderr)
        print(f"也可从官方网站手动下载并解压：{MODEL_URL}", file=sys.stderr)
        print(f"解压后目录应为：{args.models_dir.resolve() / MODEL_NAME}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
