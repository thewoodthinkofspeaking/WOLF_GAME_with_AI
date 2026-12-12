"""Convert generated chibi portraits into 512x512 RGBA 8-state sprite sets."""
from __future__ import annotations

from collections import deque
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter


ROOT = Path(__file__).resolve().parents[1]
ARTIFACT_DIR = Path(r"C:\Users\86178\.gemini\antigravity\brain\7e2befcf-aaaa-4d0d-a056-ee0fdf341bfc")

SOURCES = {
    "glm": ARTIFACT_DIR / "glm_base_1796901591557.jpg",
    "kimi": ARTIFACT_DIR / "kimi_base_1796901309214.jpg",
    "grok": ARTIFACT_DIR / "grok_base_1796901344235.jpg",
    "doubao": ARTIFACT_DIR / "doubao_base_1796901384278.jpg",
    "host": ARTIFACT_DIR / "host_base_1796901401221.jpg",
}


def remove_white_background(img: Image.Image) -> Image.Image:
    """Flood-fill remove exterior near-white background while preserving interior whites."""
    rgba = img.convert("RGBA")
    arr = np.array(rgba, dtype=np.uint8)
    h, w, _ = arr.shape
    r, g, b = arr[:, :, 0].astype(np.int16), arr[:, :, 1].astype(np.int16), arr[:, :, 2].astype(np.int16)
    lum = (r + g + b) / 3.0
    chroma = np.maximum(np.maximum(r, g), b) - np.minimum(np.minimum(r, g), b)
    is_bg_candidate = (lum > 236) & (chroma < 22)

    visited = np.zeros((h, w), dtype=bool)
    queue: deque[tuple[int, int]] = deque()
    for x in range(w):
        for y in (0, h - 1):
            if is_bg_candidate[y, x] and not visited[y, x]:
                visited[y, x] = True
                queue.append((y, x))
    for y in range(h):
        for x in (0, w - 1):
            if is_bg_candidate[y, x] and not visited[y, x]:
                visited[y, x] = True
                queue.append((y, x))

    while queue:
        cy, cx = queue.popleft()
        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
            if 0 <= ny < h and 0 <= nx < w and not visited[ny, nx] and is_bg_candidate[ny, nx]:
                visited[ny, nx] = True
                queue.append((ny, nx))

    alpha = np.where(visited, 0, 255).astype(np.uint8)
    # Soft feather 1px border pixels adjacent to removed background that are very bright
    border_mask = np.zeros((h, w), dtype=bool)
    border_mask[1:, :] |= visited[:-1, :]
    border_mask[:-1, :] |= visited[1:, :]
    border_mask[:, 1:] |= visited[:, :-1]
    border_mask[:, :-1] |= visited[:, 1:]
    soft_edge = border_mask & (~visited) & (lum > 210) & (chroma < 30)
    alpha = np.where(soft_edge, np.clip((255 - lum) * 4, 0, 220).astype(np.uint8), alpha)

    arr[:, :, 3] = alpha
    cleaned = Image.fromarray(arr, mode="RGBA")
    bbox = cleaned.getbbox()
    if bbox:
        cleaned = cleaned.crop(bbox)
    # Fit nicely into 512x512 canvas matching existing sprites (~455px tall)
    canvas = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    cleaned.thumbnail((448, 456), Image.Resampling.LANCZOS)
    x = (512 - cleaned.width) // 2
    y = (512 - cleaned.height) // 2 + 6
    canvas.paste(cleaned, (x, y), cleaned)
    return canvas


def _draw_sparkle(draw: ImageDraw.ImageDraw, cx: int, cy: int, size: int, fill: tuple[int, int, int, int], outline: tuple[int, int, int, int]):
    pts = [
        (cx, cy - size),
        (cx + size * 0.28, cy - size * 0.28),
        (cx + size, cy),
        (cx + size * 0.28, cy + size * 0.28),
        (cx, cy + size),
        (cx - size * 0.28, cy + size * 0.28),
        (cx - size, cy),
        (cx - size * 0.28, cy - size * 0.28),
    ]
    draw.polygon(pts, fill=fill, outline=outline)


def _draw_sweatdrop(draw: ImageDraw.ImageDraw, cx: int, cy: int, r: int):
    pts = [(cx, cy - int(r * 1.9)), (cx + r, cy), (cx, cy + r), (cx - r, cy)]
    draw.polygon(pts, fill=(96, 195, 255, 235), outline=(28, 78, 128, 255))
    draw.ellipse((cx - r, cy - int(r * 0.65), cx + r, cy + int(r * 1.25)), fill=(96, 195, 255, 235), outline=(28, 78, 128, 255), width=3)
    draw.ellipse((cx - int(r * 0.45), cy - int(r * 0.1), cx - int(r * 0.1), cy + int(r * 0.45)), fill=(255, 255, 255, 230))


def _transform(base: Image.Image, *, angle: float = 0.0, scale: float = 1.0, dx: int = 0, dy: int = 0) -> Image.Image:
    canvas = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    w = max(1, int(512 * scale))
    h = max(1, int(512 * scale))
    img = base.resize((w, h), Image.Resampling.LANCZOS)
    if angle:
        img = img.rotate(angle, resample=Image.Resampling.BICUBIC, expand=False)
    x = (512 - w) // 2 + dx
    y = (512 - h) // 2 + dy
    canvas.paste(img, (x, y), img)
    return canvas


