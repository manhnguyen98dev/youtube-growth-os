"""ORM models for the music-playlist template (post-M8 extension).

The user makes songs in Suno (no official API, so by hand) and saves the files into a folder on their PC.
The app imports them into a per-workspace library, then builds long playlist videos (crossfaded audio,
background picture, waveform, now-playing title, chapter timestamps) and short clips, and hands each one
to the normal approval queue as a video package.

- music_assets: every imported song or background picture, copied into the app's media folder, sha256-deduped.
  `rights_confirmed_*` records the user's own statement that the song was made on a paid plan that
  allows commercial use; nothing is submitted for approval without it.
- music_playlists: an ordered selection of songs plus render options and the rendered output.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models import TS, utcnow


class MusicAsset(Base):
    __tablename__ = "music_assets"
    __table_args__ = (UniqueConstraint("workspace_id", "sha256", name="uq_music_asset_sha"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20), index=True)             # track | image
    title: Mapped[str] = mapped_column(String(300))
    style: Mapped[str | None] = mapped_column(String(60))                 # preset key, e.g. chill_buon
    lyrics: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(30), default="suno")       # suno | other
    source_url: Mapped[str | None] = mapped_column(String(500))
    original_name: Mapped[str] = mapped_column(String(400))
    rel_path: Mapped[str] = mapped_column(String(500))                    # relative to media_root
    sha256: Mapped[str] = mapped_column(String(64))
    bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    duration_s: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)   # active | rejected
    scene: Mapped[str | None] = mapped_column(String(30))                 # drawn scene key; None = pick from title
    image_id: Mapped[int | None] = mapped_column(Integer)                 # own picture for this song (music_assets.id)
    rights_confirmed_by: Mapped[str | None] = mapped_column(String(100))
    rights_confirmed_at: Mapped[datetime | None] = mapped_column(TS)
    notes: Mapped[str | None] = mapped_column(Text)
    imported_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class MusicPlaylist(Base):
    __tablename__ = "music_playlists"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(300))
    style: Mapped[str | None] = mapped_column(String(60))
    track_ids: Mapped[list[int]] = mapped_column(JSON, default=list)
    background_id: Mapped[int | None] = mapped_column(ForeignKey("music_assets.id", ondelete="SET NULL"))
    options: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)   # crossfade_s, fps, waveform, show_titles
    # draft | rendering | rendered | failed | submitted
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    error: Mapped[str | None] = mapped_column(Text)
    render_rel: Mapped[str | None] = mapped_column(String(500))
    render_sha256: Mapped[str | None] = mapped_column(String(64))
    render_signature: Mapped[str | None] = mapped_column(String(64))       # what the render was made from
    duration_s: Mapped[float | None] = mapped_column(Float)
    chapters: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)   # [{start, title, track_id}]
    thumbnail_rel: Mapped[str | None] = mapped_column(String(500))
    seo: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)       # user edits: title, description, tags
    shorts: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)     # [{track_id, rel, sha256, start, package_id}]
    package_id: Mapped[int | None] = mapped_column(ForeignKey("video_packages.id", ondelete="SET NULL"))
    render_count: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TS, default=utcnow, onupdate=utcnow)
