"""ORM models for Milestone 2 — market + competitor intelligence.

Data provenance rules (spec §3, §21, §22):
- Public YouTube metadata (yt_channels / yt_videos) is shared, global cache keyed by the
  YouTube id. Every *workspace-specific* interpretation (competitor classification,
  discovery runs, market briefs, audience insights) carries workspace_id.
- Metrics are only stored as timestamped snapshots; growth is computed from >= 2 snapshots.
- Every API call is written to the quota ledger (persisted budget, survives restarts).
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models import TS, utcnow


class YtChannel(Base):
    """Public metadata of any YouTube channel we have looked at (competitor or not)."""

    __tablename__ = "yt_channels"

    id: Mapped[int] = mapped_column(primary_key=True)
    youtube_channel_id: Mapped[str] = mapped_column(String(64), unique=True)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    custom_url: Mapped[str | None] = mapped_column(String(200))
    country: Mapped[str | None] = mapped_column(String(8))          # self-declared, may be null
    default_language: Mapped[str | None] = mapped_column(String(16))
    published_at: Mapped[datetime | None] = mapped_column(TS)       # channel creation (snippet.publishedAt)
    thumbnail_url: Mapped[str | None] = mapped_column(String(500))
    uploads_playlist_id: Mapped[str | None] = mapped_column(String(64))
    hidden_subscriber_count: Mapped[bool] = mapped_column(Boolean, default=False)
    keywords: Mapped[str | None] = mapped_column(Text)              # brandingSettings.channel.keywords
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False)
    first_seen_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    last_fetched_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    videos_fetched_at: Mapped[datetime | None] = mapped_column(TS)

    snapshots: Mapped[list[ChannelSnapshot]] = relationship(order_by="ChannelSnapshot.captured_at", viewonly=True)


class ChannelSnapshot(Base):
    __tablename__ = "channel_snapshots"
    __table_args__ = (Index("ix_channel_snapshots_channel_time", "channel_id", "captured_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("yt_channels.id", ondelete="CASCADE"))
    subscriber_count: Mapped[int | None] = mapped_column(BigInteger)  # null when hidden
    total_views: Mapped[int | None] = mapped_column(BigInteger)
    video_count: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(40), default="youtube_data_api_v3")
    captured_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class YtVideo(Base):
    __tablename__ = "yt_videos"
    __table_args__ = (Index("ix_yt_videos_channel_published", "channel_id", "published_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    youtube_video_id: Mapped[str] = mapped_column(String(32), unique=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("yt_channels.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    published_at: Mapped[datetime | None] = mapped_column(TS)
    duration_iso: Mapped[str | None] = mapped_column(String(40))
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    format_candidate: Mapped[str] = mapped_column(String(30), default="unknown")  # short_candidate | long_form_candidate | unknown
    format_confidence: Mapped[str] = mapped_column(String(10), default="low")
    format_reason: Mapped[str | None] = mapped_column(String(300))
    tags: Mapped[list[str] | None] = mapped_column(JSON)   # null = not exposed by the API (not "no tags")
    hashtags: Mapped[list[str]] = mapped_column(JSON, default=list)
    title_template: Mapped[str | None] = mapped_column(String(40))
    category_id: Mapped[str | None] = mapped_column(String(10))
    default_language: Mapped[str | None] = mapped_column(String(16))
    default_audio_language: Mapped[str | None] = mapped_column(String(16))
    live_broadcast_content: Mapped[str | None] = mapped_column(String(20))
    thumbnail_url: Mapped[str | None] = mapped_column(String(500))
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False)
    first_seen_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    last_fetched_at: Mapped[datetime] = mapped_column(TS, default=utcnow)

    channel: Mapped[YtChannel] = relationship()


class VideoSnapshot(Base):
    __tablename__ = "video_snapshots"
    __table_args__ = (Index("ix_video_snapshots_video_time", "video_id", "captured_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    video_id: Mapped[int] = mapped_column(ForeignKey("yt_videos.id", ondelete="CASCADE"))
    view_count: Mapped[int | None] = mapped_column(BigInteger)
    like_count: Mapped[int | None] = mapped_column(BigInteger)       # null when hidden
    comment_count: Mapped[int | None] = mapped_column(BigInteger)    # null when disabled/hidden
    source: Mapped[str] = mapped_column(String(40), default="youtube_data_api_v3")
    captured_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class DiscoveryRun(Base):
    __tablename__ = "discovery_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    run_type: Mapped[str] = mapped_column(String(40))  # competitor_discovery | competitor_refresh | market_analysis
    status: Mapped[str] = mapped_column(String(20), default="running")  # running | succeeded | partial | failed
    trigger: Mapped[str] = mapped_column(String(20), default="manual")  # manual | scheduler
    params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    quota_units_used: Mapped[int] = mapped_column(Integer, default=0)
    stats: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False)
    started_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(TS)


class DiscoveryQuery(Base):
    """Every search executed: query, region, language, time, quota cost and resulting ids."""

    __tablename__ = "discovery_queries"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("discovery_runs.id", ondelete="CASCADE"), index=True)
    query: Mapped[str] = mapped_column(String(300))
    region_code: Mapped[str | None] = mapped_column(String(2))
    relevance_language: Mapped[str | None] = mapped_column(String(16))
    order: Mapped[str] = mapped_column(String(20), default="relevance")
    published_after: Mapped[datetime | None] = mapped_column(TS)
    search_mode: Mapped[str] = mapped_column(String(60), default="official_api_search.list_unpersonalized")
    result_video_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    result_channel_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    quota_cost: Mapped[int] = mapped_column(Integer, default=100)
    executed_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class CompetitorWatchlist(Base):
    __tablename__ = "competitor_watchlists"
    __table_args__ = (UniqueConstraint("workspace_id", "name", name="uq_competitor_watchlists_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    refresh_interval_hours: Mapped[int] = mapped_column(Integer, default=24)
    last_refreshed_at: Mapped[datetime | None] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class Competitor(Base):
    __tablename__ = "competitors"
    __table_args__ = (UniqueConstraint("workspace_id", "channel_id", name="uq_competitors_workspace_channel"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("yt_channels.id", ondelete="CASCADE"), index=True)
    watchlist_id: Mapped[int | None] = mapped_column(ForeignKey("competitor_watchlists.id", ondelete="SET NULL"))
    # direct | adjacent | format_reference | out_of_market
    classification: Mapped[str] = mapped_column(String(30), default="adjacent")
    classification_source: Mapped[str] = mapped_column(String(20), default="rules_v1")  # rules_v1 | user
    rationale: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="candidate")  # candidate | watching | dismissed
    source: Mapped[str] = mapped_column(String(20), default="search")      # search | manual
    discovered_by_run_id: Mapped[int | None] = mapped_column(ForeignKey("discovery_runs.id", ondelete="SET NULL"))
    matched_queries: Mapped[list[str]] = mapped_column(JSON, default=list)
    search_hits: Mapped[int] = mapped_column(Integer, default=0)
    relevance_score: Mapped[float] = mapped_column(Float, default=0.0)
    added_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TS, default=utcnow, onupdate=utcnow)

    channel: Mapped[YtChannel] = relationship()


class MarketBrief(Base):
    """Deterministic, evidence-backed market analysis for one workspace at one point in time."""

    __tablename__ = "market_briefs"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("discovery_runs.id", ondelete="SET NULL"))
    method: Mapped[str] = mapped_column(String(40), default="deterministic_v1")
    region_code: Mapped[str | None] = mapped_column(String(2))
    language: Mapped[str | None] = mapped_column(String(16))
    corpus: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)   # sizes + time window
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # facts + computed metrics
    ai_status: Mapped[str] = mapped_column(String(40), default="not_configured")
    generated_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class AudienceInsight(Base):
    __tablename__ = "audience_insights"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    brief_id: Mapped[int | None] = mapped_column(ForeignKey("market_briefs.id", ondelete="CASCADE"), index=True)
    insight_type: Mapped[str] = mapped_column(String(40))  # audience_question | desired_outcome | format_preference ...
    kind: Mapped[str] = mapped_column(String(20))          # observed | computed | ai_hypothesis
    statement: Mapped[str] = mapped_column(Text)
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    source: Mapped[str] = mapped_column(String(60))
    confidence: Mapped[str] = mapped_column(String(10), default="low")
    region_code: Mapped[str | None] = mapped_column(String(2))
    language: Mapped[str | None] = mapped_column(String(16))
    retrieved_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class QuotaLedger(Base):
    """One row per YouTube Data API call. Day = Pacific date, because Google resets quota at
    midnight America/Los_Angeles. Persisted, so the budget survives restarts."""

    __tablename__ = "youtube_quota_ledger"
    __table_args__ = (Index("ix_quota_ledger_day_ws", "quota_day", "workspace_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int | None] = mapped_column(ForeignKey("workspaces.id", ondelete="SET NULL"))
    quota_day: Mapped[date] = mapped_column(Date)
    endpoint: Mapped[str] = mapped_column(String(40))
    units: Mapped[int] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(String(30), default="ok")  # ok | error | quota_exceeded
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
