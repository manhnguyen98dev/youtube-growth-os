"""Milestone 2 endpoints: competitor discovery/watchlists, video corpus, market analysis, quota."""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_session, require_local_token
from app.config import get_settings
from app.services import secrets
from app.errors import Conflict
from app.integrations.youtube_data import YouTubeData, get_youtube_data
from app.models_research import (
    AudienceInsight,
    Competitor,
    CompetitorWatchlist,
    DiscoveryQuery,
    DiscoveryRun,
    MarketBrief,
)
from app.services import quota, research, scheduler
from app.services.scope import get_scoped, get_workspace

DB = Annotated[Session, Depends(get_session)]
SRC = Annotated[YouTubeData, Depends(get_youtube_data)]
write = [Depends(require_local_token)]
router = APIRouter(prefix="/api")


class DiscoverIn(BaseModel):
    queries: list[str] | None = Field(default=None, max_length=10)
    max_queries: int = Field(default=3, ge=1, le=10)
    channels_per_run: int = Field(default=12, ge=1, le=50)
    videos_per_channel: int = Field(default=30, ge=5, le=50)
    published_within_days: int = Field(default=365, ge=0, le=3650)
    order: str = Field(default="relevance", pattern=r"^(relevance|viewCount|date)$")


class CompetitorAddIn(BaseModel):
    channel: str = Field(min_length=2, max_length=300, description="UC… id, @handle or channel URL")
    classification: str | None = Field(default=None, pattern=r"^(direct|adjacent|format_reference|out_of_market)$")


class CompetitorPatch(BaseModel):
    classification: str | None = Field(default=None, pattern=r"^(direct|adjacent|format_reference|out_of_market)$")
    status: str | None = Field(default=None, pattern=r"^(candidate|watching|dismissed)$")
    watchlist_id: int | None = None


class WatchlistIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    refresh_interval_hours: int = Field(default=24, ge=1, le=24 * 30)


class AnalyzeIn(BaseModel):
    include_comments: bool = True
    comment_videos: int = Field(default=5, ge=0, le=20)


def _run_out(r: DiscoveryRun, queries: list[DiscoveryQuery] | None = None) -> dict:
    out = {"id": r.id, "workspace_id": r.workspace_id, "run_type": r.run_type, "status": r.status, "trigger": r.trigger,
           "params": r.params, "quota_units_used": r.quota_units_used, "stats": r.stats, "error": r.error,
           "is_mock": r.is_mock, "started_at": r.started_at.isoformat(),
           "finished_at": r.finished_at.isoformat() if r.finished_at else None}
    if queries is not None:
        out["queries"] = [{"query": q.query, "region_code": q.region_code, "relevance_language": q.relevance_language,
                           "order": q.order, "search_mode": q.search_mode,
                           "published_after": q.published_after.isoformat() if q.published_after else None,
                           "results": len(q.result_video_ids), "channels": len(q.result_channel_ids),
                           "quota_cost": q.quota_cost, "executed_at": q.executed_at.isoformat()} for q in queries]
    return out


def _brief_out(b: MarketBrief) -> dict:
    return {"id": b.id, "workspace_id": b.workspace_id, "run_id": b.run_id, "method": b.method,
            "region_code": b.region_code, "language": b.language, "corpus": b.corpus, "payload": b.payload,
            "ai_status": b.ai_status, "generated_at": b.generated_at.isoformat()}


# ------------------------------------------------------------------ data source status
@router.get("/research/status")
def research_status(db: DB, src: SRC) -> dict:
    s = get_settings()
    return {"data_source": "mock" if src.is_mock else "youtube_data_api_v3",
            "api_key": "configured" if (s.youtube_api_key or secrets.get("youtube_api_key")) else "missing",
            "quota": quota.summary(db), "scheduler": scheduler.status()}


@router.get("/usage/youtube-quota")
def youtube_quota(db: DB) -> dict:
    return quota.summary(db)


# ------------------------------------------------------------------ discovery runs
@router.post("/workspaces/{workspace_id}/competitors/discover", dependencies=write)
def discover(workspace_id: int, body: DiscoverIn, db: DB, src: SRC) -> dict:
    run = research.discover_competitors(db, src, workspace_id, research.DiscoverParams(**body.model_dump()))
    return _run_out(run, list(db.scalars(select(DiscoveryQuery).where(DiscoveryQuery.run_id == run.id))))


