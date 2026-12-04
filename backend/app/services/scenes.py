"""Hand-built 2D scenes for music videos: flat illustrated backgrounds with gentle looping motion.

Each song gets its own scene (rainy city at night, starry hills, countryside at dusk, Tết spring, cosy lofi
room) picked from its title/lyrics, with a per-song seed so no two songs look alike. Everything is drawn
locally with Pillow, so it costs nothing per video and has no rights questions. A user picture for a song
(e.g. a 2D illustration they made) replaces the drawn scenery and keeps the moving layer and the text card.

A scene is rendered once as a seamless loop (LOOP_S seconds) and repeated for the length of the song.
Motion is periodic over the loop, so the repeat point is invisible.
"""
from __future__ import annotations

import colorsys
import math
import random
import subprocess
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from app.services import media

ASSETS = Path(__file__).resolve().parent.parent / "assets" / "fonts"
LOOP_S = 12
SCENES = {
    "mua_dem": "Phố đêm mưa",
    "dem_sao": "Đồi sao và trăng",
    "que_huong": "Làng quê lúc hoàng hôn",
    "xuan": "Mùa xuân, đèn lồng và hoa mai",
    "phong_lofi": "Căn phòng lofi bên cửa sổ",
}
KEYWORDS = [
    ("xuan", ["xuân", "tết", "mai vàng", "hoa đào", "giao thừa", "năm mới", "lì xì", "ba mươi"]),
    ("mua_dem", ["mưa", "ướt", "giông", "bão", "phố", "đèn đường", "xe cuối", "ga "]),
    ("que_huong", ["quê", "sông", "đồng", "lúa", "đò", "làng", "tre", "cò", "mẹ", "chiều", "bến", "đình", "gió đồng"]),
    ("phong_lofi", ["cà phê", "phòng", "ban công", "tin nhắn", "cửa sổ", "gối", "đèn ngủ", "thư"]),
    ("dem_sao", ["đêm", "trăng", "sao", "khuya", "ngủ", "mơ", "mây", "trời"]),
]
STYLE_ROTATION = {
    "chill_buon": ["mua_dem", "phong_lofi", "dem_sao"],
    "lofi_ngu": ["dem_sao", "phong_lofi"],
    "dan_ca_lofi": ["que_huong", "dem_sao"],
    "bolero": ["que_huong", "mua_dem", "dem_sao"],
    "xuan": ["xuan", "que_huong"],
}


def pick_scene(title: str, lyrics: str | None, style: str | None, index: int) -> str:
    text = " " + unicodedata.normalize("NFC", f"{title} {(lyrics or '')[:400]}").lower() + " "
    for key, words in KEYWORDS:
        if any(w in text for w in words):
            return key
    rot = STYLE_ROTATION.get(style or "", ["mua_dem", "dem_sao", "phong_lofi", "que_huong"])
    return rot[index % len(rot)]


SCENE_PROMPTS = {
    "mua_dem": "a quiet city street at night in soft rain, warm window lights, wet road reflections, a lone street lamp",
    "dem_sao": "rolling hills under a big moon and a sky full of stars, a small house with one warm light",
    "que_huong": "a Vietnamese countryside at sunset, rice fields, a river with a small wooden boat, bamboo trees",
    "xuan": "Vietnamese Lunar New Year, yellow apricot blossom branch, red lanterns, soft warm morning light",
    "phong_lofi": "a cozy small room by a window at night, a cup of coffee with steam, a desk lamp, plants, rain outside",
}


def illustration_prompt(title: str, lyrics: str | None, style: str | None, scene: str | None = None,
                        index: int = 0) -> str:
    """Copy-paste prompt for an image tool: one 16:9 2D picture per song, no text, no real people or brands."""
    key = scene if scene in SCENES else pick_scene(title, lyrics, style, index)
    return (f"2D hand-drawn flat illustration, {SCENE_PROMPTS[key]}, mood of the song \"{nfc(title)}\", "
            "gentle pastel colors, soft grain texture, calm and cinematic, wide 16:9 landscape, "
            "empty space in the lower left for a title, no text, no letters, no logos, no real people")


# ------------------------------------------------------------------------------------------------ fonts
def font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    files = {"title": "BeVietnamPro-ExtraBold.ttf", "ui": "BeVietnamPro-SemiBold.ttf",
             "script": "DancingScript-VF.ttf", "brand": "Pacifico-Regular.ttf"}
    p = ASSETS / files[kind]
    try:
        f = ImageFont.truetype(str(p), size)
        if kind == "script":
            try:
                f.set_variation_by_name("Bold")
            except Exception:  # noqa: BLE001 — older FreeType: regular weight is fine
                pass
        return f
    except OSError:
        fb = media.font_path()
        return ImageFont.truetype(fb, size) if fb else ImageFont.load_default()


