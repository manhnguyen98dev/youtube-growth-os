"""Music-playlist template: Suno songs from a folder -> long playlist videos + Shorts -> approval queue.

Suno has no official API, so the app never logs in to Suno or automates its website. The user creates songs
there with the prompts the app suggests and saves the files into a folder; the app does everything after that.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import subprocess
import threading
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import Conflict, NotFound, ValidationFailed
from app.models import AppSetting, PackageState, VideoPackage, Workspace
from app.models_music import MusicAsset, MusicPlaylist
from app.services import media
from app.services import cinema as cin
from app.services import scenes as sc
from app.services import packages as pk
from app.services.scope import get_scoped, get_workspace

log = logging.getLogger("growth_os.music")
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
MIN_TRACK_S = 20.0
DEFAULT_OPTIONS = {"crossfade_s": 3.0, "fps": 24, "waveform": True, "show_titles": True, "visual": "cinema", "brand": None}
AI_NOTE = "Nhạc trong video được sáng tác với sự hỗ trợ của AI (Suno). Lời bài hát và chủ đề do kênh biên soạn."

# ------------------------------------------------------------------------------------------------ presets
# Styles come from the 2026-12-03 market research (Vietnamese AI-music channels). Style text is in English
# because Suno follows English genre tags more reliably; lyrics stay Vietnamese.
PRESETS: dict[str, dict] = {
    "chill_buon": {
        "label": "Nhạc chill buồn / suy chill",
        "style": "Vietnamese sad chill ballad, soft piano, mellow lofi drums, warm bass, intimate male vocal, "
                 "slow tempo 75 bpm, late night, rain ambience, emotional",
        "exclude": "rap, edm drop, heavy metal, screaming",
        "moods": ["mưa đêm", "nhớ người cũ", "một mình", "thành phố khuya", "chia tay nhẹ nhàng", "tin nhắn chưa gửi"],
        "title_words": ["Mưa Đêm", "Người Cũ", "Chuyến Xe Cuối", "Phố Khuya", "Tin Nhắn Chưa Gửi", "Ngày Không Em",
                        "Ly Cà Phê Nguội", "Đèn Đường", "Hẹn Kiếp Sau", "Gió Mùa Về", "Ban Công", "Câu Chào Muộn"],
        "playlist_titles": ["Nhạc Chill Buồn Tâm Trạng {year} | Những Bản Nhạc Nghe Một Mình Lúc Khuya",
                            "Suy Chill Nhẹ Nhàng | {hours} Nhạc Buồn Dễ Ngủ",
                            "Nhạc Chill TikTok Buồn {year} | Nghe Là Nhớ Một Người"],
        "tags": ["nhạc chill", "nhạc chill buồn", "suy chill", "nhạc buồn", "nhạc chill tiktok", "lofi chill",
                 "nhạc nghe khi buồn", "nhạc dễ ngủ"],
    },
    "lofi_ngu": {
        "label": "Lofi dễ ngủ",
        "style": "Vietnamese lofi, soft female vocal, dreamy, vinyl crackle, slow 70 bpm, gentle keys, sleepy, calm",
        "exclude": "loud drums, rap, distortion",
        "moods": ["trước khi ngủ", "đêm yên", "ru mình", "gió đêm", "sau một ngày dài"],
        "title_words": ["Ngủ Ngon Nhé", "Đêm Yên", "Gối Mềm", "Trăng Ngoài Cửa", "Sau Một Ngày Dài", "Ru Mình",
                        "Mây Trôi", "Đèn Ngủ", "Gió Đêm", "Giấc Mơ Xanh"],
        "playlist_titles": ["Lofi Chill Dễ Ngủ {year} | {hours} Nhạc Nhẹ Nhàng Thư Giãn",
                            "Nhạc Lofi Ru Ngủ | Nghe Là Buồn Ngủ Ngay"],
        "tags": ["lofi", "lofi chill", "nhạc dễ ngủ", "nhạc ngủ", "nhạc thư giãn", "lofi việt"],
    },
    "dan_ca_lofi": {
        "label": "Dân ca lofi",
        "style": "Vietnamese folk song reimagined as lofi, dan tranh and bamboo flute, soft lofi beat, "
                 "gentle female vocal, nostalgic countryside, 80 bpm",
        "exclude": "edm, rap, rock",
        "moods": ["quê nhà", "dòng sông", "mùa gặt", "chợ quê", "mẹ"],
        "title_words": ["Bến Sông Quê", "Mùa Lúa Chín", "Cánh Cò", "Chiều Quê", "Câu Hò Xứ Nẫu", "Nhớ Mẹ",
                        "Đò Chiều", "Lũy Tre", "Mái Đình", "Gió Đồng"],
        "playlist_titles": ["Dân Ca Lofi Chill {year} | Nghe Là Nhớ Quê", "Nhạc Quê Hương Lofi | {hours} Thư Giãn"],
        "tags": ["dân ca lofi", "nhạc quê hương", "dân ca", "lofi chill", "nhạc trữ tình lofi"],
    },
    "bolero": {
        "label": "Bolero / trữ tình mới",
        "style": "Vietnamese bolero, classical guitar, soft strings, warm mature male vocal, slow rumba rhythm, "
                 "nostalgic, emotional",
        "exclude": "edm, rap, trap",
        "moods": ["xa quê", "người lính", "mưa chiều", "lỡ hẹn", "phố cũ"],
        "title_words": ["Chiều Mưa Biên Giới Mới", "Lỡ Hẹn Mùa Thu", "Phố Cũ Người Xưa", "Thư Gửi Mẹ", "Đêm Trăng Quê",
                        "Con Đường Xưa", "Mưa Chiều Ga Nhỏ", "Hẹn Mùa Hoa"],
        "playlist_titles": ["Bolero Trữ Tình Mới {year} | Nghe Hoài Không Chán",
                            "Nhạc Trữ Tình Bolero | {hours} Thư Giãn"],
        "tags": ["bolero", "nhạc trữ tình", "nhạc vàng", "bolero mới", "trữ tình"],
    },
    "xuan": {
        "label": "Nhạc xuân / Tết",
        "style": "Vietnamese Lunar New Year song, bright pop, dan tranh, festive percussion, warm vocal duet, "
                 "joyful 100 bpm, family reunion",
        "exclude": "sad, rap, heavy",
        "moods": ["về nhà ăn Tết", "mẹ đợi", "hoa mai", "giao thừa", "chúc xuân"],
        "title_words": ["Về Nhà Ăn Tết", "Mai Vàng Trước Ngõ", "Giao Thừa Bên Mẹ", "Xuân Này Con Về",
                        "Chúc Xuân Bình An", "Phố Xuân", "Đêm Ba Mươi", "Lì Xì Đầu Năm"],
        "playlist_titles": ["Nhạc Xuân {year} | Nhạc Tết Mới Nhất Nghe Là Muốn Về Nhà",
                            "Nhạc Tết Chill {year} | {hours} Nhạc Xuân Nhẹ Nhàng"],
        "tags": ["nhạc xuân", "nhạc tết", "nhạc tết mới", "nhạc xuân chill", "tết"],
    },
}


def preset(key: str | None) -> dict:
    return PRESETS.get(key or "", PRESETS["chill_buon"])


def presets_out() -> list[dict]:
    return [{"key": k, "label": v["label"]} for k, v in PRESETS.items()]


def suno_prompts(style: str, count: int = 10, theme: str | None = None) -> dict:
    """Copy-paste material for Suno's Custom mode. Lyrics are not written here (no AI key yet): Suno's own
    lyric writer or the user writes them, from the theme lines below."""
    p = preset(style)
    count = max(1, min(30, count))
    words = p["title_words"]
    moods = p["moods"]
    songs = []
    for i in range(count):
        title = words[i % len(words)] + ("" if i < len(words) else f" {i // len(words) + 1}")
        mood = moods[i % len(moods)]
        brief = f"Bài hát tiếng Việt về {theme or mood}: kể một câu chuyện nhỏ, có hình ảnh cụ thể, điệp khúc dễ nhớ."
        songs.append({"title": title, "lyrics_brief": brief,
                      "structure": "[Intro] [Verse 1] [Pre-Chorus] [Chorus] [Verse 2] [Chorus] [Bridge] [Chorus] [Outro]"})
    return {
        "style": p["style"], "exclude": p["exclude"], "songs": songs,
        "steps": [
            "Đăng nhập Suno bằng gói trả phí (bài tạo bằng gói miễn phí không được dùng để kiếm tiền).",
            "Chọn Custom. Dán phần Style vào ô Style of Music, phần Exclude vào ô Exclude Styles.",
            "Ô Lyrics: tự viết hoặc bấm Write Lyrics, dán gợi ý chủ đề ở dưới. Không dùng lời của bài hát có sẵn, không ghi tên ca sĩ thật.",
            "Đặt tên bài, bấm Create. Mỗi lần ra 2 bản: nghe và chỉ giữ bản hay, phát âm tiếng Việt đúng.",
            "Tải MP3 (hoặc WAV) vào thư mục nhạc đã chọn trong app. Muốn kèm lời: lưu file .txt cùng tên.",
        ],
    }


# ------------------------------------------------------------------------------------------------ paths
def music_dir(ws_id: int) -> Path:
    d = get_settings().media_root / f"ws{ws_id}" / "music"
    d.mkdir(parents=True, exist_ok=True)
    return d


def abs_path(rel: str) -> Path:
    return get_settings().media_root / rel


def _rel(path: Path) -> str:
    return path.resolve().relative_to(get_settings().media_root.resolve()).as_posix()


def _inbox_key(ws_id: int) -> str:
    return f"music_inbox_ws{ws_id}"


def get_inbox(s: Session, ws_id: int) -> str | None:
    row = s.get(AppSetting, _inbox_key(ws_id))
    return (row.value or {}).get("path") if row else None


def set_inbox(s: Session, ws_id: int, path: str | None) -> str | None:
    get_workspace(s, ws_id)
    if path:
        p = Path(os.path.expandvars(os.path.expanduser(path.strip().strip('"'))))
        if not p.is_dir():
            raise ValidationFailed(f"Không thấy thư mục: {p}. Tạo thư mục trước rồi dán lại đường dẫn.",
                                   code="music_folder_missing")
        path = str(p)
    row = s.get(AppSetting, _inbox_key(ws_id))
    if row is None:
        s.add(AppSetting(key=_inbox_key(ws_id), value={"path": path}))
    else:
        row.value = {"path": path}
    s.commit()
    return path


# ------------------------------------------------------------------------------------------------ import
def _clean_title(stem: str) -> str:
    t = re.sub(r"\s*\(\d+\)$", "", stem)                       # "Mưa Đêm (1)" from a second download
    t = re.sub(r"[_]+", " ", t)
    t = re.sub(r"\s*-\s*suno.*$", "", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip() or stem


def _tag_title(p: Path) -> str | None:
    r = media._run([media.ffprobe(), "-v", "error", "-show_entries", "format_tags=title", "-of",
                    "default=nw=1:nk=1", str(p)], 30)
    t = (r.stdout or "").strip().splitlines()
    return t[0].strip() if r.returncode == 0 and t and t[0].strip() else None


def import_file(s: Session, ws_id: int, src: Path, *, style: str | None = None, source: str = "suno",
                original_name: str | None = None) -> tuple[MusicAsset | None, str]:
    """Copies one file into the library. Returns (asset, outcome) with outcome imported|duplicate|skipped:<why>."""
    ext = src.suffix.lower()
    kind = "track" if ext in AUDIO_EXT else "image" if ext in IMAGE_EXT else None
    if kind is None:
        return None, "skipped:không phải file nhạc hoặc ảnh"
    sha = media.sha256_file(src)
    existing = s.scalar(select(MusicAsset).where(MusicAsset.workspace_id == ws_id, MusicAsset.sha256 == sha))
    if existing is not None:
        return existing, "duplicate"
    duration = None
    if kind == "track":
        pr = media.probe(src)
        if not pr.ok or not pr.has_audio:
            return None, "skipped:file nhạc lỗi hoặc không đọc được"
        duration = pr.duration or 0.0
        if duration < MIN_TRACK_S:
            return None, f"skipped:bài quá ngắn ({duration:.0f} giây)"
    dest_dir = music_dir(ws_id) / ("tracks" if kind == "track" else "images")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{sha[:16]}{ext}"
    shutil.copy2(src, dest)
    name = original_name or src.name
    title = (_tag_title(src) if kind == "track" else None) or _clean_title(Path(name).stem)
    lyrics = None
    side = src.with_suffix(".txt")
    if kind == "track" and side.exists():
        try:
            lyrics = side.read_text(encoding="utf-8", errors="replace")[:20000]
        except OSError:
            lyrics = None
    a = MusicAsset(workspace_id=ws_id, kind=kind, title=title[:300], style=style, lyrics=lyrics, source=source,
                   original_name=name[:400], rel_path=_rel(dest), sha256=sha, bytes=dest.stat().st_size,
                   duration_s=round(duration, 3) if duration else None)
    s.add(a)
    s.commit()
    return a, "imported"


def scan_inbox(s: Session, ws_id: int, style: str | None = None) -> dict:
    folder = get_inbox(s, ws_id)
    if not folder:
        raise ValidationFailed("Chưa chọn thư mục nhạc. Dán đường dẫn thư mục bạn lưu bài Suno, ví dụ D:\\Suno.",
                               code="music_folder_not_set")
    root = Path(folder)
    if not root.is_dir():
        raise ValidationFailed(f"Không mở được thư mục {root}", code="music_folder_missing")
    out = {"tracks": 0, "images": 0, "duplicates": 0, "skipped": []}
    aliases: dict[str, int] = {}     # same picture saved again under a song's name -> still links to that song
    files = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in AUDIO_EXT | IMAGE_EXT
                   and len(p.relative_to(root).parts) <= 3)
    known = {(n, b) for n, b in s.execute(select(MusicAsset.original_name, MusicAsset.bytes)
                                          .where(MusicAsset.workspace_id == ws_id))}
    for f in files[:2000]:
        try:
            if (f.name, f.stat().st_size) in known:      # cheap check first: no hashing on every background scan
                out["duplicates"] += 1
                continue
            a, outcome = import_file(s, ws_id, f, style=style)
        except OSError as e:          # file still being written by the browser, locked, etc.
            out["skipped"].append({"file": f.name, "reason": f"chưa đọc được ({type(e).__name__})"})
            continue
        if outcome == "duplicate":
            out["duplicates"] += 1
            if a is not None and a.kind == "image":
                aliases[sc.nfc(f.stem).lower()] = a.id
        elif outcome.startswith("skipped:"):
            out["skipped"].append({"file": f.name, "reason": outcome.split(":", 1)[1]})
        elif a is not None:
            out["tracks" if a.kind == "track" else "images"] += 1
    out["matched_images"] = match_images(s, ws_id, aliases)
    return out


def match_images(s: Session, ws_id: int, aliases: dict[str, int] | None = None) -> int:
    """A picture saved with the same name as a song (e.g. 'Mưa Đêm.mp3' + 'Mưa Đêm.jpg') becomes that song's picture."""
    rows = list(s.scalars(select(MusicAsset).where(MusicAsset.workspace_id == ws_id)))
    images = {sc.nfc(Path(a.original_name).stem).lower(): a.id for a in rows if a.kind == "image"}
    images.update(aliases or {})
    n = 0
    for a in rows:
        if a.kind == "track" and a.image_id is None:
            iid = images.get(sc.nfc(Path(a.original_name).stem).lower()) or images.get(sc.nfc(a.title).lower())
            if iid:
                a.image_id = iid
                n += 1
    if n:
        s.commit()
    return n


