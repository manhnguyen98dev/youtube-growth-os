"""Local media engine for Milestone 5: thin wrappers around FFmpeg/ffprobe (and optional espeak-ng).

Everything here works on local files only. No network, no third-party upload. On Windows the installer
(M8) bundles ffmpeg.exe/ffprobe.exe and sets FFMPEG_PATH/FFPROBE_PATH.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from app.config import get_settings
from app.errors import AppError

LONG_RES = (1920, 1080)
SHORT_RES = (1080, 1920)
FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/arial.ttf",
]
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}


class MediaError(AppError):
    status_code = 500
    code = "media_error"


def ffmpeg() -> str:
    return get_settings().ffmpeg_path


def ffprobe() -> str:
    return get_settings().ffprobe_path


def tool_status() -> dict:
    s = get_settings()
    return {"ffmpeg": shutil.which(s.ffmpeg_path) is not None, "ffprobe": shutil.which(s.ffprobe_path) is not None,
            "espeak": shutil.which(s.espeak_path) is not None, "voice_provider": s.voice_provider}


def _run(args: list[str], timeout: int = 600) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except FileNotFoundError as e:
        raise MediaError(f"Không tìm thấy công cụ: {args[0]}. Cài FFmpeg hoặc đặt FFMPEG_PATH.", code="tool_missing") from e
    except subprocess.TimeoutExpired as e:
        raise MediaError(f"{Path(args[0]).name} quá thời gian ({timeout}s)", code="tool_timeout") from e


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class Probe:
    ok: bool
    duration: float | None = None
    width: int | None = None
    height: int | None = None
    has_video: bool = False
    has_audio: bool = False
    video_codec: str | None = None
    audio_codec: str | None = None
    format_name: str | None = None
    error: str | None = None
    raw: dict = field(default_factory=dict)


def probe(p: Path) -> Probe:
    r = _run([ffprobe(), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(p)], 60)
    if r.returncode != 0:
        return Probe(False, error=(r.stderr or "ffprobe failed").strip()[:500])
    d = json.loads(r.stdout or "{}")
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in d.get("streams", []) if s.get("codec_type") == "audio"), None)
    dur = d.get("format", {}).get("duration")
    is_still = v is not None and (v.get("codec_name") in {"png", "mjpeg", "webp", "bmp"})
    return Probe(True, duration=float(dur) if dur and not is_still else None,
                 width=v.get("width") if v else None, height=v.get("height") if v else None,
                 has_video=v is not None and not is_still, has_audio=a is not None,
                 video_codec=v.get("codec_name") if v else None, audio_codec=a.get("codec_name") if a else None,
                 format_name=d.get("format", {}).get("format_name"), raw={"streams": len(d.get("streams", []))})


def kind_for(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video_clip"
    if ext in AUDIO_EXT:
        return "audio"
    if ext in {".srt", ".vtt"}:
        return "subtitle"
    return "other"


def font_path() -> str | None:
    return next((f for f in FONT_CANDIDATES if Path(f).exists()), None)


def _esc_text(s: str) -> str:
    return s.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\u2019").replace("%", "\\%")


def _esc_path(p: Path) -> str:
    return str(p).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def wrap(text: str, width: int) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > width and cur:
            lines.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    if cur:
        lines.append(cur)
    return lines


def text_card(out: Path, text: str, res: tuple[int, int], color: str = "0x1E3A8A", subtitle: str | None = None) -> Path:
    """Local title card (solid background + wrapped text). Used as a labelled placeholder visual."""
    w, h = res
    font = font_path()
    if not font:
        raise MediaError("Không có font để vẽ chữ", code="font_missing")
    size = int(min(w, h) * 0.075)
    lines = wrap(text, max(12, int(w / size * 1.6)))[:5]
    filters = []
    total = len(lines) * int(size * 1.3)
    y0 = (h - total) // 2
    for i, ln in enumerate(lines):
        filters.append(f"drawtext=fontfile='{_esc_path(Path(font))}':text='{_esc_text(ln)}':fontcolor=white:fontsize={size}:"
                       f"x=(w-text_w)/2:y={y0 + i * int(size * 1.3)}:borderw=3:bordercolor=black@0.4")
    if subtitle:
        filters.append(f"drawtext=fontfile='{_esc_path(Path(font))}':text='{_esc_text(subtitle)}':fontcolor=white@0.85:"
                       f"fontsize={int(size * 0.45)}:x=(w-text_w)/2:y=h-{int(size * 1.6)}")
    r = _run([ffmpeg(), "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c={color}:s={w}x{h}", "-frames:v", "1",
              "-vf", ",".join(filters), str(out)], 60)
    if r.returncode != 0:
        raise MediaError(f"Không tạo được thẻ chữ: {r.stderr.strip()[:300]}")
    return out


def thumbnail(out: Path, base_image: Path | None, title: str, accent: str = "0xF59E0B") -> Path:
    """1280x720 thumbnail: your own first visual (or a solid colour) + at most 6 words on up to 2 lines."""
    font = font_path()
    words = title.split()[:6]
    lines = wrap(" ".join(words).upper(), 14 if len(words) > 3 else 24)[:2]
    size = 92 if len(lines) == 1 else 80
    src = ["-i", str(base_image)] if base_image else ["-f", "lavfi", "-i", "color=c=0x0F172A:s=1280x720"]
    band_h = 0.34 if len(lines) == 1 else 0.46
    vf = ("scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,"
          f"drawbox=x=0:y=ih*{1 - band_h}:w=iw:h=ih*{band_h}:color=black@0.6:t=fill,"
          f"drawbox=x=0:y=ih*{1 - band_h}:w=24:h=ih*{band_h}:color={accent}@1:t=fill")
    if font:
        step = int(size * 1.15)
        top = f"h*{1 - band_h}+(h*{band_h}-{step * len(lines)})/2"
        for i, ln in enumerate(lines):
            vf += (f",drawtext=fontfile='{_esc_path(Path(font))}':text='{_esc_text(ln)}':fontcolor=white:fontsize={size}:"
                   f"x=64:y={top}+{i * step}:borderw=4:bordercolor=black")
    r = _run([ffmpeg(), "-y", "-v", "error", *src, "-frames:v", "1", "-vf", vf, "-q:v", "3", str(out)], 60)
    if r.returncode != 0:
        raise MediaError(f"Không tạo được thumbnail: {r.stderr.strip()[:300]}")
    return out


def espeak_tts(out_wav: Path, text: str, lang: str) -> Path:
    s = get_settings()
    voice = {"vi": "vi", "en": "en-us"}.get((lang or "en").split("-")[0], "en-us")
    r = _run([s.espeak_path, "-v", voice, "-s", "150", "-w", str(out_wav), text], 120)
    if r.returncode != 0 or not out_wav.exists():
        raise MediaError(f"espeak-ng lỗi: {r.stderr.strip()[:300]}")
    return out_wav


def concat_audio(parts: list[Path], out: Path, gap: float = 0.35) -> list[tuple[float, float]]:
    """Concatenate WAVs with a small gap; returns [(start, end)] per part (exact section timing)."""
    times, t = [], 0.0
    inputs, filters = [], []
    for i, p in enumerate(parts):
        d = probe(p).duration or 0.0
        times.append((round(t, 3), round(t + d, 3)))
        t += d + gap
        inputs += ["-i", str(p)]
        filters.append(f"[{i}:a]aresample=48000,aformat=channel_layouts=mono,apad=pad_dur={gap}[a{i}]")
    filters.append("".join(f"[a{i}]" for i in range(len(parts))) + f"concat=n={len(parts)}:v=0:a=1[out]")
    r = _run([ffmpeg(), "-y", "-v", "error", *inputs, "-filter_complex", ";".join(filters), "-map", "[out]", str(out)], 300)
    if r.returncode != 0:
        raise MediaError(f"Ghép giọng đọc lỗi: {r.stderr.strip()[:300]}")
    return times


def srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?…])\s+|\n+", text.strip())
    return [p.strip() for p in parts if p.strip()]


def build_srt(sections: list[tuple[str, float, float]], max_chars: int = 84) -> str:
    """sections: [(text, start, end)] -> SRT cues, sentence-level, time split by character length."""
    cues, n = [], 1
    for text, start, end in sections:
        chunks: list[str] = []
        for sent in split_sentences(text):
            chunks += [" ".join(c) for c in _chunk_words(sent.split(), max_chars)]
        total = sum(len(c) for c in chunks) or 1
        t = start
        for c in chunks:
            d = (end - start) * len(c) / total
            cues.append(f"{n}\n{srt_time(t)} --> {srt_time(t + d)}\n{c}\n")
            n += 1
            t += d
    return "\n".join(cues)


def _chunk_words(words: list[str], max_chars: int) -> list[list[str]]:
    out, cur = [], []
    for w in words:
        if cur and len(" ".join(cur + [w])) > max_chars:
            out.append(cur)
            cur = [w]
        else:
            cur.append(w)
    if cur:
        out.append(cur)
    return out


@dataclass
class Segment:
    path: Path
    is_video: bool
    duration: float


def assemble(out: Path, segments: list[Segment], voice: Path | None, music: Path | None, res: tuple[int, int],
             subtitles: Path | None = None, music_db: float = -20.0) -> Path:
    """Visual segments (images held / clips trimmed) at `res`, 30 fps, voice normalised to -14 LUFS,
    optional music bed under it, optional burned-in subtitles. H.264 + AAC, faststart."""
    if not segments:
        raise MediaError("Không có hình ảnh/video để dựng", code="no_visuals")
    w, h = res
    args = [ffmpeg(), "-y", "-v", "error"]
    fl = []
    for i, sg in enumerate(segments):
        if sg.is_video:
            args += ["-stream_loop", "-1", "-t", f"{sg.duration:.3f}", "-i", str(sg.path)]
        else:
            args += ["-loop", "1", "-t", f"{sg.duration:.3f}", "-i", str(sg.path)]
        # fit inside the frame over a blurred, darkened fill of the same picture (no black bars, no cropping)
        fl.append(f"[{i}:v]fps=30,trim=duration={sg.duration:.3f},setpts=PTS-STARTPTS,split[b{i}][f{i}];"
                  f"[b{i}]scale={w // 8}:{h // 8}:force_original_aspect_ratio=increase,crop={w // 8}:{h // 8},boxblur=4:2,"
                  f"scale={w}:{h},eq=brightness=-0.12[bg{i}];"
                  f"[f{i}]scale={w}:{h}:force_original_aspect_ratio=decrease[fg{i}];"
                  f"[bg{i}][fg{i}]overlay=(W-w)/2:(H-h)/2,setsar=1,format=yuv420p[v{i}]")
    n = len(segments)
    fl.append("".join(f"[v{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[vc]")
    vlabel = "vc"
    if subtitles:
        # libass scales against a 288-px-high reference: MarginV 56 ≈ 20 % from the bottom on 9:16, 18 ≈ 6 % on 16:9
        style = "FontName=DejaVu Sans,FontSize=%d,Bold=1,Outline=2,Shadow=0,Alignment=2,MarginV=%d" % ((13, 56) if h > w else (14, 18))
        fl.append(f"[vc]subtitles='{_esc_path(subtitles)}':force_style='{style}'[vs]")
        vlabel = "vs"
    idx = n
    alabel = None
    if voice:
        args += ["-i", str(voice)]
        fl.append(f"[{idx}:a]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[voice]")
        alabel = "voice"
        idx += 1
    if music:
        args += ["-stream_loop", "-1", "-i", str(music)]
        fl.append(f"[{idx}:a]volume={music_db}dB,aresample=48000[mus]")
        if alabel:
            fl.append("[voice][mus]amix=inputs=2:duration=first:dropout_transition=2,alimiter=limit=0.89[aout]")
            alabel = "aout"
        else:
            alabel = "mus"
    total = sum(s.duration for s in segments)
    args += ["-filter_complex", ";".join(fl), "-map", f"[{vlabel}]"]
    if alabel:
        args += ["-map", f"[{alabel}]", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    args += ["-t", f"{total:.3f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
             "-r", "30", "-movflags", "+faststart", str(out)]
    r = _run(args, 1800)
    if r.returncode != 0:
        raise MediaError(f"FFmpeg dựng video lỗi: {r.stderr.strip()[-600:]}", code="assembly_failed")
    return out


def loudness(p: Path) -> dict:
    r = _run([ffmpeg(), "-v", "info", "-nostats", "-i", str(p), "-filter_complex", "ebur128=peak=true", "-f", "null", "-"], 600)
    txt = r.stderr
    i = re.findall(r"I:\s+(-?[\d.]+) LUFS", txt)
    tp = re.findall(r"Peak:\s+(-?[\d.]+|-inf) dBFS", txt)
    return {"integrated_lufs": float(i[-1]) if i else None,
            "true_peak_dbtp": (float(tp[-1]) if tp and tp[-1] != "-inf" else None)}


def black_intervals(p: Path, min_d: float = 0.5) -> list[tuple[float, float]]:
    r = _run([ffmpeg(), "-v", "info", "-nostats", "-i", str(p), "-vf", f"blackdetect=d={min_d}:pix_th=0.10",
              "-an", "-f", "null", "-"], 600)
    return [(float(a), float(b)) for a, b in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", r.stderr)]


def decode_errors(p: Path) -> list[str]:
    r = _run([ffmpeg(), "-v", "error", "-i", str(p), "-f", "null", "-"], 900)
    return [ln for ln in r.stderr.splitlines() if ln.strip()][:10]