def font_file(kind: str) -> Path:
    return ASSETS / {"title": "BeVietnamPro-ExtraBold.ttf", "ui": "BeVietnamPro-SemiBold.ttf"}[kind]


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


# ------------------------------------------------------------------------------------------------ helpers
def _shift(rgb: tuple[int, int, int], dh: float = 0.0, ds: float = 0.0, dv: float = 0.0) -> tuple[int, int, int]:
    h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
    r, g, b = colorsys.hsv_to_rgb((h + dh) % 1, min(1, max(0, s + ds)), min(1, max(0, v + dv)))
    return int(r * 255), int(g * 255), int(b * 255)


def _mix(a, b, t: float) -> tuple[int, int, int]:
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def gradient(w: int, h: int, stops: list[tuple[float, tuple[int, int, int]]]) -> Image.Image:
    col = Image.new("RGB", (1, h))
    px = col.load()
    for y in range(h):
        t = y / max(1, h - 1)
        for i in range(len(stops) - 1):
            (t0, c0), (t1, c1) = stops[i], stops[i + 1]
            if t0 <= t <= t1:
                px[0, y] = _mix(c0, c1, (t - t0) / max(1e-6, t1 - t0))
                break
    return col.resize((w, h))


def glow(img: Image.Image, xy: tuple[float, float], r: float, color, strength: int = 160, blur: float = 0.6) -> None:
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    x, y = xy
    d.ellipse([x - r, y - r, x + r, y + r], fill=(*color, strength))
    layer = layer.filter(ImageFilter.GaussianBlur(r * blur))
    img.alpha_composite(layer)


def hills(d: ImageDraw.ImageDraw, w: int, h: int, base_y: float, amp: float, color, rnd: random.Random, waves: int = 3):
    ph = [rnd.uniform(0, 6.28) for _ in range(waves)]
    fr = [rnd.uniform(0.6, 2.4) * (k + 1) for k in range(waves)]
    pts = [(0, h)]
    for x in range(0, w + 8, 8):
        y = base_y + sum(math.sin(x / w * math.pi * fr[k] + ph[k]) * amp / (k + 1) for k in range(waves))
        pts.append((x, y))
    pts.append((w, h))
    d.polygon(pts, fill=color)