def scan_all_inboxes(s: Session) -> int:
    n = 0
    rows = s.scalars(select(AppSetting).where(AppSetting.key.like("music_inbox_ws%")))
    for row in list(rows):
        if not (row.value or {}).get("path"):
            continue
        ws_id = int(row.key.removeprefix("music_inbox_ws"))
        try:
            r = scan_inbox(s, ws_id)
            n += r["tracks"] + r["images"]
        except Exception as e:  # noqa: BLE001
            log.info("music inbox ws%s: %s", ws_id, type(e).__name__)
    return n


# ------------------------------------------------------------------------------------------------ library
def _use_counts(s: Session, ws_id: int) -> dict[int, int]:
    c: dict[int, int] = {}
    for ids in s.scalars(select(MusicPlaylist.track_ids).where(MusicPlaylist.workspace_id == ws_id)):
        for i in ids or []:
            c[i] = c.get(i, 0) + 1
    return c


def asset_out(a: MusicAsset, uses: int = 0) -> dict:
    return {"id": a.id, "kind": a.kind, "title": a.title, "style": a.style, "lyrics": a.lyrics, "source": a.source,
            "source_url": a.source_url, "original_name": a.original_name, "duration_s": a.duration_s,
            "bytes": a.bytes, "status": a.status, "notes": a.notes, "used_in_playlists": uses,
            "scene": a.scene, "image_id": a.image_id,
            "image_prompt": sc.illustration_prompt(a.title, a.lyrics, a.style, a.scene) if a.kind == "track" else None,
            "rights_confirmed": a.rights_confirmed_at is not None, "rights_confirmed_by": a.rights_confirmed_by,
            "rights_confirmed_at": a.rights_confirmed_at.isoformat() if a.rights_confirmed_at else None,
            "imported_at": a.imported_at.isoformat() if a.imported_at else None}


