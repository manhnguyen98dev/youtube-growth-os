"""ORM models for Milestone 7 — Audience Comment Insights & own-channel learning (spec §27, §25.3).

Privacy: comment authors are never stored (no name, no channel id, no avatar). We keep a short excerpt
(<= 300 chars), its like/reply counts and the video/comment ids so every insight links back to its source.
Raw comments older than the retention window are deleted by `audience.prune`; clusters keep only counts
and up to 5 sample excerpts.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models import TS, utcnow


class CommentRun(Base):
    __tablename__ = "comment_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    scope: Mapped[str] = mapped_column(String(20))                  # competitors | own
    status: Mapped[str] = mapped_column(String(20), default="running")
    videos: Mapped[int] = mapped_column(Integer, default=0)
    comments: Mapped[int] = mapped_column(Integer, default=0)
    disabled: Mapped[int] = mapped_column(Integer, default=0)
    quota_units: Mapped[int] = mapped_column(Integer, default=0)
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text)
    actor: Mapped[str | None] = mapped_column(String(100))
    started_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(TS)


class CommentRecord(Base):
    __tablename__ = "comment_records"
    __table_args__ = (UniqueConstraint("workspace_id", "youtube_comment_id", name="uq_comment_records_ws_comment"),
                      Index("ix_comment_records_ws_video", "workspace_id", "youtube_video_id"))

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("comment_runs.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(String(20))                 # competitor | own
    youtube_video_id: Mapped[str] = mapped_column(String(32))
    video_title: Mapped[str] = mapped_column(String(300), default="")
    youtube_comment_id: Mapped[str] = mapped_column(String(128))
    excerpt: Mapped[str] = mapped_column(Text)                      # <= 300 chars, exact wording
    like_count: Mapped[int] = mapped_column(Integer, default=0)
    reply_count: Mapped[int] = mapped_column(Integer, default=0)
    published_at: Mapped[datetime | None] = mapped_column(TS)
    language: Mapped[str | None] = mapped_column(String(16))
    category: Mapped[str] = mapped_column(String(20))               # question | confusion | objection | request | praise | other
    theme: Mapped[str | None] = mapped_column(String(120))
    creator_replied: Mapped[bool] = mapped_column(Boolean, default=False)
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False)
    retrieved_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class CommentCluster(Base):
    """Aggregate theme: never about one person. Samples are short exact excerpts, labelled as such."""

    __tablename__ = "comment_clusters"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("comment_runs.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(String(20))
    category: Mapped[str] = mapped_column(String(20))
    theme: Mapped[str] = mapped_column(String(120))
    label: Mapped[str] = mapped_column(String(300))                 # our paraphrase (kind=template)
    comments: Mapped[int] = mapped_column(Integer, default=0)
    videos: Mapped[int] = mapped_column(Integer, default=0)
    likes: Mapped[int] = mapped_column(Integer, default=0)
    score: Mapped[float] = mapped_column(Float, default=0)
    samples: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)   # [{excerpt, comment_id, video_id, likes}]
    video_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="new")             # new | used | dismissed
    idea_id: Mapped[int | None] = mapped_column(ForeignKey("content_ideas.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TS, default=utcnow, onupdate=utcnow)


class ReplyDraft(Base):
    """Draft-only: the app never posts. The user copies an approved draft and replies in YouTube Studio."""

    __tablename__ = "reply_drafts"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    comment_id: Mapped[int] = mapped_column(ForeignKey("comment_records.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(20), default="template")         # template | ai | user
    status: Mapped[str] = mapped_column(String(20), default="draft")          # draft | approved | done | dismissed
    decided_by: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TS, default=utcnow, onupdate=utcnow)


class OwnVideoMetric(Base):
    """Studio-only metrics (impressions, CTR, watch time, retention) imported from a YouTube Studio CSV export.
    Public counters (views/likes/comments) come from video_snapshots via the Data API."""

    __tablename__ = "own_video_metrics"
    __table_args__ = (UniqueConstraint("workspace_id", "youtube_video_id", "period", name="uq_own_video_metrics"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    youtube_video_id: Mapped[str] = mapped_column(String(32))
    period: Mapped[str] = mapped_column(String(60))                 # label of the export range
    views: Mapped[int | None] = mapped_column(BigInteger)
    impressions: Mapped[int | None] = mapped_column(BigInteger)
    ctr_percent: Mapped[float | None] = mapped_column(Float)
    watch_time_hours: Mapped[float | None] = mapped_column(Float)
    avg_view_duration_seconds: Mapped[int | None] = mapped_column(Integer)
    avg_percentage_viewed: Mapped[float | None] = mapped_column(Float)
    subscribers_gained: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(40), default="studio_csv")
    imported_by: Mapped[str | None] = mapped_column(String(100))
    imported_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class LearningInsight(Base):
    """Computed from the channel's own results; feeds idea ranking and template choice. Never AI-claimed."""

    __tablename__ = "learning_insights"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    dimension: Mapped[str] = mapped_column(String(30))              # pillar | format | title_template | template | hook
    value: Mapped[str] = mapped_column(String(200))
    videos: Mapped[int] = mapped_column(Integer)
    median_ratio: Mapped[float | None] = mapped_column(Float)       # median views/day ÷ channel median
    median_ctr: Mapped[float | None] = mapped_column(Float)
    median_avg_pct: Mapped[float | None] = mapped_column(Float)
    confidence: Mapped[str] = mapped_column(String(10))             # low | medium | high (by sample size)
    statement: Mapped[str] = mapped_column(Text)
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    computed_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