@router.post("/workspaces/{workspace_id}/competitors/refresh", dependencies=write)
def refresh(workspace_id: int, db: DB, src: SRC, only_watching: bool = False) -> dict:
    return _run_out(research.refresh_competitors(db, src, workspace_id, only_watching=only_watching))


@router.get("/workspaces/{workspace_id}/discovery/runs")
def runs(workspace_id: int, db: DB, limit: int = Query(30, le=200), offset: int = 0) -> list[dict]:
    get_workspace(db, workspace_id)
    rows = db.scalars(select(DiscoveryRun).where(DiscoveryRun.workspace_id == workspace_id)
                      .order_by(DiscoveryRun.id.desc()).limit(limit).offset(offset))
    return [_run_out(r) for r in rows]


@router.get("/workspaces/{workspace_id}/discovery/runs/{run_id}")
def run_detail(workspace_id: int, run_id: int, db: DB) -> dict:
    r = get_scoped(db, DiscoveryRun, run_id, workspace_id)
    return _run_out(r, list(db.scalars(select(DiscoveryQuery).where(DiscoveryQuery.run_id == r.id))))


# ------------------------------------------------------------------ competitors
@router.get("/workspaces/{workspace_id}/competitors")
def list_competitors(workspace_id: int, db: DB, classification: str | None = None, status: str | None = None,
                     include_dismissed: bool = False) -> list[dict]:
    get_workspace(db, workspace_id)
    q = select(Competitor).where(Competitor.workspace_id == workspace_id)
    if classification:
        q = q.where(Competitor.classification == classification)
    if status:
        q = q.where(Competitor.status == status)
    elif not include_dismissed:
        q = q.where(Competitor.status != "dismissed")
    rows = [research.competitor_row(db, c) for c in db.scalars(q)]
    order = {"direct": 0, "adjacent": 1, "format_reference": 2, "out_of_market": 3}
    rows.sort(key=lambda r: (order.get(r["classification"], 9), -r["relevance_score"]))
    return rows


@router.post("/workspaces/{workspace_id}/competitors", status_code=201, dependencies=write)
def add_competitor(workspace_id: int, body: CompetitorAddIn, db: DB, src: SRC) -> dict:
    c = research.add_manual_competitor(db, src, workspace_id, body.channel, body.classification)
    return research.competitor_row(db, c)


@router.get("/workspaces/{workspace_id}/competitors/{competitor_id}")
def competitor(workspace_id: int, competitor_id: int, db: DB) -> dict:
    return research.competitor_detail(db, workspace_id, competitor_id)


@router.patch("/workspaces/{workspace_id}/competitors/{competitor_id}", dependencies=write)
def patch_competitor(workspace_id: int, competitor_id: int, body: CompetitorPatch, db: DB) -> dict:
    c = get_scoped(db, Competitor, competitor_id, workspace_id)
    data = body.model_dump(exclude_unset=True)
    if "watchlist_id" in data and data["watchlist_id"] is not None:
        get_scoped(db, CompetitorWatchlist, data["watchlist_id"], workspace_id)
    if data.get("classification"):
        c.classification, c.classification_source = data["classification"], "user"
    if data.get("status"):
        c.status = data["status"]
    if "watchlist_id" in data:
        c.watchlist_id = data["watchlist_id"]
        if data["watchlist_id"] is not None and c.status == "candidate":
            c.status = "watching"
    db.commit()
    return research.competitor_row(db, c)


@router.get("/workspaces/{workspace_id}/watchlists")
def watchlists(workspace_id: int, db: DB) -> list[dict]:
    get_workspace(db, workspace_id)
    out = []
    for w in db.scalars(select(CompetitorWatchlist).where(CompetitorWatchlist.workspace_id == workspace_id)):
        n = len(list(db.scalars(select(Competitor.id).where(Competitor.watchlist_id == w.id))))
        out.append({"id": w.id, "name": w.name, "refresh_interval_hours": w.refresh_interval_hours, "competitors": n,
                    "last_refreshed_at": w.last_refreshed_at.isoformat() if w.last_refreshed_at else None})
    return out


@router.post("/workspaces/{workspace_id}/watchlists", status_code=201, dependencies=write)
def create_watchlist(workspace_id: int, body: WatchlistIn, db: DB) -> dict:
    get_workspace(db, workspace_id)
    if db.scalar(select(CompetitorWatchlist).where(CompetitorWatchlist.workspace_id == workspace_id,
                                                   CompetitorWatchlist.name == body.name)):
        raise Conflict("Watchlist name already exists", code="duplicate_watchlist")
    w = CompetitorWatchlist(workspace_id=workspace_id, **body.model_dump())
    db.add(w)
    db.commit()
    return {"id": w.id, "name": w.name, "refresh_interval_hours": w.refresh_interval_hours, "competitors": 0,
            "last_refreshed_at": None}


