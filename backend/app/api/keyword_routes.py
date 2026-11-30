"""Milestone 3 endpoints: Keyword Lab."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_session, require_local_token
from app.config import get_settings
from app.integrations import vidiq as vq
from app.integrations.youtube_data import YouTubeData, get_youtube_data
from app.models_keywords import KeywordCandidate, KeywordSearchAudit
from app.services import keywords as kw
from app.services.scope import get_scoped, get_workspace

DB = Annotated[Session, Depends(get_session)]
SRC = Annotated[YouTubeData, Depends(get_youtube_data)]
write = [Depends(require_local_token)]
router = APIRouter(prefix="/api")

_vidiq_override: vq.VidiqProvider | None = None  # tests/demo can inject a provider (e.g. MockVidiq)


def get_vidiq() -> vq.VidiqProvider | None:
    return _vidiq_override


def set_vidiq(p: vq.VidiqProvider | None) -> None:
    global _vidiq_override
    _vidiq_override = p


class ValidateIn(BaseModel):
    candidate_ids: list[int] | None = Field(default=None, max_length=25)
    limit: int = Field(default=5, ge=1, le=25)
    threshold: float | None = Field(default=None, ge=0, le=10)
    include_audited: bool = False


class KeywordIn(BaseModel):
    phrase: str = Field(min_length=2, max_length=120)


class KeywordPatch(BaseModel):
    status: str = Field(pattern=r"^(archived|candidate)$")


class VidiqImportIn(BaseModel):
    csv: str = Field(min_length=5, max_length=2_000_000)
    geography: str | None = Field(default=None, max_length=40)


@router.get("/workspaces/{workspace_id}/keywords")
def list_keywords(workspace_id: int, db: DB, status: str | None = None, kind: str | None = None,
                  passed_only: bool = False, include_archived: bool = False) -> dict:
    get_workspace(db, workspace_id)
    q = select(KeywordCandidate).where(KeywordCandidate.workspace_id == workspace_id)
    if status:
        q = q.where(KeywordCandidate.status == status)
    elif not include_archived:
        q = q.where(KeywordCandidate.status != "archived")
    if kind:
        q = q.where(KeywordCandidate.kind == kind)
    items = [kw.candidate_out(db, c) for c in db.scalars(q)]
    if passed_only:
        items = [i for i in items if i["youtube_relevance"] and i["youtube_relevance"]["passed"]]
    items.sort(key=lambda i: (i["youtube_relevance"] is None, -i["ranking"]["total"], i["phrase"]))
    return {"items": items, "threshold": kw.threshold_for(db, workspace_id), "formula": kw.RANK_FORMULA}


@router.post("/workspaces/{workspace_id}/keywords/generate", dependencies=write)
def generate(workspace_id: int, db: DB) -> dict:
    return kw.generate_candidates(db, workspace_id)


@router.post("/workspaces/{workspace_id}/keywords", status_code=201, dependencies=write)
def add_keyword(workspace_id: int, body: KeywordIn, db: DB) -> dict:
    return kw.candidate_out(db, kw.add_manual(db, workspace_id, body.phrase))


@router.patch("/workspaces/{workspace_id}/keywords/{keyword_id}", dependencies=write)
def patch_keyword(workspace_id: int, keyword_id: int, body: KeywordPatch, db: DB) -> dict:
    c = get_scoped(db, KeywordCandidate, keyword_id, workspace_id)
    c.status = body.status
    db.commit()
    return kw.candidate_out(db, c)


@router.post("/workspaces/{workspace_id}/keywords/validate", dependencies=write)
def validate(workspace_id: int, body: ValidateIn, db: DB, src: SRC) -> dict:
    return kw.validate(db, src, workspace_id, body.candidate_ids, body.limit, body.threshold, body.include_audited)


@router.get("/workspaces/{workspace_id}/keywords/{keyword_id}/search-audits")
def audits(workspace_id: int, keyword_id: int, db: DB, limit: int = Query(10, le=50)) -> list[dict]:
    get_scoped(db, KeywordCandidate, keyword_id, workspace_id)
    rows = db.scalars(select(KeywordSearchAudit).where(KeywordSearchAudit.candidate_id == keyword_id)
                      .order_by(KeywordSearchAudit.id.desc()).limit(limit))
    return [kw.audit_out(a) for a in rows]


@router.post("/workspaces/{workspace_id}/keywords/{keyword_id}/vidiq-rescore", dependencies=write)
def vidiq_rescore(workspace_id: int, keyword_id: int, db: DB, prov: Annotated[vq.VidiqProvider | None, Depends(get_vidiq)]) -> dict:
    kw.vidiq_rescore(db, workspace_id, keyword_id, prov)
    return kw.candidate_out(db, get_scoped(db, KeywordCandidate, keyword_id, workspace_id))


@router.post("/workspaces/{workspace_id}/vidiq/import", dependencies=write)
def vidiq_import(workspace_id: int, body: VidiqImportIn, db: DB) -> dict:
    return kw.import_vidiq_export(db, workspace_id, body.csv, body.geography)


@router.get("/integrations/vidiq/status")
def vidiq_status(prov: Annotated[vq.VidiqProvider | None, Depends(get_vidiq)]) -> dict:
    st = vq.api_status(bool(get_settings().vidiq_api_key))
    if prov is not None:
        st["active_provider"] = prov.name
    return st
