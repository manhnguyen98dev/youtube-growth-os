"""ORM models for Milestone 3 — Keyword Lab (spec §23).

- keyword_candidates: one normalized phrase per workspace, original phrasing + sources preserved.
- keyword_search_audits / keyword_search_results: every 10-result relevance test, with the exact
  query settings and every result id/url/classification/reason (never overwritten; history kept).
- vidiq_keyword_metrics: ONLY fields actually returned by vidIQ (API or user export). Missing
  fields stay missing; YouTube relevance and vidIQ metrics are separate columns/records.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models import TS, utcnow


class KeywordCandidate(Base):
    __tablename__ = "keyword_candidates"
    __table_args__ = (UniqueConstraint("workspace_id", "kind", "normalized", name="uq_keyword_candidates_norm"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))            # keyword | hashtag
    phrase: Mapped[str] = mapped_column(String(200))         # original phrasing (first seen)
    normalized: Mapped[str] = mapped_column(String(200))
    variants: Mapped[list[str]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="candidate")  # candidate | passed | failed | provisional | archived
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # competitor performance context
    latest_audit_id: Mapped[int | None] = mapped_column(ForeignKey("keyword_search_audits.id", use_alter=True,
                                                                     name="fk_keyword_latest_audit", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TS, default=utcnow, onupdate=utcnow)

    sources: Mapped[list[KeywordSource]] = relationship(back_populates="candidate", cascade="all, delete-orphan")


class KeywordSource(Base):
    __tablename__ = "keyword_sources"
    __table_args__ = (UniqueConstraint("candidate_id", "source_type", "ref", name="uq_keyword_sources_ref"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("keyword_candidates.id", ondelete="CASCADE"), index=True)
    # breakout_hashtag | competitor_term | competitor_tag | audience_question | manual
    source_type: Mapped[str] = mapped_column(String(30))
    ref: Mapped[str] = mapped_column(String(200))             # brief id / video id / insight id / "manual"
    original: Mapped[str] = mapped_column(String(400))
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)

    candidate: Mapped[KeywordCandidate] = relationship(back_populates="sources")


class KeywordSearchAudit(Base):
    __tablename__ = "keyword_search_audits"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("keyword_candidates.id", ondelete="CASCADE"), index=True)
    query: Mapped[str] = mapped_column(String(200))
    region_code: Mapped[str | None] = mapped_column(String(2))
    relevance_language: Mapped[str | None] = mapped_column(String(16))
    search_mode: Mapped[str] = mapped_column(String(80), default="youtube_data_api_v3 search.list order=relevance type=video")
    personalized: Mapped[bool] = mapped_column(Boolean, default=False)
    results_inspected: Mapped[int] = mapped_column(Integer, default=0)
    same_topic: Mapped[int] = mapped_column(Integer, default=0)
    related_topic: Mapped[int] = mapped_column(Integer, default=0)
    not_relevant: Mapped[int] = mapped_column(Integer, default=0)
    uncertain: Mapped[int] = mapped_column(Integer, default=0)
    score: Mapped[float] = mapped_column(Float, default=0.0)          # same_topic_count / 10 * 10
    threshold: Mapped[float] = mapped_column(Float, default=5.0)
    passed: Mapped[bool] = mapped_column(Boolean, default=False)       # score > threshold
    provisional: Mapped[bool] = mapped_column(Boolean, default=False)  # fewer than 10 results inspected
    classifier: Mapped[str] = mapped_column(String(40), default="rules_v1")
    quota_cost: Mapped[int] = mapped_column(Integer, default=100)
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False)
    executed_at: Mapped[datetime] = mapped_column(TS, default=utcnow, index=True)

    results: Mapped[list[KeywordSearchResult]] = relationship(order_by="KeywordSearchResult.rank", cascade="all, delete-orphan")


class KeywordSearchResult(Base):
    __tablename__ = "keyword_search_results"
    __table_args__ = (Index("ix_keyword_search_results_audit_rank", "audit_id", "rank"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    audit_id: Mapped[int] = mapped_column(ForeignKey("keyword_search_audits.id", ondelete="CASCADE"))
    rank: Mapped[int] = mapped_column(Integer)
    youtube_video_id: Mapped[str] = mapped_column(String(32))
    url: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(300))
    channel_title: Mapped[str | None] = mapped_column(String(300))
    published_at: Mapped[datetime | None] = mapped_column(TS)
    classification: Mapped[str] = mapped_column(String(20))   # same_topic | related_topic | not_relevant | uncertain
    reason: Mapped[str] = mapped_column(Text)


class VidiqKeywordMetric(Base):
    __tablename__ = "vidiq_keyword_metrics"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("keyword_candidates.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(30))        # vidiq_api | vidiq_export | mock
    status: Mapped[str] = mapped_column(String(30))        # ok | not_found | unavailable
    geography: Mapped[str | None] = mapped_column(String(40))
    # Only what the provider returned, e.g. {"search_volume": 12000, "competition": 34}. Never filled in.
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    unavailable_fields: Mapped[list[str]] = mapped_column(JSON, default=list)
    definitions: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    note: Mapped[str | None] = mapped_column(Text)
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False)
    retrieved_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
