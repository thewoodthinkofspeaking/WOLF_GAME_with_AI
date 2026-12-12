"""Install two pinned CPU models; never record audio or install Pipecat itself."""
from __future__ import annotations

import argparse
import base64
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024


def verified(data: bytes, entry: dict) -> bool:
    return (len(data) == entry.get("bytes", len(data))
            and hashlib.sha256(data).hexdigest() == entry["sha256"])


def _download(client, url: str) -> bytes:
    content = bytearray()
    with client.stream("GET", url) as response:
        response.raise_for_status()
        for chunk in response.iter_bytes():
            content.extend(chunk)
            if len(content) > MAX_DOWNLOAD_BYTES:
                raise ValueError("下载超出预期大小")
    return bytes(content)


def install_models(destination_root: Path, *, check=False, wheel_only=False) -> int:
    manifest = json.loads((ROOT / "assets" / "voice_models.json").read_text(encoding="utf-8"))
    pending = []
    for entry in manifest["models"]:
        path = destination_root / entry["path"]
        if path.is_file() and verified(path.read_bytes(), entry):
            print(f"已校验：{entry['name']}")
        else:
            pending.append(entry)
    if check:
        for entry in pending:
            print(f"缺失或校验失败：{entry['name']}")
        return 1 if pending else 0
    if not pending:
        return 0
    import httpx

    # Respect ordinary proxy/certificate settings; never disable TLS validation.
    with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(30.0, connect=5.0)) as client:
        for entry in pending:
            data = None
            if not wheel_only:
                try:
                    candidate = _download(client, entry["url"])
                    if verified(candidate, entry):
                        data = candidate
                except (httpx.HTTPError, ValueError):
                    pass
            if data is None and entry.get("github_blob"):
                try:
                    blob = json.loads(_download(client, entry["github_blob"]))
                    candidate = base64.b64decode(blob["content"], validate=False)
                    if verified(candidate, entry):
                        data = candidate
                except (httpx.HTTPError, ValueError, KeyError):
                    pass
            if data is None and entry.get("wheel_member"):
                fallback = manifest["wheel_fallback"]
                for url in fallback["urls"]:
                    try:
                        wheel = _download(client, url)
                        if not verified(wheel, fallback):
                            continue
                        # Read one named member, never extract archive paths.
                        with zipfile.ZipFile(BytesIO(wheel)) as archive:
                            info = archive.getinfo(entry["wheel_member"])
                            if info.file_size != entry["bytes"]:
                                continue
                            candidate = archive.read(info)
                        if verified(candidate, entry):
                            data = candidate
                            break
                    except (httpx.HTTPError, ValueError, KeyError, zipfile.BadZipFile):
                        pass
            if data is None:
                print(f"未能下载并校验 {entry['name']}，请检查网络后重试。", file=sys.stderr)
                return 1
            path = destination_root / entry["path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(path.name + ".download")
            try:
                temporary.write_bytes(data)
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
            print(f"下载并校验完成：{entry['name']}（{len(data):,} 字节）")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只校验本地文件，不联网")
    parser.add_argument("--wheel", action="store_true", help="Smart Turn 从固定官方发布包获取，无需安装该框架")
    parser.add_argument("--output-root", type=Path, default=ROOT, help="模型安装根目录")
    args = parser.parse_args(argv)
    try:
        return install_models(args.output_root, check=args.check, wheel_only=args.wheel)
    except (OSError, ValueError, ImportError):
        print("模型准备失败，请检查依赖、磁盘空间和目录权限。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
