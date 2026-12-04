"""'Điện ảnh' look for music playlists: one real-looking photo per playlist (or per song), graded like film.

What the top Vietnamese chill-playlist channels do (researched 2026-12-04): a single cinematic photo (night street,
rain, a couple, a girl by a window), dark muted colours with film grain, an elegant serif-italic title, a numbered
tracklist on the thumbnail and a music-player bar. This module turns the user's own picture into that look:

- grade(): cover-fit, desaturate a little, darken, cool shadows, strong vignette.
- render_loop(): a seamless LOOP_S clip with a slow push-in, animated grain and rain or floating dust, plus the
  now-playing title, the player rail and the song length. The moving parts of the player (elapsed time,
  progress fill, knob) are added by FFmpeg over the whole video (see music.build_scene_video), so the loop can repeat.
- thumbnail(): date line, big serif-italic title, small subtitle and a numbered tracklist along the bottom.

The photo itself is the user's (made with an image tool and saved in the music folder); nothing is downloaded.
"""
from __future__ import annotations

import math
import random
import subprocess
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from app.services import media
from app.services import scenes as sc

LOOP_S = sc.LOOP_S


def font(kind: str, size: int, weight: int | None = None) -> ImageFont.FreeTypeFont:
    files = {"serif_i": "PlayfairDisplay-Italic-VF.ttf", "serif": "PlayfairDisplay-VF.ttf"}
    if kind not in files:
        return sc.font(kind, size)
    try:
        f = ImageFont.truetype(str(sc.ASSETS / files[kind]), size)
        if weight:
            try:
                f.set_variation_by_axes([weight])
            except Exception:  # noqa: BLE001 — older FreeType: default weight
                pass
        return f
    except OSError:
        return sc.font("ui", size)


def _fit(text: str, kind: str, size: int, max_w: int, weight: int | None = None) -> ImageFont.FreeTypeFont:
    f = font(kind, size, weight)
    while f.getlength(text) > max_w and size > 16:
        size -= 2
        f = font(kind, size, weight)
    return f


@dataclass
class Bar:
    """Where the moving parts of the player go (pixels in the output frame)."""
    x: int
    y: int
    w: int
    h: int
    time_x: int          # right edge of the elapsed-time text
    time_y: int
    time_size: int
    knob: int            # knob diameter