def build_states(base: Image.Image) -> dict[str, Image.Image]:
    states: dict[str, Image.Image] = {}
    states["idle"] = base.copy()

    # listening: curious gentle tilt + cyan sound ripples
    listening = _transform(base, angle=4.0, dy=4)
    d = ImageDraw.Draw(listening)
    for r in (20, 34, 48):
        d.arc((368 - r, 92 - r, 368 + r, 92 + r), start=-45, end=45, fill=(56, 189, 248, 225), width=5)
    states["listening"] = listening

    # speaking: vibrant forward pop + speech glow & mini wave bars
    speaking = ImageEnhance.Brightness(_transform(base, scale=1.04, dy=-6)).enhance(1.04)
    d = ImageDraw.Draw(speaking)
    d.rounded_rectangle((358, 66, 466, 134), radius=24, fill=(255, 255, 255, 242), outline=(59, 130, 246, 255), width=4)
    d.polygon([(382, 132), (366, 152), (402, 132)], fill=(255, 255, 255, 242), outline=(59, 130, 246, 255))
    for i, bh in enumerate((16, 30, 22, 34, 18)):
        bx = 378 + i * 16
        d.rounded_rectangle((bx, 100 - bh // 2, bx + 8, 100 + bh // 2), radius=4, fill=(59, 130, 246, 240))
    states["speaking"] = speaking

    # skeptical: slight lean + amber question bubble
    skeptical = _transform(base, angle=-3.5, scale=1.02, dy=2)
    d = ImageDraw.Draw(skeptical)
    d.ellipse((370, 56, 446, 132), fill=(254, 243, 199, 245), outline=(217, 119, 6, 255), width=4)
    d.arc((392, 70, 424, 98), start=190, end=30, fill=(180, 83, 9, 255), width=6)
    d.line([(422, 87), (408, 103), (408, 109)], fill=(180, 83, 9, 255), width=6)
    d.ellipse((404, 114, 413, 123), fill=(180, 83, 9, 255))
    states["skeptical"] = skeptical

    # surprised: jumped back + crimson/gold shock exclamation marks
    surprised = _transform(base, scale=1.06, dy=-12)
    d = ImageDraw.Draw(surprised)
    for (x1, y1, x2, y2) in [(384, 52, 396, 104), (416, 62, 434, 110)]:
        d.line([(x1, y1), (x2, y2)], fill=(239, 68, 68, 250), width=9)
        d.ellipse((x2 - 5, y2 + 8, x2 + 6, y2 + 19), fill=(239, 68, 68, 250))
    for (x1, y1, x2, y2) in [(92, 86, 126, 104), (82, 122, 118, 126)]:
        d.line([(x1, y1), (x2, y2)], fill=(245, 158, 11, 235), width=6)
    states["surprised"] = surprised

    # nervous: slightly shrunken + cool tint + anime sweatdrops
    nervous = _transform(base, scale=0.96, angle=-2.0, dy=8)
    d = ImageDraw.Draw(nervous)
    _draw_sweatdrop(d, 404, 118, 18)
    _draw_sweatdrop(d, 444, 166, 11)
    for x in (82, 96, 110):
        d.line([(x, 54), (x, 124)], fill=(99, 102, 241, 185), width=4)
    states["nervous"] = nervous

    # happy: warm vibrant glow + golden sparkles
    happy = ImageEnhance.Color(_transform(base, scale=1.03, dy=-8)).enhance(1.12)
    d = ImageDraw.Draw(happy)
    _draw_sparkle(d, 408, 90, 24, (253, 224, 71, 245), (217, 119, 6, 255))
    _draw_sparkle(d, 102, 108, 18, (251, 191, 36, 240), (217, 119, 6, 255))
    _draw_sparkle(d, 438, 150, 13, (254, 240, 138, 235), (217, 119, 6, 255))
    states["happy"] = happy

    # eliminated: grayscale stone effect + lowered alpha matching existing cast
    elim = _transform(base, scale=0.96, dy=10)
    r, g, b, a = elim.split()
    gray = elim.convert("L")
    gray = ImageEnhance.Contrast(gray).enhance(0.85)
    gray = ImageEnhance.Brightness(gray).enhance(0.82)
    a = a.point(lambda v: int(v * 0.72))
    eliminated = Image.merge("RGBA", (gray, gray, gray, a))
    states["eliminated"] = eliminated

    return states


def main():
    for key, src in SOURCES.items():
        if not src.is_file():
            print(f"[SKIP] Missing source for {key}: {src}")
            continue
        base = remove_white_background(Image.open(src))
        out_dir = ROOT / "assets" / "cast" / key
        out_dir.mkdir(parents=True, exist_ok=True)
        for state, img in build_states(base).items():
            img.save(out_dir / f"{state}.png", format="PNG")
        print(f"[OK] Built 8 transparent RGBA sprites for {key} -> {out_dir}")


if __name__ == "__main__":
    main()