def library(s: Session, ws_id: int) -> dict:
    get_workspace(s, ws_id)
    uses = _use_counts(s, ws_id)
    rows = list(s.scalars(select(MusicAsset).where(MusicAsset.workspace_id == ws_id).order_by(MusicAsset.id.desc())))
    tracks = [asset_out(a, uses.get(a.id, 0)) for a in rows if a.kind == "track"]
    active = [t for t in tracks if t["status"] == "active"]
    return {"folder": get_inbox(s, ws_id), "tracks": tracks, "images": [asset_out(a) for a in rows if a.kind == "image"],
            "summary": {"active_tracks": len(active), "minutes": round(sum(t["duration_s"] or 0 for t in active) / 60, 1),
                        "unconfirmed": sum(1 for t in active if not t["rights_confirmed"])},
            "presets": presets_out(), "scenes": [{"key": k, "label": v} for k, v in sc.SCENES.items()],
            "ai_photos": _gemini_ready()}


def _gemini_ready() -> bool:
    from app.integrations import gemini_image
    return gemini_image.configured()


def update_asset(s: Session, ws_id: int, aid: int, fields: dict) -> MusicAsset:
    a = get_scoped(s, MusicAsset, aid, ws_id)
    for k in ("title", "style", "lyrics", "source_url", "notes", "source"):
        if k in fields and fields[k] is not None:
            setattr(a, k, str(fields[k])[:20000] if k == "lyrics" else str(fields[k])[:500])
    if fields.get("status") in ("active", "rejected"):
        a.status = fields["status"]
    if "scene" in fields:
        a.scene = fields["scene"] if fields["scene"] in sc.SCENES else None
    if "image_id" in fields:
        iid = fields["image_id"]
        if iid:
            img = get_scoped(s, MusicAsset, int(iid), ws_id)
            if img.kind != "image":
                raise ValidationFailed("Chọn một ảnh", code="not_image")
        a.image_id = int(iid) if iid else None
    s.commit()
    return a


def confirm_rights(s: Session, ws_id: int, ids: list[int], actor: str) -> int:
    """The user's own statement per song: made on a paid plan that allows commercial use, lyrics not copied."""
    if not actor or actor in ("system", "scheduler"):
        raise ValidationFailed("Chỉ bạn mới xác nhận được quyền sử dụng bài hát", code="actor_required")
    n = 0
    for a in s.scalars(select(MusicAsset).where(MusicAsset.workspace_id == ws_id, MusicAsset.id.in_(ids),
                                               MusicAsset.kind == "track")):
        if a.rights_confirmed_at is None:
            a.rights_confirmed_at = datetime.now(UTC)
            a.rights_confirmed_by = actor
            n += 1
    s.commit()
    return n


# ------------------------------------------------------------------------------------------------ playlists
def _fmt_ts(t: float) -> str:
    t = int(t)
    h, r = divmod(t, 3600)
    m, sec = divmod(r, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m:02d}:{sec:02d}"


def _tracks(s: Session, pl: MusicPlaylist) -> list[MusicAsset]:
    rows = {a.id: a for a in s.scalars(select(MusicAsset).where(MusicAsset.workspace_id == pl.workspace_id,
                                                                MusicAsset.id.in_(pl.track_ids or [])))}
    return [rows[i] for i in pl.track_ids or [] if i in rows]


def options(pl: MusicPlaylist) -> dict:
    return {**DEFAULT_OPTIONS, **(pl.options or {})}


def planned_chapters(tracks: list[MusicAsset], xf: float) -> tuple[list[dict], float]:
    out, t = [], 0.0
    for i, a in enumerate(tracks):
        out.append({"start": round(t, 2), "title": a.title, "track_id": a.id})
        t += (a.duration_s or 0) - (xf if i < len(tracks) - 1 else 0)
    return out, round(t, 2)


def _default_title(style: str | None, minutes: float) -> str:
    p = preset(style)
    hours = f"{round(minutes / 60, 1):g} Giờ".replace(".", ",") if minutes >= 50 else f"{int(minutes)} Phút"
    used = 0
    return p["playlist_titles"][used].format(year=datetime.now(UTC).year, hours=hours)


def create_playlist(s: Session, ws_id: int, *, actor: str, title: str | None = None, style: str | None = None,
                    track_ids: list[int] | None = None, target_minutes: int = 65,
                    background_id: int | None = None) -> MusicPlaylist:
    get_workspace(s, ws_id)
    if track_ids:
        ids = [a.id for a in s.scalars(select(MusicAsset).where(MusicAsset.workspace_id == ws_id,
                                                               MusicAsset.kind == "track", MusicAsset.id.in_(track_ids)))]
        ids = [i for i in track_ids if i in set(ids)]
    else:
        # auto-pick: same style first, least-used songs first, until the target length
        uses = _use_counts(s, ws_id)
        q = select(MusicAsset).where(MusicAsset.workspace_id == ws_id, MusicAsset.kind == "track",
                                     MusicAsset.status == "active")
        pool = list(s.scalars(q))
        pool.sort(key=lambda a: (0 if style and a.style == style else 1, uses.get(a.id, 0), a.id))
        ids, total = [], 0.0
        for a in pool:
            if total >= target_minutes * 60:
                break
            ids.append(a.id)
            total += a.duration_s or 0
    if not ids:
        raise ValidationFailed("Thư viện chưa có bài hát nào. Tải bài từ Suno vào thư mục nhạc rồi bấm Quét.",
                               code="no_tracks")
    pl = MusicPlaylist(workspace_id=ws_id, title="", style=style, track_ids=ids, background_id=background_id,
                       options=dict(DEFAULT_OPTIONS), created_by=actor)
    tracks = _tracks(s, pl)
    _, total = planned_chapters(tracks, DEFAULT_OPTIONS["crossfade_s"])
    pl.title = (title or _default_title(style, total / 60))[:300]
    if background_id is None:
        img = s.scalar(select(MusicAsset).where(MusicAsset.workspace_id == ws_id, MusicAsset.kind == "image",
                                                MusicAsset.status == "active").order_by(MusicAsset.id.desc()))
        pl.background_id = img.id if img else None
    s.add(pl)
    s.commit()
    return pl