# ------------------------------------------------------------------------------------------------ picture
def grade(path: Path, w: int, h: int, scale: float = 1.06, dark: float = 0.8) -> Image.Image:
    im = Image.open(path)
    im = ImageOps.exif_transpose(im).convert("RGB")
    im = ImageOps.fit(im, (int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
    im = ImageEnhance.Color(im).enhance(0.82)
    im = ImageEnhance.Contrast(im).enhance(1.06)
    im = ImageEnhance.Brightness(im).enhance(dark)
    cool = Image.new("RGB", im.size, (18, 32, 46))                 # cool, filmic shadows
    lum = ImageOps.invert(im.convert("L")).point(lambda v: int(v * 0.35))
    im = Image.composite(cool, im, lum)
    out = im.convert("RGBA")
    sc.vignette(out, 170)
    return out


def grain_layers(w: int, h: int, n: int = 4, strength: int = 16, seed: int = 0) -> list[Image.Image]:
    """A few frames of film grain to cycle through (generated small and scaled up: softer, much faster)."""
    rnd = random.Random(seed)
    out = []
    for _ in range(n):
        g = Image.effect_noise((w // 2, h // 2), 60).point(lambda v: v)
        g = g.rotate(rnd.choice([0, 180]))
        g = g.resize((w, h), Image.Resampling.BILINEAR)
        layer = Image.merge("RGBA", (g, g, g, Image.new("L", (w, h), strength)))
        out.append(layer)
    return out


class Dust:
    """Soft floating specks of light (periodic in t)."""

    def __init__(self, w: int, h: int, rnd: random.Random, n: int = 46):
        self.w, self.h = w, h
        self.p = [(rnd.random(), rnd.random(), rnd.randint(1, 2), rnd.random(), rnd.uniform(2, 6)) for _ in range(n)]

    def draw(self, frame: Image.Image, t: float) -> None:
        d = ImageDraw.Draw(frame)
        s = self.h / 1080
        for x0, y0, k, ph, r in self.p:
            y = ((y0 - t * k) % 1.0) * self.h
            x = x0 * self.w + math.sin(2 * math.pi * (t * k + ph)) * 30 * s
            b = 0.5 + 0.5 * math.sin(2 * math.pi * (t * 2 * k + ph))
            rr = r * s
            d.ellipse([x - rr, y - rr, x + rr, y + rr], fill=(255, 236, 200, int(40 + 70 * b)))


# ------------------------------------------------------------------------------------------------ overlay
def _icon_row(d: ImageDraw.ImageDraw, cx: float, cy: float, s: float, col) -> None:
    """prev | pause | next, drawn as simple shapes (no icon font needed)."""
    g = 64 * s
    # previous
    x = cx - g
    d.polygon([(x + 10 * s, cy - 10 * s), (x + 10 * s, cy + 10 * s), (x - 6 * s, cy)], fill=col)
    d.rectangle([x - 10 * s, cy - 10 * s, x - 7 * s, cy + 10 * s], fill=col)
    # pause inside a ring
    d.ellipse([cx - 24 * s, cy - 24 * s, cx + 24 * s, cy + 24 * s], outline=col, width=max(1, int(2 * s)))
    d.rectangle([cx - 8 * s, cy - 10 * s, cx - 3 * s, cy + 10 * s], fill=col)
    d.rectangle([cx + 3 * s, cy - 10 * s, cx + 8 * s, cy + 10 * s], fill=col)
    # next
    x = cx + g
    d.polygon([(x - 10 * s, cy - 10 * s), (x - 10 * s, cy + 10 * s), (x + 6 * s, cy)], fill=col)
    d.rectangle([x + 7 * s, cy - 10 * s, x + 10 * s, cy + 10 * s], fill=col)


def _mmss(sec: float) -> str:
    sec = int(max(0, sec))
    return f"{sec // 60:02d}:{sec % 60:02d}"


def draw_overlay(w: int, h: int, *, title: str, channel: str | None, index: int | None, total: int | None,
                 song_s: float | None, vertical: bool = False, tagline: str | None = None,
                 when: date | None = None) -> tuple[Image.Image, Bar]:
    s = (w if vertical else h) / 1080
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    # soft darkening behind the text block so it reads on any photo
    shade = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shade)
    top = h * (0.55 if vertical else 0.58)
    sd.rectangle([0, top, w, h], fill=(0, 0, 0, 150))
    layer.alpha_composite(shade.filter(ImageFilter.GaussianBlur(int(120 * s))))
    d = ImageDraw.Draw(layer)
    white, soft = (255, 250, 240, 245), (255, 250, 240, 170)
    cx = w / 2
    # top line: channel (script) left, date right; centred when vertical
    stamp = (when or date.today()).strftime("%d . %m . %Y")
    uf = font("ui", int(22 * s))
    if vertical:
        if channel or tagline:
            mf = font("script", int(54 * s))
            txt = sc.nfc(tagline or channel or "")
            d.text((cx - mf.getlength(txt) / 2, 150 * s), txt, font=mf, fill=white)
    else:
        if channel:
            d.text((60 * s, 44 * s), sc.nfc(channel), font=font("script", int(46 * s)), fill=white)
        d.text((w - 60 * s - uf.getlength(stamp), 58 * s), stamp, font=uf, fill=soft)
    # now playing
    y = h * (0.66 if not vertical else 0.64)
    if index and total:
        kick = f"ĐANG PHÁT  ·  {index:02d} / {total:02d}"
        kf = font("ui", int(20 * s))
        d.text((cx - kf.getlength(kick) / 2, y), kick, font=kf, fill=soft)
        y += 40 * s
    tt = sc.nfc(title)
    tf = _fit(tt, "serif_i", int(84 * s), int(w * 0.84), weight=500)
    tx = cx - tf.getlength(tt) / 2
    d.text((tx + 2 * s, y + 3 * s), tt, font=tf, fill=(0, 0, 0, 120))
    d.text((tx, y), tt, font=tf, fill=white)
    y += tf.size * 1.35
    # player rail
    bw = int(w * (0.5 if not vertical else 0.74))
    bx = int(cx - bw / 2)
    by = int(y + 10 * s)
    bh = max(2, int(4 * s))
    d.rounded_rectangle([bx, by, bx + bw, by + bh], radius=bh, fill=(255, 255, 255, 80))
    ts = int(20 * s)
    tfnt = font("ui", ts)
    if song_s:
        d.text((bx + bw + 16 * s, by + bh / 2 - ts * 0.62), _mmss(song_s), font=tfnt, fill=soft)
    _icon_row(d, cx, by + 62 * s, s, white)
    return layer, Bar(bx, by, bw, bh, int(bx - 16 * s), int(by + bh / 2 - ts * 0.62), ts, max(8, int(14 * s)))


def knob_png(path: Path, size: int) -> Path:
    im = Image.new("RGBA", (size * 2, size * 2), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse([0, 0, size * 2 - 1, size * 2 - 1], fill=(255, 250, 240, 255))
    im.resize((size, size), Image.Resampling.LANCZOS).save(path)
    return path


# ------------------------------------------------------------------------------------------------ loop clip
def base_picture(image: Path | None, scene: str, w: int, h: int, seed: int) -> Image.Image:
    if image is not None:
        return grade(image, w, h)
    base, _ = sc.build_base(scene, w, h, seed, None)       # no photo yet: fall back to the drawn scenery
    return base


def render_loop(out: Path, *, image: Path | None, scene: str, w: int, h: int, fps: int, seed: int, title: str,
                channel: str | None, index: int | None, total: int | None, song_s: float | None,
                vertical: bool = False, tagline: str | None = None) -> Bar:
    base = base_picture(image, scene, w, h, seed)
    bw, bh = base.size
    rnd = random.Random(seed + 1)
    particles = sc.Motion("rain", w, h, rnd, {}) if scene == "mua_dem" else Dust(w, h, rnd)
    overlay, bar = draw_overlay(w, h, title=title, channel=channel, index=index, total=total, song_s=song_s,
                                vertical=vertical, tagline=tagline)
    frames = LOOP_S * fps
    proc = subprocess.Popen([media.ffmpeg(), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                             "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-vf", "noise=alls=7:allf=t",       # film grain
                             "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
                             "-g", str(fps * 2), str(out)],
                            stdin=subprocess.PIPE, stderr=subprocess.PIPE,
                            **({"creationflags": 0x08000000} if __import__("os").name == "nt" else {}))
    err = ""
    try:
        for i in range(frames):
            t = i / frames
            z = 1.0 + 0.04 * (1 - math.cos(2 * math.pi * t)) / 2          # slow push-in and back (periodic)
            cw, ch = int(bw / 1.06 / z * 1.0), int(bh / 1.06 / z)
            ox = (bw - cw) // 2 + int(math.sin(2 * math.pi * t) * 8 * h / 1080)
            oy = (bh - ch) // 2
            frame = base.crop((ox, oy, ox + cw, oy + ch)).resize((w, h), Image.Resampling.BILINEAR)
            if isinstance(particles, Dust):
                particles.draw(frame, t)
            else:
                rl = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                particles.draw(rl, t)
                r, g, b, a = rl.split()
                frame.alpha_composite(Image.merge("RGBA", (r, g, b, a.point(lambda v: v * 55 // 100))))
            frame.alpha_composite(overlay)
            proc.stdin.write(frame.convert("RGB").tobytes())
        proc.stdin.close()
        err = proc.stderr.read().decode("utf-8", "replace")
        proc.wait()
    except BrokenPipeError:
        proc.wait()
        err = proc.stderr.read().decode("utf-8", "replace")
    if proc.returncode != 0:
        raise media.MediaError(f"Dựng hình lỗi: {err[-300:]}", code="cinema_failed")
    return bar


# ------------------------------------------------------------------------------------------------ thumbnail
def thumbnail(out: Path, *, image: Path | None, scene: str, seed: int, title: str, subtitle: str | None,
              tracks: list[str], channel: str | None, when: date | None = None) -> Path:
    w, h = 1280, 720
    s = h / 1080
    base = base_picture(image, scene, w, h, seed) if image is None else grade(image, w, h, scale=1.0, dark=0.86)
    bw, bh = base.size
    frame = base.crop(((bw - w) // 2, (bh - h) // 2, (bw - w) // 2 + w, (bh - h) // 2 + h))
    shade = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shade)
    sd.ellipse([w * 0.12, h * 0.12, w * 0.88, h * 0.56], fill=(0, 0, 0, 110))
    sd.rectangle([0, h * 0.8, w, h], fill=(0, 0, 0, 150))
    frame.alpha_composite(shade.filter(ImageFilter.GaussianBlur(70)))
    grain = grain_layers(w, h, n=1, strength=20, seed=seed)[0]
    frame.alpha_composite(grain)
    # thin inset frame, like a photo print
    d = ImageDraw.Draw(frame)
    m = int(22 * s * 1.5)
    d.rectangle([m, m, w - m, h - m], outline=(255, 250, 240, 60), width=1)
    white, soft = (255, 250, 240, 250), (255, 250, 240, 200)
    cx = w / 2
    stamp = (when or date.today()).strftime("%d . %m . %Y")
    uf = font("ui", 20)
    d.text((cx - uf.getlength(stamp) / 2, 46), stamp, font=uf, fill=soft)
    tt = sc.nfc(title)
    tf = _fit(tt, "serif_i", 116, int(w * 0.8), weight=500)
    ty = int(h * 0.24)
    tx = cx - tf.getlength(tt) / 2
    d.text((tx + 3, ty + 4), tt, font=tf, fill=(0, 0, 0, 140))
    d.text((tx, ty), tt, font=tf, fill=white)
    if subtitle:
        st = sc.nfc(subtitle)
        sf = _fit(st, "serif_i", 30, int(w * 0.6), weight=400)
        d.text((tx + tf.getlength(tt) - sf.getlength(st), ty + tf.size * 1.18), st, font=sf, fill=soft)
    if channel:
        cf = font("script", 30)
        d.text((cx - cf.getlength(sc.nfc(channel)) / 2, ty - 46), sc.nfc(channel), font=cf, fill=soft)
    # numbered tracklist, two rows along the bottom
    items = [f"{i + 1}.  {sc.nfc(t)}" for i, t in enumerate(tracks[:8])]
    if items:
        rows = [items[:4], items[4:8]] if len(items) > 4 else [items]
        lf = font("serif_i", 24, weight=400)
        y = h - 46 - 40 * len(rows)
        for row in rows:
            gap = 46
            widths = [lf.getlength(x) for x in row]
            while sum(widths) + gap * (len(row) - 1) > w * 0.86 and lf.size > 14:
                lf = font("serif_i", lf.size - 1, weight=400)
                widths = [lf.getlength(x) for x in row]
            x = cx - (sum(widths) + gap * (len(row) - 1)) / 2
            for txt, tw in zip(row, widths):
                d.text((x, y), txt, font=lf, fill=soft)
                x += tw + gap
            y += 40
    frame.convert("RGB").save(out, quality=92)
    return out


def photo_prompt(theme: str, mood_scene: str) -> str:
    """Copy-paste prompt for an image tool: a cinematic, real-looking 16:9 photo with room for the title."""
    places = {
        "mua_dem": "a rainy city street in Vietnam at night, wet asphalt reflecting warm street lights",
        "dem_sao": "a quiet rooftop in Vietnam at night under a deep blue sky, city lights far away",
        "que_huong": "a Vietnamese countryside path between rice fields at golden hour, soft haze",
        "xuan": "an old Hanoi street at Tết, yellow apricot blossoms and red lanterns, soft morning light",
        "phong_lofi": "a cosy small room by a rainy window at night, a warm desk lamp and a cup of coffee",
    }
    return (f"Cinematic film photograph, {places.get(mood_scene, places['mua_dem'])}, "
            f"a young Vietnamese couple seen from behind, mood of \"{sc.nfc(theme)}\", 35mm film look, "
            "muted colours, soft grain, shallow depth of field, wide 16:9, empty space in the upper middle for a "
            "title, no text, no logos, not a real or famous person")
