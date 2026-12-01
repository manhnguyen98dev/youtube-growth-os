"""M7 routes: comment insights, reply drafts (draft-only), own-channel learning."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_actor, get_session, require_local_token
from app.integrations.youtube_data import YouTubeData, get_youtube_data
from app.models_audience import CommentRun, ReplyDraft
from app.services import audience as au
from app.services import launch
from app.services.scope import get_workspace

DB = Annotated[Session, Depends(get_session)]
SRC = Annotated[YouTubeData, Depends(get_youtube_data)]
Actor = Annotated[str, Depends(current_actor)]
write = [Depends(require_local_token)]
router = APIRouter(prefix="/api")


class CollectIn(BaseModel):
    scope: str = "competitors"
    videos: int = Field(8, ge=1, le=30)
    per_video: int = Field(50, ge=5, le=100)


class ClusterIn(BaseModel):
    status: str


class IdeaIn(BaseModel):
    format: str | None = None


class DraftIn(BaseModel):
    text: str | None = None
    status: str | None = None


@router.post("/workspaces/{workspace_id}/audience/collect", dependencies=write)
def collect(workspace_id: int, body: CollectIn, db: DB, src: SRC, actor: Actor) -> dict:
    run = au.collect(db, src, workspace_id, scope=body.scope, videos=body.videos, per_video=body.per_video, actor=actor)
    return {"run": au.run_out(run), **au.insights(db, workspace_id)}


@router.get("/workspaces/{workspace_id}/audience/insights")
def insights(workspace_id: int, db: DB, source: str | None = Query(None, pattern="^(competitor|own)$")) -> dict:
    return au.insights(db, workspace_id, source)


@router.get("/workspaces/{workspace_id}/audience/runs")
def runs(workspace_id: int, db: DB) -> list[dict]:
    get_workspace(db, workspace_id)
    return [au.run_out(r) for r in db.scalars(select(CommentRun).where(CommentRun.workspace_id == workspace_id)
                                               .order_by(CommentRun.id.desc()).limit(20))]


@router.patch("/workspaces/{workspace_id}/audience/clusters/{cid}", dependencies=write)
def cluster_status(workspace_id: int, cid: int, body: ClusterIn, db: DB) -> dict:
    c = au.set_cluster_status(db, workspace_id, cid, body.status)
    return au.cluster_out(c, get_workspace(db, workspace_id).language)


@router.post("/workspaces/{workspace_id}/audience/clusters/{cid}/idea", dependencies=write)
def cluster_idea(workspace_id: int, cid: int, body: IdeaIn, db: DB) -> dict:
    return launch.idea_out(au.idea_from_cluster(db, workspace_id, cid, body.format))


@router.get("/workspaces/{workspace_id}/audience/pinned-comment/{video_id}")
def pinned(workspace_id: int, video_id: str, db: DB) -> dict:
    return au.pinned_comment_suggestion(db, workspace_id, video_id)


@router.post("/workspaces/{workspace_id}/audience/reply-drafts", dependencies=write)
def make_drafts(workspace_id: int, db: DB) -> dict:
    new = au.draft_replies(db, workspace_id)
    return {"created": len(new), "items": list_drafts(workspace_id, db)}


@router.get("/workspaces/{workspace_id}/audience/reply-drafts")
def list_drafts(workspace_id: int, db: DB, status: str | None = None) -> list[dict]:
    get_workspace(db, workspace_id)
    q = select(ReplyDraft).where(ReplyDraft.workspace_id == workspace_id)
    if status:
        q = q.where(ReplyDraft.status == status)
    return [au.draft_out(db, d) for d in db.scalars(q.order_by(ReplyDraft.id.desc()).limit(200))]


@router.patch("/workspaces/{workspace_id}/audience/reply-drafts/{did}", dependencies=write)
def patch_draft(workspace_id: int, did: int, body: DraftIn, db: DB, actor: Actor) -> dict:
    return au.draft_out(db, au.update_draft(db, workspace_id, did, text=body.text, status=body.status, actor=actor))


@router.post("/workspaces/{workspace_id}/learning/refresh", dependencies=write)
def refresh(workspace_id: int, db: DB, src: SRC) -> dict:
    r = au.refresh_own_stats(db, src, workspace_id)
    return {"refresh": r, **au.learning_out(db, workspace_id)}


@router.get("/workspaces/{workspace_id}/learning")
def learning(workspace_id: int, db: DB) -> dict:
    return au.learning_out(db, workspace_id)


@router.post("/workspaces/{workspace_id}/learning/studio-csv", dependencies=write)
async def studio_csv(workspace_id: int, db: DB, actor: Actor, file: UploadFile = File(...), period: str = Form("")) -> dict:
    data = await file.read(5_000_001)
    r = au.import_studio_csv(db, workspace_id, data, period or (file.filename or "studio export"), actor)
    return {"import": r, **au.learning_out(db, workspace_id)}