# ------------------------------------------------------------------ video corpus / outliers
@router.get("/workspaces/{workspace_id}/videos")
def videos(workspace_id: int, db: DB, format: str | None = Query(None, pattern=r"^(short_candidate|long_form_candidate|unknown)$"),
           outliers_only: bool = False, sort: str = Query("ratio", pattern=r"^(ratio|views_per_day|views|published_at)$"),
           limit: int = Query(100, le=1000), offset: int = 0) -> dict[str, Any]:
    get_workspace(db, workspace_id)
    rows = research.corpus(db, workspace_id, classes=research.CLASSES)
    if format:
        rows = [r for r in rows if r["format"] == format]
    if outliers_only:
        rows = [r for r in rows if r["is_outlier"]]
    key = {"ratio": "ratio_vs_channel_median", "views_per_day": "views_per_day", "views": "views",
           "published_at": "published_at"}[sort]
    rows.sort(key=lambda r: (r[key] is None, r[key] if isinstance(r[key], str) else -(r[key] or 0)))
    if sort == "published_at":
        rows.sort(key=lambda r: r["published_at"] or "", reverse=True)
    return {"total": len(rows), "items": rows[offset:offset + limit], "formula": research.an.OUTLIER_FORMULA}


# ------------------------------------------------------------------ market
@router.post("/workspaces/{workspace_id}/market/analyze", dependencies=write)
def analyze(workspace_id: int, body: AnalyzeIn, db: DB, src: SRC) -> dict:
    return _brief_out(research.analyze_market(db, src, workspace_id, include_comments=body.include_comments,
                                              comment_videos=body.comment_videos))


@router.get("/workspaces/{workspace_id}/market/briefs")
def briefs(workspace_id: int, db: DB, limit: int = Query(20, le=100)) -> list[dict]:
    get_workspace(db, workspace_id)
    rows = db.scalars(select(MarketBrief).where(MarketBrief.workspace_id == workspace_id)
                      .order_by(MarketBrief.id.desc()).limit(limit))
    return [{"id": b.id, "generated_at": b.generated_at.isoformat(), "corpus": b.corpus, "ai_status": b.ai_status}
            for b in rows]


@router.get("/workspaces/{workspace_id}/market/briefs/latest")
def latest_brief(workspace_id: int, db: DB) -> dict | None:
    get_workspace(db, workspace_id)
    b = db.scalar(select(MarketBrief).where(MarketBrief.workspace_id == workspace_id).order_by(MarketBrief.id.desc()).limit(1))
    return _brief_out(b) if b else None


@router.get("/workspaces/{workspace_id}/market/briefs/{brief_id}")
def brief(workspace_id: int, brief_id: int, db: DB) -> dict:
    return _brief_out(get_scoped(db, MarketBrief, brief_id, workspace_id))


@router.get("/workspaces/{workspace_id}/audience-insights")
def audience(workspace_id: int, db: DB, brief_id: int | None = None, kind: str | None = None) -> list[dict]:
    get_workspace(db, workspace_id)
    if brief_id is None:
        brief_id = db.scalar(select(MarketBrief.id).where(MarketBrief.workspace_id == workspace_id)
                             .order_by(MarketBrief.id.desc()).limit(1))
    q = select(AudienceInsight).where(AudienceInsight.workspace_id == workspace_id, AudienceInsight.brief_id == brief_id)
    if kind:
        q = q.where(AudienceInsight.kind == kind)
    return [{"id": i.id, "insight_type": i.insight_type, "kind": i.kind, "statement": i.statement, "evidence": i.evidence,
             "source": i.source, "confidence": i.confidence, "region_code": i.region_code, "language": i.language,
             "retrieved_at": i.retrieved_at.isoformat()} for i in db.scalars(q.order_by(AudienceInsight.id))]


@router.get("/scheduler")
def scheduler_status() -> dict:
    return scheduler.status()


@router.post("/scheduler/sync", dependencies=write)
def scheduler_sync(db: DB) -> dict:
    scheduler.sync_jobs(db)
    return scheduler.status()
