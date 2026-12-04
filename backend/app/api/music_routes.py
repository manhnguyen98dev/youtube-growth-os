"""Music-playlist template endpoints (Suno songs from a folder -> playlist videos -> approval queue)."""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import current_actor, get_session, require_local_token
from app.config import get_settings
from app.errors import NotFound, ValidationFailed
from app.models_music import MusicAsset
from app.services import music as mu
from app.services import scenes as sc
from app.services.scope import get_scoped, get_workspace

DB = Annotated[Session, Depends(get_session)]
Actor = Annotated[str, Depends(current_actor)]
write = [Depends(require_local_token)]
router = APIRouter(prefix="/api")
MAX_UPLOAD = 300 * 1024 * 1024


class FolderIn(BaseModel):
    path: str | None = Field(default=None, max_length=1000)


class ScanIn(BaseModel):
    style: str | None = None


class AssetPatch(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    style: str | None = None
    lyrics: str | None = Field(default=None, max_length=20000)
    source_url: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=2000)
    status: str | None = None
    scene: str | None = Field(default=None, max_length=30)
    image_id: int | None = None


class PhotoIn(BaseModel):
    count: int = Field(default=2, ge=1, le=4)
    prompt: str | None = Field(default=None, max_length=2000)


class RightsIn(BaseModel):
    ids: list[int]


class PromptIn(BaseModel):
    style: str = "chill_buon"
    count: int = Field(default=10, ge=1, le=30)
    theme: str | None = Field(default=None, max_length=200)