def update_playlist(s: Session, ws_id: int, pid: int, body: dict) -> MusicPlaylist:
    pl = get_scoped(s, MusicPlaylist, pid, ws_id)
    if pl.status == "rendering":
        raise Conflict("Playlist đang được dựng, đợi xong rồi sửa", code="rendering")
    if body.get("title"):
        pl.title = str(body["title"])[:300]
    if "style" in body:
        pl.style = body["style"]
    if body.get("track_ids") is not None:
        valid = {a.id for a in s.scalars(select(MusicAsset).where(MusicAsset.workspace_id == ws_id,
                                                                 MusicAsset.kind == "track"))}
        ids = [int(i) for i in body["track_ids"] if int(i) in valid]
        if not ids:
            raise ValidationFailed("Playlist cần ít nhất một bài", code="no_tracks")
        pl.track_ids = ids
    if "background_id" in body:
        bid = body["background_id"]
        if bid is not None:
            get_scoped(s, MusicAsset, int(bid), ws_id)
        pl.background_id = bid
    if body.get("options"):
        o = options(pl)
        src = body["options"]
        if "crossfade_s" in src:
            o["crossfade_s"] = max(0.0, min(8.0, float(src["crossfade_s"])))
        if "fps" in src:
            o["fps"] = int(src["fps"]) if int(src["fps"]) in (15, 24, 30) else 24
        for k in ("waveform", "show_titles"):
            if k in src:
                o[k] = bool(src[k])
        if src.get("visual") in ("scenes", "cinema", "classic"):
            o["visual"] = src["visual"]
        for k in ("thumb_title", "thumb_sub"):
            if k in src:
                o[k] = (str(src[k]).strip()[:80] or None) if src[k] is not None else None
        if "brand" in src:
            o["brand"] = (str(src["brand"]).strip()[:60] or None) if src["brand"] is not None else None
        pl.options = o
    if body.get("seo") is not None:
        seo = dict(pl.seo or {})
        for k in ("title", "description"):
            if body["seo"].get(k) is not None:
                seo[k] = str(body["seo"][k])[:5000]
        if body["seo"].get("tags") is not None:
            seo["tags"] = [str(t)[:60] for t in body["seo"]["tags"]][:30]
        pl.seo = seo
    s.commit()
    return pl


def signature(s: Session, pl: MusicPlaylist) -> str:
    bg = s.get(MusicAsset, pl.background_id) if pl.background_id else None
    o = options(pl)
    blob = "|".join([",".join(a.sha256 for a in _tracks(s, pl)), ",".join(a.title for a in _tracks(s, pl)),
                     ",".join(f"{a.scene}:{a.image_id}" for a in _tracks(s, pl)), brand(s, pl) or "",
                     bg.sha256 if bg else "-", repr(sorted(o.items())), pl.title])
    return hashlib.sha256(blob.encode()).hexdigest()


def build_seo(s: Session, pl: MusicPlaylist) -> dict:
    p = preset(pl.style)
    ws = s.get(Workspace, pl.workspace_id)
    chapters = pl.chapters or planned_chapters(_tracks(s, pl), options(pl)["crossfade_s"])[0]
    lines = [pl.title, "", f"Danh sách {len(chapters)} bài trong video:"]
    lines += [f"{_fmt_ts(c['start'])} {c['title']}" for c in chapters]
    lines += ["", AI_NOTE, f"Kênh: {ws.name if ws else ''}".strip(), "",
              " ".join("#" + re.sub(r"\s+", "", t) for t in p["tags"][:4])]
    auto = {"title": pl.title[:100], "description": "\n".join(lines)[:5000], "tags": p["tags"]}
    user = pl.seo or {}
    return {**auto, **{k: v for k, v in user.items() if v}}


def playlist_out(s: Session, pl: MusicPlaylist) -> dict:
    tracks = _tracks(s, pl)
    o = options(pl)
    chapters, total = planned_chapters(tracks, o["crossfade_s"])
    stale = pl.status in ("rendered", "submitted") and pl.render_signature != signature(s, pl)
    pkg = s.get(VideoPackage, pl.package_id) if pl.package_id else None
    return {"id": pl.id, "title": pl.title, "style": pl.style, "status": pl.status, "progress": pl.progress,
            "error": pl.error, "options": o, "background_id": pl.background_id,
            "tracks": [asset_out(a) for a in tracks], "track_ids": [a.id for a in tracks],
            "planned_duration_s": total, "duration_s": pl.duration_s,
            "chapters": pl.chapters if pl.status in ("rendered", "submitted") and not stale else chapters,
            "render_url": f"/api/workspaces/{pl.workspace_id}/music/playlists/{pl.id}/file/video" if pl.render_rel else None,
            "thumbnail_url": f"/api/workspaces/{pl.workspace_id}/music/playlists/{pl.id}/file/thumbnail" if pl.thumbnail_rel else None,
            "stale": stale, "seo": build_seo(s, pl),
            "rights_missing": [a.title for a in tracks if a.rights_confirmed_at is None],
            "shorts": [{**x, "url": f"/api/workspaces/{pl.workspace_id}/music/playlists/{pl.id}/file/short-{i}"}
                       for i, x in enumerate(pl.shorts or [])],
            "package_id": pl.package_id, "package_state": pkg.state.value if pkg else None,
            "photo_prompt": cin.photo_prompt(pl.title.split("|")[0].strip(),
                                             sc.pick_scene(pl.title + " " + " ".join(a.title for a in tracks[:6]), None,
                                                           pl.style, 0)),
            "created_at": pl.created_at.isoformat() if pl.created_at else None}


def list_playlists(s: Session, ws_id: int) -> list[dict]:
    get_workspace(s, ws_id)
    return [playlist_out(s, p) for p in s.scalars(select(MusicPlaylist).where(MusicPlaylist.workspace_id == ws_id)
                                                     .order_by(MusicPlaylist.id.desc()))]


def delete_playlist(s: Session, ws_id: int, pid: int) -> None:
    pl = get_scoped(s, MusicPlaylist, pid, ws_id)
    if pl.status == "rendering":
        raise Conflict("Playlist đang được dựng", code="rendering")
    if pl.package_id:
        raise Conflict("Playlist đã gửi duyệt nên không xoá được; huỷ trong Hàng chờ duyệt", code="submitted")
    shutil.rmtree(_pl_dir(pl), ignore_errors=True)
    s.delete(pl)
    s.commit()


# ------------------------------------------------------------------------------------------------ rendering
def _pl_dir(pl: MusicPlaylist) -> Path:
    d = music_dir(pl.workspace_id) / "playlists" / f"pl{pl.id}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _popen_kwargs() -> dict:
    return {"creationflags": 0x08000000} if os.name == "nt" else {}       # CREATE_NO_WINDOW


