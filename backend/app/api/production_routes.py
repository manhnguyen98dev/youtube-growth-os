"""Milestone 5 endpoints: content planner and production pipeline (spec §25.2, §25.3, §26.2, §30)."""
from __future__ import annotations

import tempfile
from datetime import date
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_actor, get_session, require_local_token
from app.config import get_settings
from app.errors import NotFound, ValidationFailed
from app.models_production import ProductionAsset, ProductionProject, ProductionTemplate
from app.services import media
from app.services import production as pr
from app.services.scope import get_scoped, get_workspace

DB = Annotated[Session, Depends(get_session)]
Actor = Annotated[str, Depends(current_actor)]
write = [Depends(require_local_token)]
router = APIRouter(prefix="/api")
MAX_UPLOAD = 2 * 1024 * 1024 * 1024  # 2 GB


class ScheduleIn(BaseModel):
    start: date | None = None


class TemplatePatch(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    is_default: bool | None = None
    structure: list[dict[str, Any]] | None = None
    pacing: dict[str, Any] | None = None


class ScriptIn(BaseModel):
    sections: list[dict[str, Any]]
    ready: bool = False


class SourceIn(BaseModel):
    url: str = Field(min_length=8, max_length=1000)
    title: str | None = Field(default=None, max_length=300)
    note: str | None = Field(default=None, max_length=2000)


class SeoIn(BaseModel):
    title: str | None = None
    description: str | None = Field(default=None, max_length=5000)
    tags: list[str] | None = None


class ConfirmIn(BaseModel):
    key: str


class TaskIn(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


class StockImportIn(BaseModel):
    provider: str = Field(pattern=r"^(nasa|pexels)$")
    id: str = Field(min_length=1, max_length=160)
    kind: str = Field(default="image", pattern=r"^(image|video)$")
    section_key: str | None = Field(default=None, max_length=40)


class AssetPatch(BaseModel):
    license: str | None = Field(default=None, max_length=200)
    ai_generated: bool | None = None
    active: bool | None = None
    position: int | None = None


# ---------------------------------------------------------------- planner
@router.get("/workspaces/{workspace_id}/planner")
def get_planner(workspace_id: int, db: DB) -> dict:
    return pr.planner(db, workspace_id)


@router.post("/workspaces/{workspace_id}/planner/schedule", dependencies=write)
def schedule(workspace_id: int, db: DB, body: ScheduleIn | None = None) -> dict:
    res = pr.schedule_ideas(db, workspace_id, body.start if body else None)
    return {**res, **pr.planner(db, workspace_id)}


# ---------------------------------------------------------------- templates
@router.get("/workspaces/{workspace_id}/production-templates")
def list_templates(workspace_id: int, db: DB) -> list[dict]:
    get_workspace(db, workspace_id)
    rows = db.scalars(select(ProductionTemplate).where(ProductionTemplate.workspace_id == workspace_id)
                      .order_by(ProductionTemplate.format, ProductionTemplate.id))
    return [pr.template_out(t) for t in rows]


@router.post("/workspaces/{workspace_id}/production-templates/derive", dependencies=write)
def derive(workspace_id: int, db: DB) -> list[dict]:
    return [pr.template_out(t) for t in pr.derive_templates(db, workspace_id)]


@router.patch("/workspaces/{workspace_id}/production-templates/{tid}", dependencies=write)
def patch_template(workspace_id: int, tid: int, body: TemplatePatch, db: DB) -> dict:
    t = get_scoped(db, ProductionTemplate, tid, workspace_id)
    if body.name:
        t.name = body.name
    if body.structure is not None:
        if not body.structure or any(not {"key", "label", "weight"} <= set(x) for x in body.structure):
            raise ValidationFailed("Mỗi phần cần key, label, weight", code="invalid_structure")
        t.structure = body.structure
    if body.pacing is not None:
        t.pacing = {**t.pacing, **body.pacing}
    if body.is_default:
        for o in db.scalars(select(ProductionTemplate).where(ProductionTemplate.workspace_id == workspace_id,
                                                             ProductionTemplate.format == t.format)):
            o.is_default = o.id == t.id
    t.source = "user"
    db.commit()
    return pr.template_out(t)


# ---------------------------------------------------------------- projects
@router.post("/workspaces/{workspace_id}/content-ideas/{idea_id}/produce", dependencies=write)
def produce(workspace_id: int, idea_id: int, db: DB, actor: Actor) -> dict:
    p = pr.create_project(db, workspace_id, idea_id, actor)
    return pr.project_out(db, p)


@router.get("/workspaces/{workspace_id}/production")
def list_projects(workspace_id: int, db: DB, status: str | None = None) -> list[dict]:
    get_workspace(db, workspace_id)
    q = select(ProductionProject).where(ProductionProject.workspace_id == workspace_id)
    if status:
        q = q.where(ProductionProject.status == status)
    return [pr.project_summary(p) for p in db.scalars(q.order_by(ProductionProject.id.desc()))]


@router.get("/workspaces/{workspace_id}/production/{pid}")
def get_project(workspace_id: int, pid: int, db: DB) -> dict:
    return pr.project_out(db, get_scoped(db, ProductionProject, pid, workspace_id))


@router.post("/workspaces/{workspace_id}/production/{pid}/advance", dependencies=write)
def advance(workspace_id: int, pid: int, db: DB, actor: Actor) -> dict:
    return pr.project_out(db, pr.advance(db, workspace_id, pid, actor))


@router.post("/workspaces/{workspace_id}/production/{pid}/cancel", dependencies=write)
def cancel(workspace_id: int, pid: int, db: DB, actor: Actor) -> dict:
    return pr.project_out(db, pr.cancel(db, workspace_id, pid, actor))


@router.patch("/workspaces/{workspace_id}/production/{pid}/options", dependencies=write)
def options(workspace_id: int, pid: int, body: dict[str, Any], db: DB, actor: Actor) -> dict:
    return pr.project_out(db, pr.set_options(db, workspace_id, pid, body, actor))


@router.put("/workspaces/{workspace_id}/production/{pid}/script", dependencies=write)
def put_script(workspace_id: int, pid: int, body: ScriptIn, db: DB, actor: Actor) -> dict:
    return pr.project_out(db, pr.save_script(db, workspace_id, pid, body.sections, body.ready, actor))


@router.post("/workspaces/{workspace_id}/production/{pid}/sources", dependencies=write)
def add_source(workspace_id: int, pid: int, body: SourceIn, db: DB, actor: Actor) -> dict:
    return pr.project_out(db, pr.add_source(db, workspace_id, pid, body.url, body.title, body.note, actor))


@router.delete("/workspaces/{workspace_id}/production/{pid}/sources/{index}", dependencies=write)
def del_source(workspace_id: int, pid: int, index: int, db: DB, actor: Actor) -> dict:
    return pr.project_out(db, pr.remove_source(db, workspace_id, pid, index, actor))


@router.patch("/workspaces/{workspace_id}/production/{pid}/seo", dependencies=write)
def patch_seo(workspace_id: int, pid: int, body: SeoIn, db: DB, actor: Actor) -> dict:
    return pr.project_out(db, pr.update_seo(db, workspace_id, pid, body.model_dump(exclude_none=True), actor))


@router.post("/workspaces/{workspace_id}/production/{pid}/confirm", dependencies=write)
def confirm(workspace_id: int, pid: int, body: ConfirmIn, db: DB, actor: Actor) -> dict:
    return pr.project_out(db, pr.confirm(db, workspace_id, pid, body.key, actor))


@router.post("/workspaces/{workspace_id}/production-tasks/{tid}/check", dependencies=write)
def task_check(workspace_id: int, tid: int, db: DB, actor: Actor, body: TaskIn | None = None) -> dict:
    return pr.project_out(db, pr.resolve_task(db, workspace_id, tid, "check", body.note if body else None, actor))


@router.post("/workspaces/{workspace_id}/production-tasks/{tid}/skip", dependencies=write)
def task_skip(workspace_id: int, tid: int, db: DB, actor: Actor, body: TaskIn | None = None) -> dict:
    return pr.project_out(db, pr.resolve_task(db, workspace_id, tid, "skip", body.note if body else None, actor))


# ---------------------------------------------------------------- assets
@router.post("/workspaces/{workspace_id}/production/{pid}/inbox/scan", dependencies=write)
def scan(workspace_id: int, pid: int, db: DB, actor: Actor) -> dict:
    res = pr.scan_inbox(db, workspace_id, pid, actor)
    return {**res, "project": pr.project_out(db, get_scoped(db, ProductionProject, pid, workspace_id))}


@router.post("/workspaces/{workspace_id}/production/{pid}/visuals/local-cards", dependencies=write)
def cards(workspace_id: int, pid: int, db: DB, actor: Actor) -> dict:
    return pr.project_out(db, pr.local_cards(db, workspace_id, pid, actor))


@router.post("/workspaces/{workspace_id}/production/{pid}/assets", dependencies=write)
async def upload(workspace_id: int, pid: int, db: DB, actor: Actor, file: UploadFile = File(...),
                 slot: str = Form(...), license: str | None = Form(None), ai_generated: bool = Form(False),
                 note: str | None = Form(None)) -> dict:
    if slot not in ("voiceover", "visuals", "music", "thumbnail"):
        raise ValidationFailed("slot: voiceover | visuals | music | thumbnail", code="bad_slot")
    get_scoped(db, ProductionProject, pid, workspace_id)
    tmpdir = Path(tempfile.mkdtemp(dir=get_settings().media_root if get_settings().media_root.exists() else None))
    tmp = tmpdir / "upload.bin"
    size = 0
    with tmp.open("wb") as f:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_UPLOAD:
                tmp.unlink(missing_ok=True)
                raise ValidationFailed("File quá lớn (tối đa 2 GB)", code="too_large")
            f.write(chunk)
    try:
        a = pr.upload(db, workspace_id, pid, tmp, file.filename or "upload.bin", slot, license, ai_generated, note, actor)
    finally:
        for x in tmpdir.iterdir():
            x.unlink(missing_ok=True)
        tmpdir.rmdir()
    return {"asset": pr.asset_out(a), "project": pr.project_out(db, get_scoped(db, ProductionProject, pid, workspace_id))}


@router.get("/workspaces/{workspace_id}/production/{pid}/stock/search")
def stock_search(workspace_id: int, pid: int, db: DB, provider: str = "nasa", q: str = "", kind: str = "image",
                 page: int = 1) -> dict:
    if provider not in ("nasa", "pexels") or kind not in ("image", "video"):
        raise ValidationFailed("provider: nasa | pexels; kind: image | video", code="bad_query")
    return pr.stock_search(db, workspace_id, pid, provider, q, kind, page)


@router.post("/workspaces/{workspace_id}/production/{pid}/stock/import", dependencies=write)
def stock_import(workspace_id: int, pid: int, body: StockImportIn, db: DB, actor: Actor) -> dict:
    a = pr.stock_import(db, workspace_id, pid, body.provider, body.id, body.kind, body.section_key, actor)
    return {"asset": pr.asset_out(a), "project": pr.project_out(db, get_scoped(db, ProductionProject, pid, workspace_id))}


@router.patch("/workspaces/{workspace_id}/production-assets/{aid}", dependencies=write)
def patch_asset(workspace_id: int, aid: int, body: AssetPatch, db: DB, actor: Actor) -> dict:
    a = pr.update_asset(db, workspace_id, aid, body.model_dump(exclude_none=True), actor)
    return pr.project_out(db, db.get(ProductionProject, a.project_id))


@router.get("/workspaces/{workspace_id}/production-assets/{aid}/file")
def asset_file(workspace_id: int, aid: int, db: DB):
    a = get_scoped(db, ProductionAsset, aid, workspace_id)
    path = pr.abs_path(a)
    root = get_settings().media_root.resolve()
    if not path.resolve().is_relative_to(root) or not path.exists():
        raise NotFound("Không tìm thấy file")
    return FileResponse(path, filename=a.filename)


@router.get("/production/tools")
def tools() -> dict:
    return media.tool_status()