class PlaylistIn(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    style: str | None = None
    track_ids: list[int] | None = None
    target_minutes: int = Field(default=65, ge=3, le=240)
    background_id: int | None = None


class PlaylistPatch(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    style: str | None = None
    track_ids: list[int] | None = None
    background_id: int | None = None
    options: dict[str, Any] | None = None
    seo: dict[str, Any] | None = None


class ShortsIn(BaseModel):
    count: int = Field(default=3, ge=1, le=6)
    seconds: int = Field(default=30, ge=10, le=59)


def _lib(db: Session, ws: int) -> dict:
    return mu.library(db, ws)


@router.get("/workspaces/{ws}/music")
def library(ws: int, db: DB) -> dict:
    return _lib(db, ws)


@router.put("/workspaces/{ws}/music/folder", dependencies=write)
def set_folder(ws: int, body: FolderIn, db: DB) -> dict:
    mu.set_inbox(db, ws, body.path)
    return _lib(db, ws)


@router.post("/workspaces/{ws}/music/scan", dependencies=write)
def scan(ws: int, body: ScanIn, db: DB) -> dict:
    r = mu.scan_inbox(db, ws, body.style)
    return {**_lib(db, ws), "scan": r}


@router.post("/workspaces/{ws}/music/upload", dependencies=write)
async def upload(ws: int, db: DB, file: UploadFile = File(...), style: str | None = Form(default=None)) -> dict:
    get_workspace(db, ws)
    name = Path(file.filename or "file").name
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / name
        size = 0
        with open(tmp, "wb") as f:
            while chunk := await file.read(1 << 20):
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise ValidationFailed("File quá lớn (tối đa 300 MB)", code="too_large")
                f.write(chunk)
        a, outcome = mu.import_file(db, ws, tmp, style=style, original_name=name)
    return {**_lib(db, ws), "upload": {"outcome": outcome, "id": a.id if a else None}}


@router.patch("/workspaces/{ws}/music/assets/{aid}", dependencies=write)
def patch_asset(ws: int, aid: int, body: AssetPatch, db: DB) -> dict:
    mu.update_asset(db, ws, aid, body.model_dump(exclude_unset=True))
    return _lib(db, ws)


@router.post("/workspaces/{ws}/music/rights", dependencies=write)
def rights(ws: int, body: RightsIn, db: DB, actor: Actor) -> dict:
    n = mu.confirm_rights(db, ws, body.ids, actor)
    return {**_lib(db, ws), "confirmed": n}


@router.get("/workspaces/{ws}/music/assets/{aid}/file")
def asset_file(ws: int, aid: int, db: DB):
    a = get_scoped(db, MusicAsset, aid, ws)
    p = mu.abs_path(a.rel_path)
    if not p.resolve().is_relative_to(get_settings().media_root.resolve()) or not p.exists():
        raise NotFound("Không tìm thấy file")
    return FileResponse(p, filename=a.original_name)


@router.post("/workspaces/{ws}/music/playlists/{pid}/photos", dependencies=write)
def make_photos(ws: int, pid: int, body: PhotoIn, db: DB) -> dict:
    made = mu.generate_photos(db, ws, pid, count=body.count, prompt=body.prompt)
    return {**_lib(db, ws), "generated": [a.id for a in made]}


@router.get("/music/scenes/{key}/preview.jpg")
def scene_preview(key: str):
    """A still of one drawn scene (no text), cached in the media folder, for the scene picker."""
    if key not in sc.SCENES:
        raise NotFound("Không có cảnh này")
    d = get_settings().media_root / "music" / "scene-previews"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{key}-{mu.SCENE_VERSION}.jpg"
    if not p.exists():
        tmp = p.with_suffix(".part.jpg")
        sc.still_frame(tmp, scene=key, w=640, h=360, seed=7)
        tmp.replace(p)
    return FileResponse(p, media_type="image/jpeg")


@router.get("/music/presets")
def presets() -> list[dict]:
    return mu.presets_out()


@router.post("/music/suno-prompts")
def prompts(body: PromptIn) -> dict:
    return mu.suno_prompts(body.style, body.count, body.theme)


@router.get("/workspaces/{ws}/music/playlists")
def playlists(ws: int, db: DB) -> list[dict]:
    return mu.list_playlists(db, ws)


@router.post("/workspaces/{ws}/music/playlists", dependencies=write)
def create(ws: int, body: PlaylistIn, db: DB, actor: Actor) -> dict:
    pl = mu.create_playlist(db, ws, actor=actor, **body.model_dump())
    return mu.playlist_out(db, pl)


@router.patch("/workspaces/{ws}/music/playlists/{pid}", dependencies=write)
def patch(ws: int, pid: int, body: PlaylistPatch, db: DB) -> dict:
    pl = mu.update_playlist(db, ws, pid, body.model_dump(exclude_unset=True))
    return mu.playlist_out(db, pl)


@router.delete("/workspaces/{ws}/music/playlists/{pid}", dependencies=write, status_code=204)
def delete(ws: int, pid: int, db: DB) -> None:
    mu.delete_playlist(db, ws, pid)


@router.post("/workspaces/{ws}/music/playlists/{pid}/render", dependencies=write)
def render(ws: int, pid: int, db: DB) -> dict:
    return mu.playlist_out(db, mu.render(db, ws, pid))


@router.post("/workspaces/{ws}/music/playlists/{pid}/shorts", dependencies=write)
def shorts(ws: int, pid: int, body: ShortsIn, db: DB) -> dict:
    return mu.playlist_out(db, mu.make_shorts(db, ws, pid, body.count, body.seconds))


@router.post("/workspaces/{ws}/music/playlists/{pid}/submit", dependencies=write)
def submit(ws: int, pid: int, db: DB, actor: Actor) -> dict:
    return mu.playlist_out(db, mu.submit(db, ws, pid, actor))


@router.post("/workspaces/{ws}/music/playlists/{pid}/shorts/{idx}/submit", dependencies=write)
def submit_short(ws: int, pid: int, idx: int, db: DB, actor: Actor) -> dict:
    return mu.playlist_out(db, mu.submit_short(db, ws, pid, idx, actor))


@router.get("/workspaces/{ws}/music/playlists/{pid}/file/{which}")
def playlist_file(ws: int, pid: int, which: str, db: DB):
    p = mu.file_for(db, ws, pid, which)
    if not p.resolve().is_relative_to(get_settings().media_root.resolve()) or not p.exists():
        raise NotFound("Không tìm thấy file")
    return FileResponse(p, filename=p.name)