def _run_with_progress(args: list[str], total_s: float, on_progress) -> None:
    """Runs ffmpeg with -progress on stdout; calls on_progress(0..1) at most every few seconds."""
    proc = subprocess.Popen([*args[:1], "-progress", "pipe:1", "-nostats", *args[1:]], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", **_popen_kwargs())
    err_lines: list[str] = []

    def drain() -> None:
        for ln in proc.stderr:            # keep stderr flowing so ffmpeg never blocks on a full pipe
            err_lines.append(ln)
            del err_lines[:-40]
    t = threading.Thread(target=drain, daemon=True)
    t.start()
    last = 0.0
    for ln in proc.stdout:
        if ln.startswith("out_time_us=") or ln.startswith("out_time_ms="):
            try:
                us = int(ln.split("=", 1)[1])
            except ValueError:
                continue
            frac = min(0.999, us / 1e6 / max(total_s, 1))
            if frac - last >= 0.01:
                last = frac
                on_progress(frac)
    proc.wait()
    t.join(timeout=5)
    if proc.returncode != 0:
        raise media.MediaError("FFmpeg lỗi: " + "".join(err_lines)[-600:], code="music_render_failed")


def _background(s: Session, pl: MusicPlaylist, d: Path) -> Path:
    bg = s.get(MusicAsset, pl.background_id) if pl.background_id else None
    if bg and abs_path(bg.rel_path).exists():
        return abs_path(bg.rel_path)
    card = d / "background.png"
    media.text_card(card, pl.title, media.LONG_RES, color="0x1F2937")
    return card


def build_audio(tracks: list[Path], out: Path, xf: float, total_s: float, on_progress=lambda f: None) -> None:
    args = [media.ffmpeg(), "-y", "-v", "error"]
    for p in tracks:
        args += ["-i", str(p)]
    fl = [f"[{i}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[s{i}]" for i in range(len(tracks))]
    cur = "s0"
    for i in range(1, len(tracks)):
        nxt = f"x{i}"
        if xf > 0:
            fl.append(f"[{cur}][s{i}]acrossfade=d={xf}:c1=tri:c2=tri[{nxt}]")
        else:
            fl.append(f"[{cur}][s{i}]concat=n=2:v=0:a=1[{nxt}]")
        cur = nxt
    fl.append(f"[{cur}]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[aout]")
    args += ["-filter_complex", ";".join(fl), "-map", "[aout]", "-c:a", "aac", "-b:a", "192k", str(out)]
    _run_with_progress(args, total_s, on_progress)


def build_video(bg: Path, audio: Path, out: Path, chapters: list[dict], total_s: float, o: dict,
                res: tuple[int, int] = media.LONG_RES, on_progress=lambda f: None) -> None:
    w, h = res
    fps = int(o.get("fps", 24))
    font = media.font_path()
    # Scale the picture once and repeat that single decoded frame (3x faster than re-reading it every frame).
    still = out.with_name(out.stem + "-bg.png")
    r = media._run([media.ffmpeg(), "-y", "-v", "error", "-i", str(bg), "-frames:v", "1", "-vf",
                    f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1", str(still)], 120)
    if r.returncode != 0:
        raise media.MediaError(f"Ảnh nền lỗi: {r.stderr.strip()[-300:]}", code="background_failed")
    fl = [f"[0:v]loop=loop=-1:size=1:start=0,fps={fps},setpts=N/{fps}/TB,format=yuv420p[bg]"]
    cur = "bg"
    if o.get("waveform", True):
        wh = int(h * 0.16)
        fl.append(f"[1:a]aformat=channel_layouts=mono,showwaves=s={w}x{wh}:mode=cline:scale=sqrt:rate={fps}:colors=white@0.7[wv]")
        fl.append(f"[{cur}][wv]overlay=0:H-h-{int(h * 0.04)}:shortest=1[v1]")
        cur = "v1"
    if o.get("show_titles", True) and font and chapters:
        draws = []
        size = int(h * 0.04)
        for i, c in enumerate(chapters):
            end = chapters[i + 1]["start"] if i + 1 < len(chapters) else total_s + 1
            txt = media._esc_text(f"♪ {c['title']}")
            draws.append(f"drawtext=fontfile='{media._esc_path(Path(font))}':text='{txt}':fontcolor=white:"
                          f"fontsize={size}:x={int(w * 0.04)}:y={int(h * 0.06)}:borderw=3:bordercolor=black@0.5:"
                          f"enable='between(t,{c['start']:.2f},{end:.2f})'")
        fl.append(f"[{cur}]" + ",".join(draws) + "[v2]")
        cur = "v2"
    args = [media.ffmpeg(), "-y", "-v", "error", "-i", str(still), "-i", str(audio),
            "-filter_complex", ";".join(fl), "-map", f"[{cur}]", "-map", "1:a",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-r", str(fps),
            "-g", str(fps * 4), "-c:a", "copy", "-t", f"{total_s:.3f}", "-movflags", "+faststart", str(out)]
    try:
        _run_with_progress(args, total_s, on_progress)
    finally:
        still.unlink(missing_ok=True)


# ------------------------------------------------------------------------------------------------ scenes
SCENE_VERSION = "s3"          # bump when drawing code changes so cached loop clips are rebuilt


def brand(s: Session, pl: MusicPlaylist) -> str | None:
    """Channel name shown in the video: the user's choice, else the connected channel's title."""
    o = pl.options or {}
    if o.get("brand"):
        return o["brand"]
    from app.models import ChannelAuthorization
    auth = s.scalar(select(ChannelAuthorization).where(ChannelAuthorization.workspace_id == pl.workspace_id)
                    .order_by(ChannelAuthorization.id.desc()))
    title = getattr(auth, "channel_title", None) if auth else None
    if title and not title.startswith("[MOCK]"):
        return title
    return None


def _image_path(s: Session, a: MusicAsset) -> Path | None:
    if not a.image_id:
        return None
    img = s.get(MusicAsset, a.image_id)
    p = abs_path(img.rel_path) if img and img.kind == "image" else None
    return p if p and p.exists() else None


def scene_plan(s: Session, pl: MusicPlaylist, tracks: list[MusicAsset]) -> list[dict]:
    plan, prev = [], None
    pbg = s.get(MusicAsset, pl.background_id) if pl.background_id else None
    pbg_path = abs_path(pbg.rel_path) if pbg and pbg.kind == "image" and abs_path(pbg.rel_path).exists() else None
    cinema = options(pl).get("visual") == "cinema"
    for i, a in enumerate(tracks):
        key = a.scene or sc.pick_scene(a.title, a.lyrics, a.style or pl.style, i)
        if key == prev and not a.scene and a.image_id is None:      # avoid the same scenery twice in a row
            rot = [k for k in sc.SCENES if k != prev and k != "xuan"]
            key = rot[(a.id + i) % len(rot)]
        prev = key
        img = _image_path(s, a)
        sha = s.get(MusicAsset, a.image_id).sha256 if img else None
        if img is None and cinema and pbg_path:               # 'Điện ảnh': the playlist photo behind every song
            img, sha = pbg_path, pbg.sha256
        plan.append({"track_id": a.id, "scene": key, "seed": a.id * 7919 + pl.id * 31, "image": img, "image_sha": sha})
    return plan


def _loop_clip(d: Path, p: dict, *, title: str, brand_name: str | None, index: int | None, total: int | None,
               w: int, h: int, fps: int, vertical: bool = False, tagline: str | None = None,
               look: str = "scenes", song_s: float | None = None):
    key = hashlib.sha1("|".join(map(str, [SCENE_VERSION, look, p["scene"], p["seed"], p["image_sha"], title, brand_name,
                                          index, total, w, h, fps, vertical, tagline, song_s,
                                          datetime.now().date() if look == "cinema" else ""])).encode()).hexdigest()[:16]
    out = d / "loops" / f"{key}.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    if look == "cinema":
        cargs = dict(title=title, channel=brand_name, index=index, total=total, song_s=song_s, vertical=vertical,
                     tagline=tagline)
        if out.exists():
            return out, cin.draw_overlay(w, h, **cargs)[1]
        tmp = out.with_suffix(".part.mp4")
        bar = cin.render_loop(tmp, image=p["image"], scene=p["scene"], w=w, h=h, fps=fps, seed=p["seed"], **cargs)
        tmp.replace(out)
        return out, bar
    card_args = dict(title=title, channel=brand_name, index=index, total=total, vertical=vertical, tagline=tagline)
    if out.exists():
        light = p["scene"] == "xuan" and p["image"] is None
        _, card = sc.draw_overlay(w, h, light=light, **card_args)
        return out, card
    tmp = out.with_suffix(".part.mp4")
    card = sc.render_loop(tmp, scene=p["scene"], w=w, h=h, fps=fps, seed=p["seed"], image=p["image"], **card_args)
    tmp.replace(out)
    return out, card


def _player_filters(cur: str, bar: cin.Bar, chapters: list[dict], durations: list[float], fps: int, knob_idx: int) -> list[str]:
    """Moving parts of the player for the whole video: progress fill, knob and elapsed time of the current song."""
    def prog(c: dict, dur: float) -> str:
        return f"min(1,(t-{c['start']:.3f})/{max(1.0, dur):.3f})"
    expr = prog(chapters[0], durations[0])
    for c, dur in list(zip(chapters, durations))[1:]:       # latest start that has passed wins
        expr = f"if(gte(t,{c['start']:.3f}),{prog(c, dur)},{expr})"
    fl = [f"color=c=black@0.0:s={bar.w}x{bar.h}:r={fps},format=rgba[pbc]",
          f"color=c=0xFFF6E6:s={bar.w}x{bar.h}:r={fps},format=rgba[pbf]",
          f"[pbc][pbf]overlay=x='-{bar.w}+{bar.w}*({expr})':y=0:eval=frame[pb]",
          f"[{cur}][pb]overlay={bar.x}:{bar.y}:shortest=0:eof_action=pass[pv1]",
          f"[{knob_idx}:v]format=rgba,loop=loop=-1:size=1:start=0[kn]",
          f"[pv1][kn]overlay=x='{bar.x}-{bar.knob}/2+{bar.w}*({expr})':y={bar.y}+{bar.h}/2-{bar.knob}/2:eval=frame[pv2]"]
    font = cin.sc.ASSETS / "BeVietnamPro-SemiBold.ttf"
    draws = []
    for i, c in enumerate(chapters):
        a = c["start"]
        b = chapters[i + 1]["start"] if i + 1 < len(chapters) else 1e9
        txt = (f"%{{eif\\:floor((t-{a:.3f})/60)\\:d\\:2}}\\:%{{eif\\:mod(floor(t-{a:.3f}),60)\\:d\\:2}}")
        draws.append(f"drawtext=fontfile='{media._esc_path(font)}':text='{txt}':fontcolor=0xFFFAF0@0.67:"
                     f"fontsize={bar.time_size}:x={bar.time_x}-text_w:y={bar.time_y}:"
                     f"enable='between(t,{a:.3f},{b:.3f})'")
    fl.append("[pv2]" + ",".join(draws) + "[pv3]")
    return fl


def build_scene_video(loops: list[Path], card, audio: Path, out: Path, chapters: list[dict], durations: list[float],
                      xf: float, total_s: float, o: dict, on_progress=lambda f: None) -> None:
    fps = int(o.get("fps", 24))
    args = [media.ffmpeg(), "-y", "-v", "error"]
    for lp, dur in zip(loops, durations):
        args += ["-stream_loop", "-1", "-t", f"{dur + 0.5:.3f}", "-i", str(lp)]
    n = len(loops)
    args += ["-i", str(audio)]
    fl = [f"[{i}:v]trim=duration={durations[i]:.3f},setpts=PTS-STARTPTS,fps={fps},format=yuv420p[c{i}]" for i in range(n)]
    cur = "c0"
    for i in range(1, n):
        nxt = f"x{i}"
        if xf > 0:
            fl.append(f"[{cur}][c{i}]xfade=transition=fade:duration={xf:.3f}:offset={chapters[i]['start']:.3f}[{nxt}]")
        else:
            fl.append(f"[{cur}][c{i}]concat=n=2:v=1:a=0[{nxt}]")
        cur = nxt
    if isinstance(card, cin.Bar):
        knob = out.with_name(out.stem + "-knob.png")
        cin.knob_png(knob, card.knob)
        args += ["-i", str(knob)]
        fl += _player_filters(cur, card, chapters, durations, fps, n + 1)
        cur = "pv3"
    elif o.get("waveform", True):
        wx, wy, ww, wh = card.wave
        fl.append(f"[{n}:a]aformat=channel_layouts=mono,showwaves=s={ww}x{wh}:mode=cline:scale=sqrt:rate={fps}:"
                  f"colors=0xFFD58A@0.9[wv]")
        fl.append(f"[{cur}][wv]overlay={wx}:{wy}:shortest=1[vw]")
        cur = "vw"
    args += ["-filter_complex", ";".join(fl), "-map", f"[{cur}]", "-map", f"{n}:a",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "24" if isinstance(card, cin.Bar) else "22", "-pix_fmt", "yuv420p", "-r", str(fps),
             "-g", str(fps * 4), "-c:a", "copy", "-t", f"{total_s:.3f}", "-movflags", "+faststart", str(out)]
    try:
        _run_with_progress(args, total_s, on_progress)
    finally:
        out.with_name(out.stem + "-knob.png").unlink(missing_ok=True)


def _render_sync(s: Session, pl: MusicPlaylist) -> None:
    tracks = _tracks(s, pl)
    if not tracks:
        raise ValidationFailed("Playlist không có bài nào", code="no_tracks")
    missing = [a.title for a in tracks if not abs_path(a.rel_path).exists()]
    if missing:
        raise ValidationFailed(f"Thiếu file nhạc: {', '.join(missing[:3])}", code="track_file_missing")
    o = options(pl)
    xf = min(o["crossfade_s"], min((a.duration_s or 0) for a in tracks) / 3)
    chapters, total = planned_chapters(tracks, xf)
    d = _pl_dir(pl)
    n = (pl.render_count or 0) + 1

    def prog(base: float, span: float):
        def f(x: float) -> None:
            pl.progress = round(base + span * x, 3)
            s.commit()
        return f
    audio = d / f"audio-r{n}.m4a"
    build_audio([abs_path(a.rel_path) for a in tracks], audio, xf, total, prog(0.0, 0.25))
    real = media.probe(audio).duration or total
    out = d / f"playlist-r{n}.mp4"
    thumb = d / f"thumbnail-r{n}.jpg"
    look = o.get("visual", "scenes")
    if look in ("scenes", "cinema"):
        plan = scene_plan(s, pl, tracks)
        bname = brand(s, pl)
        loops, card = [], None
        for i, (a, p) in enumerate(zip(tracks, plan)):
            lp, card = _loop_clip(d, p, title=a.title, brand_name=bname, index=i + 1, total=len(tracks),
                                  w=media.LONG_RES[0], h=media.LONG_RES[1], fps=int(o.get("fps", 24)),
                                  look=look, song_s=a.duration_s)
            loops.append(lp)
            prog(0.25, 0.2)((i + 1) / len(tracks))
        durations = [(a.duration_s or 0) for a in tracks]
        durations[-1] = max(durations[-1], real - chapters[-1]["start"])
        build_scene_video(loops, card, audio, out, chapters, durations, xf, real, o, on_progress=prog(0.45, 0.53))
        bg_img = s.get(MusicAsset, pl.background_id) if pl.background_id else None
        if look == "cinema":
            cin.thumbnail(thumb, image=abs_path(bg_img.rel_path) if bg_img else plan[0]["image"], scene=plan[0]["scene"],
                          seed=plan[0]["seed"], title=o.get("thumb_title") or tracks[0].title,
                          subtitle=o.get("thumb_sub") or "..." + pl.title.split("|")[0].strip().lower(),
                          tracks=[a.title for a in tracks], channel=bname)
        else:
            sc.thumbnail(thumb, scene=plan[0]["scene"], seed=plan[0]["seed"], title=pl.title, channel=bname,
                         image=abs_path(bg_img.rel_path) if bg_img else plan[0]["image"])
        pl.chapters = [{**c, "scene": p["scene"]} for c, p in zip(chapters, plan)]
    else:
        bg = _background(s, pl, d)
        build_video(bg, audio, out, chapters, real, o, on_progress=prog(0.25, 0.72))
        media.thumbnail(thumb, bg, pl.title.split("|")[0].strip())
        pl.chapters = chapters
    for old in d.glob("*-r*.*"):                       # keep only the newest render
        if not old.name.endswith(f"-r{n}{old.suffix}"):
            old.unlink(missing_ok=True)
    audio.unlink(missing_ok=True)
    pl.render_rel, pl.render_sha256 = _rel(out), media.sha256_file(out)
    pl.thumbnail_rel = _rel(thumb)
    pl.duration_s = round(media.probe(out).duration or real, 2)
    pl.render_count = n
    pl.render_signature = signature(s, pl)
    pl.shorts = []
    pl.status, pl.progress, pl.error = "rendered", 1.0, None
    s.commit()


def render(s: Session, ws_id: int, pid: int, *, background: bool = True) -> MusicPlaylist:
    pl = get_scoped(s, MusicPlaylist, pid, ws_id)
    if pl.status == "rendering":
        raise Conflict("Playlist đang được dựng", code="rendering")
    if pl.package_id:
        pkg = s.get(VideoPackage, pl.package_id)
        if pkg and pkg.state not in (PackageState.draft, PackageState.production_in_progress, PackageState.qa_passed,
                                     PackageState.awaiting_approval, PackageState.approval_expired,
                                     PackageState.rejected, PackageState.changes_requested):
            raise Conflict("Video này đã tải lên YouTube, tạo playlist mới thay vì dựng lại", code="already_uploaded")
    pl.status, pl.progress, pl.error = "rendering", 0.0, None
    s.commit()
    if not background:
        _guarded_render(s, pl.id)
        s.refresh(pl)
        return pl
    threading.Thread(target=_render_thread, args=(pl.id,), name=f"music-render-{pl.id}", daemon=True).start()
    return pl


def _guarded_render(s: Session, pid: int) -> None:
    pl = s.get(MusicPlaylist, pid)
    try:
        _render_sync(s, pl)
    except Exception as e:  # noqa: BLE001 — the user sees the reason in the app
        s.rollback()
        pl = s.get(MusicPlaylist, pid)
        pl.status = "failed"
        pl.error = getattr(e, "message", None) or str(e)[:1000] or type(e).__name__
        s.commit()
        log.warning("music render %s failed: %s", pid, type(e).__name__)


def _render_thread(pid: int) -> None:
    from app.db import get_session
    s = next(get_session())
    try:
        _guarded_render(s, pid)
    finally:
        s.close()


def make_shorts(s: Session, ws_id: int, pid: int, count: int = 3, seconds: int = 30) -> MusicPlaylist:
    """Vertical 9:16 clips of the strongest part of a few songs (from ~35 % in, where the chorus usually is)."""
    pl = get_scoped(s, MusicPlaylist, pid, ws_id)
    if pl.status not in ("rendered", "submitted"):
        raise Conflict("Dựng playlist trước rồi mới cắt Shorts", code="not_rendered")
    tracks = [a for a in _tracks(s, pl) if (a.duration_s or 0) >= seconds + 10][:max(1, min(6, count))]
    d = _pl_dir(pl)
    look = options(pl).get("visual", "scenes")
    scenes_on = look in ("scenes", "cinema")
    bg = None if scenes_on else _background(s, pl, d)
    plan = {p["track_id"]: p for p in scene_plan(s, pl, _tracks(s, pl))} if scenes_on else {}
    bname = brand(s, pl) if scenes_on else None
    font = media.font_path()
    out = []
    for i, a in enumerate(tracks):
        start = round(min(max(0.0, (a.duration_s or 0) * 0.35), (a.duration_s or 0) - seconds - 2), 2)
        dst = d / f"short-{i}-r{pl.render_count}.mp4"
        w, h = media.SHORT_RES
        if scenes_on:
            lp, card = _loop_clip(d, plan[a.id], title=a.title, brand_name=bname, index=None, total=None, w=w, h=h,
                                  fps=30, vertical=True, tagline="Nghe trọn playlist trên kênh", look=look,
                                  song_s=float(seconds) if look == "cinema" else None)
            fl = [f"[0:v]fps=30,format=yuv420p[bg]",
                  f"[1:a]atrim=start={start}:duration={seconds},asetpts=PTS-STARTPTS,afade=t=in:d=1,"
                  f"afade=t=out:st={seconds - 2}:d=2,loudnorm=I=-14:TP=-1.5,aresample=48000,asplit=2[ao][aw]"]
            if isinstance(card, cin.Bar):
                fl[1] = fl[1].replace("asplit=2[ao][aw]", "anull[ao]")
                fl += [f"color=c=black@0.0:s={card.w}x{card.h}:r=30,format=rgba[pbc]",
                       f"color=c=0xFFF6E6:s={card.w}x{card.h}:r=30,format=rgba[pbf]",
                       f"[pbc][pbf]overlay=x='-{card.w}+{card.w}*min(1,t/{seconds})':y=0:eval=frame[pb]",
                       f"[bg][pb]overlay={card.x}:{card.y}[v1]"]
            else:
                wx, wy, ww, wh = card.wave
                fl += [f"[aw]aformat=channel_layouts=mono,showwaves=s={ww}x{wh}:mode=cline:scale=sqrt:rate=30:colors=0xFFD58A@0.9[wv]",
                       f"[bg][wv]overlay={wx}:{wy}:shortest=1[v1]"]
            r = media._run([media.ffmpeg(), "-y", "-v", "error", "-stream_loop", "-1", "-t", str(seconds + 1), "-i", str(lp),
                            "-i", str(abs_path(a.rel_path)), "-filter_complex", ";".join(fl), "-map", "[v1]",
                            "-map", "[ao]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                            "-r", "30", "-c:a", "aac", "-b:a", "192k", "-t", str(seconds), "-movflags", "+faststart",
                            str(dst)], 600)
            if r.returncode != 0:
                raise media.MediaError(f"Cắt Shorts lỗi: {r.stderr.strip()[-400:]}", code="short_failed")
            prev = next((x for x in pl.shorts or [] if x.get("track_id") == a.id), {})
            out.append({"track_id": a.id, "title": a.title, "start": start, "seconds": seconds, "rel": _rel(dst),
                        "sha256": media.sha256_file(dst), "package_id": prev.get("package_id")})
            continue
        fl = [f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,format=yuv420p[bg]",
              f"[1:a]atrim=start={start}:duration={seconds},asetpts=PTS-STARTPTS,afade=t=in:d=1,"
              f"afade=t=out:st={seconds - 2}:d=2,loudnorm=I=-14:TP=-1.5,aresample=48000,asplit=2[ao][aw]",
              f"[aw]aformat=channel_layouts=mono,showwaves=s={w}x260:mode=cline:rate=30:colors=white,format=rgba,"
              f"colorchannelmixer=aa=0.6[wv]", "[bg][wv]overlay=0:H-h-420[v1]"]
        cur = "v1"
        if font:
            lines = media.wrap(a.title, 18)[:2]
            draws = [f"drawtext=fontfile='{media._esc_path(Path(font))}':text='{media._esc_text(ln)}':fontcolor=white:"
                     f"fontsize=76:x=(w-text_w)/2:y={300 + k * 96}:borderw=4:bordercolor=black@0.6"
                     for k, ln in enumerate(lines)]
            draws.append(f"drawtext=fontfile='{media._esc_path(Path(font))}':text='{media._esc_text('Nghe trọn playlist trên kênh')}':"
                         f"fontcolor=white@0.9:fontsize=44:x=(w-text_w)/2:y=h-300:borderw=3:bordercolor=black@0.5")
            fl.append("[v1]" + ",".join(draws) + "[v2]")
            cur = "v2"
        r = media._run([media.ffmpeg(), "-y", "-v", "error", "-loop", "1", "-framerate", "30", "-i", str(bg),
                        "-i", str(abs_path(a.rel_path)), "-filter_complex", ";".join(fl), "-map", f"[{cur}]",
                        "-map", "[ao]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
                        "-r", "30", "-c:a", "aac", "-b:a", "192k", "-t", str(seconds), "-movflags", "+faststart",
                        str(dst)], 600)
        if r.returncode != 0:
            raise media.MediaError(f"Cắt Shorts lỗi: {r.stderr.strip()[-400:]}", code="short_failed")
        prev = next((x for x in pl.shorts or [] if x.get("track_id") == a.id), {})
        out.append({"track_id": a.id, "title": a.title, "start": start, "seconds": seconds, "rel": _rel(dst),
                    "sha256": media.sha256_file(dst), "package_id": prev.get("package_id")})
    for old in d.glob("short-*"):
        if old.name not in {Path(x["rel"]).name for x in out}:
            old.unlink(missing_ok=True)
    pl.shorts = out
    s.commit()
    return pl


def generate_photos(s: Session, ws_id: int, pid: int, *, count: int = 2, prompt: str | None = None) -> list[MusicAsset]:
    """Makes `count` playlist photos with Gemini (costs money per image) and adds them to the library."""
    import tempfile

    from app.integrations import gemini_image
    pl = get_scoped(s, MusicPlaylist, pid, ws_id)
    text = (prompt or "").strip() or playlist_out(s, pl)["photo_prompt"]
    made: list[MusicAsset] = []
    for i in range(max(1, min(4, count))):
        data, mime, _model = gemini_image.generate(text)
        ext = ".jpg" if "jpeg" in mime else ".webp" if "webp" in mime else ".png"
        name = f"AI {pl.title.split('|')[0].strip()[:60]} {datetime.now().strftime('%H%M%S')}-{i + 1}{ext}"
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td) / f"img{ext}"
            tmp.write_bytes(data)
            a, _outcome = import_file(s, ws_id, tmp, source="gemini", original_name=name)
        if a is not None:
            if not a.notes:
                a.notes = f"Tạo bằng Gemini. Prompt: {text[:1500]}"
                s.commit()
            made.append(a)
    return made


# ------------------------------------------------------------------------------------------------ approval
def _require_rights(tracks: list[MusicAsset]) -> None:
    missing = [a.title for a in tracks if a.rights_confirmed_at is None]
    if missing:
        raise Conflict("Cần xác nhận quyền sử dụng cho các bài: " + ", ".join(missing[:5])
                       + (" …" if len(missing) > 5 else "")
                       + ". Vào thư viện, chọn bài và bấm 'Tôi xác nhận đã tạo bằng gói trả phí'.",
                       code="rights_not_confirmed")


def _send_package(s: Session, ws_id: int, package_id: int | None, *, working_title: str, fmt: str, actor: str,
                  data: pk.VersionInput, warnings: list[str]) -> VideoPackage:
    if package_id is None:
        pkg = pk.create_package(s, workspace_id=ws_id, working_title=working_title, content_format=fmt, actor=actor)
    else:
        pkg = s.get(VideoPackage, package_id)
    try:
        pk.add_version(s, workspace_id=ws_id, package_id=pkg.id, data=data, actor=actor)
    except Conflict as e:
        if e.code != "no_change":
            raise
    s.refresh(pkg)
    if pkg.state in (PackageState.approval_expired, PackageState.changes_requested, PackageState.rejected):
        try:
            pk.transition(s, workspace_id=ws_id, package_id=pkg.id, to=PackageState.production_in_progress, actor=actor)
        except Exception:  # noqa: BLE001 — not every state allows it; the queue shows the real state
            pass
        s.refresh(pkg)
    if pkg.state in (PackageState.draft, PackageState.production_in_progress):
        if pkg.state == PackageState.draft:
            pk.transition(s, workspace_id=ws_id, package_id=pkg.id, to=PackageState.production_in_progress, actor=actor)
            s.refresh(pkg)
        pk.record_qa(s, workspace_id=ws_id, package_id=pkg.id, passed=True, warnings=warnings, actor=actor)
        s.refresh(pkg)
    if pkg.state == PackageState.qa_passed:
        pk.submit_for_approval(s, workspace_id=ws_id, package_id=pkg.id, actor=actor)
        s.refresh(pkg)
    return pkg


def submit(s: Session, ws_id: int, pid: int, actor: str) -> MusicPlaylist:
    pl = get_scoped(s, MusicPlaylist, pid, ws_id)
    if pl.status not in ("rendered", "submitted") or not pl.render_rel:
        raise Conflict("Dựng playlist trước khi gửi duyệt", code="not_rendered")
    if pl.render_signature != signature(s, pl):
        raise Conflict("Playlist đã thay đổi sau lần dựng gần nhất. Dựng lại rồi gửi duyệt.", code="stale_render")
    tracks = _tracks(s, pl)
    _require_rights(tracks)
    seo = build_seo(s, pl)
    ws = get_workspace(s, ws_id)
    warnings = []
    if (pl.duration_s or 0) < 8 * 60:
        warnings.append("Video ngắn hơn 8 phút: YouTube không cho chèn quảng cáo giữa video.")
    if len({a.id for a in tracks}) < len(tracks):
        warnings.append("Có bài lặp lại trong cùng playlist.")
    data = pk.VersionInput(title=seo["title"][:100], description=seo["description"], tags=seo["tags"],
                           category_id="10", language=ws.language, video_asset_ref=pl.render_rel,
                           video_asset_sha256=pl.render_sha256, thumbnail_asset_ref=pl.thumbnail_rel,
                           thumbnail_asset_sha256=media.sha256_file(abs_path(pl.thumbnail_rel)) if pl.thumbnail_rel else None,
                           synthetic_media_disclosure=True, evidence_links=[a.source_url for a in tracks if a.source_url])
    pkg = _send_package(s, ws_id, pl.package_id, working_title=pl.title, fmt="long_form_candidate", actor=actor,
                        data=data, warnings=warnings)
    pl.package_id = pkg.id
    pl.status = "submitted"
    s.commit()
    return pl


def submit_short(s: Session, ws_id: int, pid: int, index: int, actor: str) -> MusicPlaylist:
    pl = get_scoped(s, MusicPlaylist, pid, ws_id)
    shorts = list(pl.shorts or [])
    if not 0 <= index < len(shorts):
        raise NotFound("Không có Short này")
    sh = dict(shorts[index])
    a = s.get(MusicAsset, sh["track_id"])
    _require_rights([a])
    p = preset(pl.style)
    ws = get_workspace(s, ws_id)
    title = f"{a.title} | {p['label']} #shorts"[:100]
    desc = "\n".join([a.title, "", f"Nghe trọn playlist: {pl.title}", "", AI_NOTE, "",
                      " ".join("#" + re.sub(r"\s+", "", t) for t in p["tags"][:3]) + " #shorts"])
    data = pk.VersionInput(title=title, description=desc, tags=p["tags"], category_id="10", language=ws.language,
                           video_asset_ref=sh["rel"], video_asset_sha256=sh["sha256"],
                           synthetic_media_disclosure=True)
    pkg = _send_package(s, ws_id, sh.get("package_id"), working_title=title, fmt="short_candidate", actor=actor,
                        data=data, warnings=[])
    sh["package_id"] = pkg.id
    shorts[index] = sh
    pl.shorts = shorts
    s.commit()
    return pl


def file_for(s: Session, ws_id: int, pid: int, which: str) -> Path:
    pl = get_scoped(s, MusicPlaylist, pid, ws_id)
    rel = None
    if which == "video":
        rel = pl.render_rel
    elif which == "thumbnail":
        rel = pl.thumbnail_rel
    elif which.startswith("short-"):
        i = int(which.removeprefix("short-"))
        rel = (pl.shorts or [])[i]["rel"] if 0 <= i < len(pl.shorts or []) else None
    if not rel:
        raise NotFound("Chưa có file")
    return abs_path(rel)


def recover(s: Session) -> int:
    n = 0
    for pl in s.scalars(select(MusicPlaylist).where(MusicPlaylist.status == "rendering")):
        pl.status, pl.error = "failed", "Ứng dụng bị tắt trong lúc dựng. Bấm Dựng lại."
        n += 1
    s.commit()
    return n
