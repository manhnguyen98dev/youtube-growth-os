"""Milestone 4 endpoints: Channel Launch Studio (spec §24, §25.1, §30)."""
from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_actor, get_session, require_local_token
from app.errors import NotFound
from app.models_launch import ChannelPlan
from app.services import launch
from app.services.scope import get_scoped, get_workspace

DB = Annotated[Session, Depends(get_session)]
Actor = Annotated[str, Depends(current_actor)]
write = [Depends(require_local_token)]
router = APIRouter(prefix="/api")


class GenerateIn(BaseModel):
    force: bool = False


class PlanPatch(BaseModel):
    edits: dict[str, Any] | None = None
    status: str | None = None


class ChecklistPatch(BaseModel):
    done: bool


class IdeaIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    format: str
    pillar: str | None = Field(default=None, max_length=200)
    keyword: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=4000)
    target_duration_seconds: int | None = Field(default=None, ge=5, le=4 * 3600)


class IdeaPatch(BaseModel):
    status: str | None = None
    notes: str | None = Field(default=None, max_length=4000)
    title: str | None = Field(default=None, max_length=300)
    planned_for: date | None = None
    clear_planned: bool = False


@router.post("/workspaces/{workspace_id}/channel-plan/generate", dependencies=write)
def generate(workspace_id: int, db: DB, actor: Actor, body: GenerateIn | None = None) -> dict:
    plan, created = launch.generate_plan(db, workspace_id, actor=actor, force=bool(body and body.force))
    return {"created": created, "plan": launch.plan_out(db, plan)}


@router.get("/workspaces/{workspace_id}/channel-plan")
def get_latest(workspace_id: int, db: DB) -> dict:
    get_workspace(db, workspace_id)
    plan = launch.latest_plan(db, workspace_id)
    if plan is None:
        raise NotFound("Chưa có kế hoạch kênh cho workspace này")
    return launch.plan_out(db, plan)


@router.get("/workspaces/{workspace_id}/channel-plans")
def history(workspace_id: int, db: DB) -> list[dict]:
    get_workspace(db, workspace_id)
    rows = db.scalars(select(ChannelPlan).where(ChannelPlan.workspace_id == workspace_id).order_by(ChannelPlan.version.desc()))
    return [{"id": p.id, "version": p.version, "status": p.status, "method": p.method, "brief_id": p.brief_id,
             "generated_at": p.generated_at.isoformat(), "created_by": p.created_by,
             "fingerprint": (p.inputs or {}).get("fingerprint")} for p in rows]


@router.get("/workspaces/{workspace_id}/channel-plans/{plan_id}")
def get_plan(workspace_id: int, plan_id: int, db: DB) -> dict:
    return launch.plan_out(db, get_scoped(db, ChannelPlan, plan_id, workspace_id))


@router.patch("/workspaces/{workspace_id}/channel-plans/{plan_id}", dependencies=write)
def patch_plan(workspace_id: int, plan_id: int, body: PlanPatch, db: DB) -> dict:
    return launch.plan_out(db, launch.update_plan(db, workspace_id, plan_id, body.edits, body.status))


@router.patch("/workspaces/{workspace_id}/launch-checklist/{item_id}", dependencies=write)
def patch_checklist(workspace_id: int, item_id: int, body: ChecklistPatch, db: DB, actor: Actor) -> dict:
    return launch.checklist_out(launch.set_checklist(db, workspace_id, item_id, body.done, actor))


@router.get("/workspaces/{workspace_id}/content-ideas")
def list_ideas(workspace_id: int, db: DB, plan_id: int | None = None, format: str | None = None,
               status: str | None = None, pillar: str | None = None) -> dict:
    items = launch.list_ideas(db, workspace_id, plan_id, format, status, pillar)
    out = [launch.idea_out(i) for i in items]
    return {"items": out, "total": len(out),
            "by_format": {f: sum(1 for i in out if i["format"] == f) for f in (launch.SHORT, launch.LONG)},
            "experiments": sum(1 for i in out if i["is_experiment"])}


@router.post("/workspaces/{workspace_id}/content-ideas", status_code=201, dependencies=write)
def add_idea(workspace_id: int, body: IdeaIn, db: DB) -> dict:
    return launch.idea_out(launch.add_manual_idea(db, workspace_id, body.title, body.format, body.pillar, body.keyword,
                                                  body.notes, body.target_duration_seconds))


@router.patch("/workspaces/{workspace_id}/content-ideas/{idea_id}", dependencies=write)
def patch_idea(workspace_id: int, idea_id: int, body: IdeaPatch, db: DB) -> dict:
    return launch.idea_out(launch.update_idea(db, workspace_id, idea_id, body.status, body.notes, body.title,
                                                     body.planned_for, body.clear_planned))