def vignette(img: Image.Image, amount: int = 150) -> None:
    w, h = img.size
    m = Image.new("L", (w // 8, h // 8), 0)
    md = ImageDraw.Draw(m)
    md.ellipse([-w // 40, -h // 30, w // 8 + w // 40, h // 8 + h // 30], fill=255)
    m = m.filter(ImageFilter.GaussianBlur(w // 60)).resize((w, h))
    dark = Image.new("RGBA", (w, h), (0, 0, 0, amount))
    dark.putalpha(ImageOps.invert(m).point(lambda v: v * amount // 255))
    img.alpha_composite(dark)


@dataclass
class Card:
    x: int
    y: int
    w: int
    h: int
    wave: tuple[int, int, int, int]       # x, y, w, h for the audio waveform drawn by ffmpeg


# ------------------------------------------------------------------------------------------------ scenery
def _city(img, d, w, h, rnd, s, warm):
    for layer, (top, col, lit) in enumerate([(0.50, (40, 40, 78), 0.12), (0.58, (24, 22, 46), 0.18), (0.68, (12, 10, 24), 0.24)]):
        x = -rnd.randint(0, int(60 * s))
        while x < w:
            bw = rnd.randint(int(70 * s), int(190 * s))
            bh = rnd.uniform(0.12, 0.42 if layer == 0 else 0.32) * h
            y0 = h * top - bh + rnd.uniform(0, 0.1) * h
            c = _shift(col, dv=rnd.uniform(-0.02, 0.03))
            d.rectangle([x, y0, x + bw, h], fill=c)
            if rnd.random() < 0.3:
                d.rectangle([x + bw * 0.4, y0 - 30 * s, x + bw * 0.45, y0], fill=c)
            win = int(10 * s * (1 + 0.25 * layer))
            for wy in range(int(y0 + 12 * s), int(h * 0.9), int(win * 2.1)):
                for wx in range(int(x + 10 * s), int(x + bw - win), int(win * 1.9)):
                    if rnd.random() < lit:
                        d.rectangle([wx, wy, wx + win, wy + win * 1.3], fill=_shift(warm, dv=rnd.uniform(-0.25, 0)))
            x += bw + rnd.randint(0, int(16 * s))


def scene_mua_dem(w, h, rnd):
    s = h / 1080
    hue = rnd.uniform(-0.04, 0.04)
    img = gradient(w, h, [(0, _shift((18, 20, 52), hue)), (0.55, _shift((70, 46, 102), hue)), (1, (16, 14, 30))]).convert("RGBA")
    glow(img, (w * rnd.uniform(0.6, 0.85), h * 0.2), 90 * s, (230, 220, 255), 90)
    d = ImageDraw.Draw(img)
    warm = rnd.choice([(255, 196, 110), (255, 170, 120), (250, 214, 140)])
    _city(img, d, w, h, rnd, s, warm)
    d.rectangle([0, h * 0.86, w, h], fill=(14, 12, 24))
    for i in range(rnd.randint(3, 5)):                                   # street lamps with halos
        lx = w * (0.1 + i * 0.22 + rnd.uniform(-0.04, 0.04))
        d.rectangle([lx - 3 * s, h * 0.66, lx + 3 * s, h * 0.86], fill=(8, 8, 14))
        glow(img, (lx, h * 0.655), 46 * s, warm, 170)
        d.ellipse([lx - 9 * s, h * 0.645, lx + 9 * s, h * 0.665], fill=(255, 236, 190))
        refl = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(refl).rectangle([lx - 18 * s, h * 0.87, lx + 18 * s, h * 0.99], fill=(*warm, 70))
        img.alpha_composite(refl.filter(ImageFilter.GaussianBlur(10 * s)))
    return img, {"particles": "rain", "tint": warm}


def scene_dem_sao(w, h, rnd):
    s = h / 1080
    hue = rnd.uniform(-0.05, 0.05)
    img = gradient(w, h, [(0, _shift((8, 12, 40), hue)), (0.6, _shift((30, 54, 110), hue)), (1, _shift((60, 90, 140), hue))]).convert("RGBA")
    d = ImageDraw.Draw(img)
    for _ in range(int(260 * w / 1920)):
        x, y = rnd.uniform(0, w), rnd.uniform(0, h * 0.6)
        r = rnd.choice([1, 1, 1, 2]) * s
        d.ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255, rnd.randint(90, 220)))
    mx, my = w * rnd.uniform(0.62, 0.82), h * rnd.uniform(0.16, 0.26)
    glow(img, (mx, my), 170 * s, (190, 210, 255), 110)
    d.ellipse([mx - 62 * s, my - 62 * s, mx + 62 * s, my + 62 * s], fill=(248, 244, 225))
    d.ellipse([mx - 40 * s, my - 52 * s, mx + 70 * s, my + 48 * s], fill=_shift((22, 40, 90), hue))   # crescent
    base = [(0.62, (34, 48, 92)), (0.7, (22, 32, 68)), (0.8, (12, 18, 42))]
    for i, (by, c) in enumerate(base):
        hills(d, w, h, h * by, h * (0.07 - i * 0.012), _shift(c, hue), rnd)
    hx = w * rnd.uniform(0.15, 0.4)                                       # small house with a lit window
    hy = h * 0.7
    d.rectangle([hx, hy - 50 * s, hx + 80 * s, hy + 20 * s], fill=(10, 14, 32))
    d.polygon([(hx - 12 * s, hy - 50 * s), (hx + 40 * s, hy - 92 * s), (hx + 92 * s, hy - 50 * s)], fill=(10, 14, 32))
    glow(img, (hx + 40 * s, hy - 20 * s), 30 * s, (255, 200, 120), 160)
    d.rectangle([hx + 30 * s, hy - 32 * s, hx + 50 * s, hy - 10 * s], fill=(255, 214, 140))
    tx = w * rnd.uniform(0.05, 0.12)                                       # lone tree
    d.line([(tx, h * 0.83), (tx, h * 0.6)], fill=(8, 10, 24), width=int(10 * s))
    for _ in range(9):
        cx, cy = tx + rnd.uniform(-60, 60) * s, h * 0.58 + rnd.uniform(-60, 30) * s
        r = rnd.uniform(38, 60) * s
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(8, 10, 24))
    return img, {"particles": "stars", "tint": (255, 230, 160)}


def scene_que_huong(w, h, rnd):
    s = h / 1080
    hue = rnd.uniform(-0.03, 0.03)
    img = gradient(w, h, [(0, _shift((60, 40, 100), hue)), (0.35, _shift((236, 120, 110), hue)), (0.55, _shift((255, 190, 120), hue)), (1, (60, 40, 40))]).convert("RGBA")
    sx, sy = w * rnd.uniform(0.3, 0.7), h * 0.5
    glow(img, (sx, sy), 220 * s, (255, 200, 140), 160)
    d = ImageDraw.Draw(img)
    d.ellipse([sx - 70 * s, sy - 70 * s, sx + 70 * s, sy + 70 * s], fill=(255, 226, 170))
    for i, (by, c) in enumerate([(0.52, (150, 90, 110)), (0.58, (100, 70, 90)), (0.64, (70, 60, 70))]):
        hills(d, w, h, h * by, h * (0.05 - i * 0.01), _shift(c, hue), rnd)
    d.rectangle([0, h * 0.7, w, h * 0.78], fill=(230, 150, 120))           # river
    for k in range(14):
        yy = h * (0.705 + k * 0.005)
        d.line([(sx - (160 - k * 8) * s, yy), (sx + (160 - k * 8) * s, yy)], fill=(255, 210, 160), width=max(1, int(2 * s)))
    hills(d, w, h, h * 0.8, h * 0.02, (40, 46, 40), rnd)                   # rice field bank
    for row in range(6):                                                    # rice rows
        y = h * (0.84 + row * 0.028)
        d.line([(0, y), (w, y + rnd.uniform(-6, 6) * s)], fill=(60, 72, 52), width=max(1, int(3 * s)))
    for _ in range(rnd.randint(2, 3)):                                      # bamboo clumps
        bx = rnd.choice([rnd.uniform(0.02, 0.2), rnd.uniform(0.78, 0.96)]) * w
        for _k in range(9):
            x = bx + rnd.uniform(-40, 40) * s
            top = h * rnd.uniform(0.38, 0.55)
            bend = rnd.uniform(-60, 60) * s
            d.line([(x, h * 0.82), (x + bend * 0.4, (top + h * 0.82) / 2), (x + bend, top)], fill=(28, 24, 30), width=int(5 * s))
            for _l in range(6):
                lx, ly = x + bend * rnd.uniform(0.4, 1), top + rnd.uniform(0, 0.15) * h
                d.line([(lx, ly), (lx + rnd.uniform(-40, 40) * s, ly + rnd.uniform(5, 25) * s)], fill=(28, 24, 30), width=int(4 * s))
    bx = w * rnd.uniform(0.35, 0.6)                                         # small boat
    d.polygon([(bx - 70 * s, h * 0.735), (bx + 70 * s, h * 0.735), (bx + 50 * s, h * 0.755), (bx - 50 * s, h * 0.755)], fill=(30, 22, 28))
    d.line([(bx + 20 * s, h * 0.735), (bx + 40 * s, h * 0.66)], fill=(30, 22, 28), width=int(3 * s))
    return img, {"particles": "birds", "tint": (255, 220, 150)}


def scene_xuan(w, h, rnd):
    s = h / 1080
    img = gradient(w, h, [(0, (255, 236, 214)), (0.6, (255, 200, 170)), (1, (226, 120, 110))]).convert("RGBA")
    glow(img, (w * 0.5, h * 0.45), 380 * s, (255, 240, 200), 120)
    d = ImageDraw.Draw(img)
    hills(d, w, h, h * 0.78, h * 0.03, (214, 120, 110), rnd)
    hills(d, w, h, h * 0.86, h * 0.02, (170, 70, 70), rnd)
    corner = rnd.choice([0, 1])                                              # apricot branch from a top corner
    ox = 0 if corner == 0 else w
    sign = 1 if corner == 0 else -1
    branches = [[(ox, h * 0.05), (ox + sign * w * 0.18, h * 0.18), (ox + sign * w * 0.32, h * 0.16)],
                [(ox + sign * w * 0.12, h * 0.13), (ox + sign * w * 0.2, h * 0.32)],
                [(ox + sign * w * 0.22, h * 0.17), (ox + sign * w * 0.3, h * 0.05)]]
    for br in branches:
        d.line(br, fill=(70, 40, 36), width=int(12 * s), joint="curve")
    for br in branches:
        for (x0, y0), (x1, y1) in zip(br, br[1:]):
            for _ in range(14):
                t = rnd.random()
                cx, cy = x0 + (x1 - x0) * t + rnd.uniform(-18, 18) * s, y0 + (y1 - y0) * t + rnd.uniform(-18, 18) * s
                r = rnd.uniform(8, 14) * s
                for a in range(5):
                    ang = a * 2 * math.pi / 5
                    d.ellipse([cx + math.cos(ang) * r - r * 0.7, cy + math.sin(ang) * r - r * 0.7,
                               cx + math.cos(ang) * r + r * 0.7, cy + math.sin(ang) * r + r * 0.7], fill=(255, 200, 40))
                d.ellipse([cx - r * 0.4, cy - r * 0.4, cx + r * 0.4, cy + r * 0.4], fill=(230, 120, 20))
    return img, {"particles": "petals", "lanterns": True, "lantern_side": "right" if corner == 0 else "left", "tint": (255, 210, 80), "light_ui": True}


def scene_phong_lofi(w, h, rnd):
    s = h / 1080
    hue = rnd.uniform(-0.04, 0.04)
    img = Image.new("RGBA", (w, h), _shift((48, 34, 46), hue) + (255,))
    # window with the night city outside
    wx0, wy0, wx1, wy1 = int(w * 0.36), int(h * 0.1), int(w * 0.9), int(h * 0.62)
    out_w, out_h = wx1 - wx0, wy1 - wy0
    outside, _ = scene_mua_dem(out_w, int(out_h * 1.6), random.Random(rnd.random()))
    img.alpha_composite(outside.crop((0, int(out_h * 0.35), out_w, int(out_h * 1.35))), (wx0, wy0))
    d = ImageDraw.Draw(img)
    frame = _shift((30, 20, 26), hue)
    d.rectangle([wx0 - 16 * s, wy0 - 16 * s, wx1 + 16 * s, wy1 + 16 * s], outline=frame, width=int(22 * s))
    d.line([((wx0 + wx1) / 2, wy0), ((wx0 + wx1) / 2, wy1)], fill=frame, width=int(14 * s))
    d.line([(wx0, (wy0 + wy1) / 2), (wx1, (wy0 + wy1) / 2)], fill=frame, width=int(10 * s))
    d.rectangle([0, h * 0.72, w, h], fill=_shift((36, 24, 30), hue))          # desk
    d.rectangle([0, h * 0.70, w, h * 0.73], fill=_shift((70, 46, 44), hue))
    lx, ly = w * 0.2, h * 0.36                                                 # desk lamp with warm light
    glow(img, (lx, ly + 120 * s), 300 * s, (255, 180, 100), 120)
    d = ImageDraw.Draw(img)
    d.polygon([(lx - 70 * s, ly + 40 * s), (lx + 70 * s, ly + 40 * s), (lx + 30 * s, ly - 30 * s), (lx - 30 * s, ly - 30 * s)], fill=(250, 200, 120))
    d.line([(lx, ly + 40 * s), (lx + 10 * s, h * 0.70)], fill=(30, 20, 24), width=int(8 * s))
    cx, cy = w * 0.3, h * 0.66                                                 # cup
    d.rounded_rectangle([cx - 34 * s, cy - 44 * s, cx + 34 * s, cy + 30 * s], radius=int(10 * s), fill=(236, 226, 214))
    d.arc([cx + 20 * s, cy - 30 * s, cx + 58 * s, cy + 10 * s], 270, 90, fill=(236, 226, 214), width=int(8 * s))
    px, py = w * 0.08, h * 0.7                                                 # plant
    d.rounded_rectangle([px - 40 * s, py - 70 * s, px + 40 * s, py], radius=int(8 * s), fill=(170, 90, 70))
    for _ in range(9):
        ang = rnd.uniform(-2.6, -0.5)
        L = rnd.uniform(80, 170) * s
        d.line([(px, py - 70 * s), (px + math.cos(ang) * L, py - 70 * s + math.sin(ang) * L)], fill=(60, 110, 80), width=int(12 * s))
    return img, {"particles": "steam", "steam_at": (cx, cy - 50 * s), "window": (wx0, wy0, wx1, wy1), "tint": (255, 190, 120)}


DRAW = {"mua_dem": scene_mua_dem, "dem_sao": scene_dem_sao, "que_huong": scene_que_huong, "xuan": scene_xuan,
        "phong_lofi": scene_phong_lofi}


def image_scene(path: Path, w: int, h: int) -> Image.Image:
    im = Image.open(path).convert("RGB")
    im = ImageOps.fit(im, (int(w * 1.06), int(h * 1.06)), Image.Resampling.LANCZOS)
    return im.convert("RGBA")


# ------------------------------------------------------------------------------------------------ text card
def _fit(text: str, kind: str, size: int, max_w: int) -> ImageFont.FreeTypeFont:
    f = font(kind, size)
    while f.getlength(text) > max_w and size > 18:
        size -= 2
        f = font(kind, size)
    return f


def draw_overlay(w: int, h: int, *, title: str, channel: str | None, index: int | None, total: int | None,
                 light: bool = False, vertical: bool = False, tagline: str | None = None) -> tuple[Image.Image, Card]:
    """Transparent layer: frosted 'now playing' card (title, channel, track number) + channel mark."""
    s = h / 1080 if not vertical else w / 1080
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    title = nfc(title)
    if vertical:
        cw, ch = int(w * 0.86), int(330 * s)
        cx, cy = (w - cw) // 2, int(h * 0.62)
    else:
        cw, ch = int(760 * s), int(250 * s)
        cx, cy = int(64 * s), h - ch - int(64 * s)
    panel = (255, 255, 255, 150) if light else (12, 10, 24, 140)
    fg = (40, 24, 30) if light else (255, 255, 255)
    accent = (200, 60, 50) if light else (255, 200, 120)
    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle([cx + 6 * s, cy + 10 * s, cx + cw + 6 * s, cy + ch + 10 * s],
                                             radius=int(28 * s), fill=(0, 0, 0, 90))
    layer.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(14 * s)))
    d.rounded_rectangle([cx, cy, cx + cw, cy + ch], radius=int(28 * s), fill=panel)
    pad = int(34 * s)
    label = "ĐANG PHÁT" + (f"  ·  {index:02d} / {total:02d}" if index and total else "")
    d.text((cx + pad, cy + pad - 4 * s), label, font=font("ui", int(22 * s)), fill=accent)
    tf = _fit(title, "title", int(58 * s), cw - 2 * pad)
    d.text((cx + pad, cy + pad + 30 * s), title, font=tf, fill=fg)
    if channel:
        d.text((cx + pad, cy + pad + 104 * s), nfc(channel), font=font("script", int(38 * s)), fill=(*fg[:3], 220))
    wave = (cx + pad, cy + ch - int(62 * s), cw - 2 * pad, int(44 * s))
    if channel or tagline:
        mark = nfc(tagline or channel or "")
        mf = font("script", int(52 * s))
        tw = mf.getlength(mark)
        mx, my = (w - tw) / 2 if vertical else w - tw - 64 * s, (120 * s if vertical else 44 * s)
        d.text((mx + 2 * s, my + 3 * s), mark, font=mf, fill=(0, 0, 0, 110))
        d.text((mx, my), mark, font=mf, fill=(255, 255, 255, 235) if not light else (90, 30, 30, 235))
    return layer, Card(cx, cy, cw, ch, wave)


# ------------------------------------------------------------------------------------------------ motion
class Motion:
    def __init__(self, kind: str, w: int, h: int, rnd: random.Random, meta: dict):
        self.kind, self.w, self.h, self.meta = kind, w, h, meta
        s = h / 1080
        self.s = s
        n = {"rain": 260, "petals": 70, "stars": 60, "birds": 5, "steam": 3, "fireflies": 40}.get(kind, 0)
        n = int(n * w / 1920) if kind in ("rain", "petals") else n
        self.p = [(rnd.random(), rnd.random(), rnd.random(), rnd.randint(1, 3)) for _ in range(n)]
        self.fire = [(rnd.random(), rnd.uniform(0.55, 0.95), rnd.random(), rnd.randint(1, 2)) for _ in range(30)] \
            if kind in ("birds", "stars") else []
        self.lanterns = [(w * x, rnd.uniform(0.0, 6.28)) for x in ([0.62, 0.74, 0.86] if meta.get("lantern_side", "right") == "right" else [0.14, 0.26, 0.38])] \
            if meta.get("lanterns") else []

    def draw(self, frame: Image.Image, t: float) -> None:
        """t in [0, 1): position inside the loop; every motion is periodic in t."""
        d = ImageDraw.Draw(frame)
        w, h, s = self.w, self.h, self.s
        tau = 2 * math.pi
        if self.kind == "rain":
            win = self.meta.get("window")
            for x0, y0, sp, k in self.p:
                y = ((y0 + t * (12 + 6 * k)) % 1.0) * (h + 80 * s) - 40 * s
                x = x0 * w + (y / h) * 30 * s
                if win and not (win[0] < x < win[2] and win[1] < y < win[3]):
                    continue
                ln = (16 + 10 * k) * s
                c = 150 + 30 * k
                d.line([(x, y), (x + 4 * s, y + ln)], fill=(c - 20, c - 10, c + 30), width=max(1, int(k * s)))
        elif self.kind == "petals":
            for x0, y0, sp, k in self.p:
                y = ((y0 + t * k) % 1.0) * (h + 40 * s) - 20 * s
                x = x0 * w + math.sin(tau * (t * 2 + sp)) * 40 * s
                r = (5 + 2 * k) * s
                ang = tau * (t * 3 + sp)
                dx, dy = math.cos(ang) * r, math.sin(ang) * r * 0.5
                d.ellipse([x - abs(dx) - 2, y - abs(dy) - 2, x + abs(dx) + 2, y + abs(dy) + 2], fill=(255, 196, 40))
        elif self.kind == "stars":
            for x0, y0, sp, k in self.p:
                b = 0.5 + 0.5 * math.sin(tau * (t * k + sp))
                x, y, r = x0 * w, y0 * h * 0.55, (1 + b * 1.8) * s
                c = int(150 + 105 * b)
                d.ellipse([x - r, y - r, x + r, y + r], fill=(c, c, min(255, c + 20)))
            if 0.15 < t < 0.24:                                               # one shooting star per loop
                u = (t - 0.15) / 0.09
                x, y = w * (0.15 + 0.4 * u), h * (0.08 + 0.12 * u)
                d.line([(x - 120 * s, y - 36 * s), (x, y)], fill=(255, 255, 235), width=max(1, int(3 * s)))
        elif self.kind == "birds":
            for i, (x0, y0, sp, k) in enumerate(self.p):
                x = ((x0 + t * k) % 1.0) * (w + 200 * s) - 100 * s
                y = h * (0.18 + 0.2 * y0) + math.sin(tau * (t * 4 + sp)) * 12 * s
                flap = math.sin(tau * (t * 24 + sp)) * 10 * s
                d.line([(x - 16 * s, y - flap), (x, y), (x + 16 * s, y - flap)], fill=(40, 30, 40), width=max(1, int(3 * s)))
        elif self.kind == "steam":
            sx, sy = self.meta.get("steam_at", (w * 0.3, h * 0.6))
            for x0, y0, sp, k in self.p:
                pts = [(sx + (x0 - 0.5) * 30 * s + math.sin(tau * (t * 2 + sp) + j * 0.6) * 12 * s, sy - j * 14 * s) for j in range(12)]
                d.line(pts, fill=(200, 180, 170), width=max(1, int(3 * s)), joint="curve")
        for x0, y0, sp, k in self.fire:                                       # fireflies near the ground
            b = 0.5 + 0.5 * math.sin(tau * (t * 3 + sp))
            x = x0 * w + math.sin(tau * (t + sp)) * 40 * s
            y = y0 * h + math.cos(tau * (t * 2 + sp)) * 20 * s
            r = (2 + 2 * b) * s
            d.ellipse([x - r * 2.2, y - r * 2.2, x + r * 2.2, y + r * 2.2], fill=(int(120 * b) + 40, int(110 * b) + 40, 30))
            d.ellipse([x - r, y - r, x + r, y + r], fill=(255, 240, int(120 + 100 * b)))
        for lx, ph in self.lanterns:                                          # swaying Tết lanterns
            a = math.sin(tau * t * 2 + ph) * 0.12
            L = 150 * s
            x, y = lx + math.sin(a) * L, math.cos(a) * L
            d.line([(lx, 0), (x, y)], fill=(120, 40, 30), width=max(1, int(3 * s)))
            d.ellipse([x - 48 * s, y, x + 48 * s, y + 80 * s], fill=(214, 40, 36))
            d.rectangle([x - 22 * s, y - 6 * s, x + 22 * s, y + 4 * s], fill=(240, 190, 60))
            d.rectangle([x - 22 * s, y + 76 * s, x + 22 * s, y + 86 * s], fill=(240, 190, 60))
            d.line([(x, y + 86 * s), (x, y + 130 * s)], fill=(240, 190, 60), width=max(1, int(4 * s)))


# ------------------------------------------------------------------------------------------------ loop clip
def build_base(scene: str, w: int, h: int, seed: int, image: Path | None) -> tuple[Image.Image, dict]:
    rnd = random.Random(seed)
    if image is not None:
        base = image_scene(image, w, h)
        meta = {"particles": {"mua_dem": "rain", "xuan": "petals", "dem_sao": "stars", "que_huong": "birds",
                              "phong_lofi": "fireflies"}.get(scene, "fireflies"), "tint": (255, 220, 160), "zoom": True}
    else:
        base, meta = DRAW[scene](int(w * 1.06), int(h * 1.06), rnd)
    vignette(base, 120)
    return base, meta


def render_loop(out: Path, *, scene: str, w: int, h: int, fps: int, seed: int, title: str, channel: str | None,
                index: int | None = None, total: int | None = None, image: Path | None = None,
                vertical: bool = False, tagline: str | None = None) -> Card:
    """Renders one seamless LOOP_S-second clip (scenery + motion + text card) to `out` (H.264)."""
    base, meta = build_base(scene, w, h, seed, image)
    rnd = random.Random(seed + 1)
    motion = Motion(meta.get("particles", "none"), w, h, rnd, meta)
    overlay, card = draw_overlay(w, h, title=title, channel=channel, index=index, total=total,
                                 light=bool(meta.get("light_ui")), vertical=vertical, tagline=tagline)
    frames = LOOP_S * fps
    bw, bh = base.size
    proc = subprocess.Popen([media.ffmpeg(), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                             "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-c:v", "libx264", "-preset", "veryfast",
                             "-crf", "19", "-pix_fmt", "yuv420p", "-g", str(fps * 2), str(out)],
                            stdin=subprocess.PIPE, stderr=subprocess.PIPE,
                            **({"creationflags": 0x08000000} if __import__("os").name == "nt" else {}))
    still = base.crop(((bw - w) // 2, (bh - h) // 2, (bw - w) // 2 + w, (bh - h) // 2 + h))
    try:
        for i in range(frames):
            t = i / frames
            if meta.get("zoom"):                     # slow 'breathing' push-in on a user picture (periodic)
                z = 1.0 + 0.025 * (1 - math.cos(2 * math.pi * t)) / 2
                cw, ch = int(w * 1.0 / z * 1.0), int(h * 1.0 / z)
                ox = (bw - cw) // 2 + int(math.sin(2 * math.pi * t) * 10 * h / 1080)
                oy = (bh - ch) // 2
                frame = base.crop((ox, oy, ox + cw, oy + ch)).resize((w, h), Image.Resampling.BILINEAR)
            else:                                    # gentle sway of the drawn scenery (periodic)
                ox = (bw - w) // 2 + int(math.sin(2 * math.pi * t) * (bw - w) * 0.35)
                oy = (bh - h) // 2 + int(math.sin(4 * math.pi * t) * (bh - h) * 0.15)
                frame = base.crop((ox, oy, ox + w, oy + h)) if (ox, oy) != ((bw - w) // 2, (bh - h) // 2) else still.copy()
            motion.draw(frame, t)
            frame.alpha_composite(overlay)
            proc.stdin.write(frame.convert("RGB").tobytes())
        proc.stdin.close()
        err = proc.stderr.read().decode("utf-8", "replace")
        proc.wait()
    except BrokenPipeError:
        proc.wait()
        err = proc.stderr.read().decode("utf-8", "replace")
    if proc.returncode != 0:
        raise media.MediaError(f"Dựng cảnh lỗi: {err[-300:]}", code="scene_failed")
    return card


def still_frame(out: Path, *, scene: str, w: int, h: int, seed: int, image: Path | None = None) -> Image.Image:
    base, meta = build_base(scene, w, h, seed, image)
    bw, bh = base.size
    frame = base.crop(((bw - w) // 2, (bh - h) // 2, (bw - w) // 2 + w, (bh - h) // 2 + h))
    Motion(meta.get("particles", "none"), w, h, random.Random(seed + 1), meta).draw(frame, 0.3)
    frame.convert("RGB").save(out, quality=92)
    return frame


def thumbnail(out: Path, *, scene: str, seed: int, title: str, channel: str | None, image: Path | None = None) -> Path:
    """1280x720: the first song's scene + a large two-line title in the channel style."""
    w, h = 1280, 720
    base, meta = build_base(scene, w, h, seed, image)
    bw, bh = base.size
    frame = base.crop(((bw - w) // 2, (bh - h) // 2, (bw - w) // 2 + w, (bh - h) // 2 + h))
    Motion(meta.get("particles", "none"), w, h, random.Random(seed + 1), meta).draw(frame, 0.3)
    shade = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(shade).rectangle([0, 0, w * 0.62, h], fill=(0, 0, 0, 120))
    frame.alpha_composite(shade.filter(ImageFilter.GaussianBlur(60)))
    d = ImageDraw.Draw(frame)
    words = nfc(title).split("|")[0].strip().upper().split()
    lines, cur = [], ""
    for wd in words:
        if len(cur) + len(wd) + 1 > 13 and cur:
            lines.append(cur)
            cur = wd
        else:
            cur = (cur + " " + wd).strip()
    lines = (lines + [cur])[:3]
    y = 120
    for i, ln in enumerate(lines):
        f = _fit(ln, "title", 96, int(w * 0.56))
        color = (255, 214, 120) if i == 0 else (255, 255, 255)
        d.text((56 + 4, y + 5), ln, font=f, fill=(0, 0, 0, 160))
        d.text((56, y), ln, font=f, fill=color, stroke_width=2, stroke_fill=(30, 20, 30))
        y += int(f.size * 1.12)
    if channel:
        d.text((60, y + 18), nfc(channel), font=font("script", 54), fill=(255, 255, 255, 240))
    frame.convert("RGB").save(out, quality=92)
    return out
