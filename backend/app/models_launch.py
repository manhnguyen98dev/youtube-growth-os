"""ORM models for Milestone 4 — Channel Launch Studio (spec §24, §25.1).

- channel_plans: versioned launch plans (never overwritten; a new generate = a new version).
  `payload` holds positioning, name candidates, description, channel keywords, pillars, exclusions,
  visual brief, playlists and cadence. `user_edits` keeps the user's own overrides separately so the
  generated evidence stays auditable.
- content_ideas: the evidence-linked backlog (first 30 ideas + manual ideas). Shorts and long-form are
  separate formats with separate benchmarks.
- launch_checklist_items: user-controlled setup steps (the app never creates channels or changes
  branding/permissions itself).
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Date, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models import TS, utcnow


class ChannelPlan(Base):
    __tablename__ = "channel_plans"
    __table_args__ = (UniqueConstraint("workspace_id", "version", name="uq_channel_plans_version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="draft")      # draft | accepted | archived
    method: Mapped[str] = mapped_column(String(40), default="deterministic_v1")
    brief_id: Mapped[int | None] = mapped_column(ForeignKey("market_briefs.id", ondelete="SET NULL"))
    inputs: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)    # what evidence was used (ids, counts)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    user_edits: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    ai_status: Mapped[str] = mapped_column(String(40), default="not_configured")
    created_by: Mapped[str | None] = mapped_column(String(80))
    generated_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    accepted_at: Mapped[datetime | None] = mapped_column(TS)
    updated_at: Mapped[datetime] = mapped_column(TS, default=utcnow, onupdate=utcnow)


class ContentIdea(Base):
    __tablename__ = "content_ideas"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("channel_plans.id", ondelete="SET NULL"), index=True)
    rank: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(30), default="plan_generator")   # plan_generator | manual
    title: Mapped[str] = mapped_column(String(300))                 # working title (not final)
    format: Mapped[str] = mapped_column(String(30))                 # short_candidate | long_form_candidate
    target_duration_seconds: Mapped[int | None] = mapped_column(Integer)
    language: Mapped[str | None] = mapped_column(String(16))
    pillar: Mapped[str | None] = mapped_column(String(200))
    audience: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)        # segment + insight addressed
    primary_keyword: Mapped[dict[str, Any] | None] = mapped_column(JSON)       # {id, phrase, status}
    secondary_keywords: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    competitor_refs: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    pattern: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)         # winning pattern being adapted
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    confidence: Mapped[str] = mapped_column(String(10), default="low")
    is_experiment: Mapped[bool] = mapped_column(Boolean, default=False)
    adaptation_plan: Mapped[str | None] = mapped_column(Text)
    effort: Mapped[str] = mapped_column(String(10), default="medium")           # low | medium | high
    required_assets: Mapped[list[str]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="proposed")         # proposed | selected | rejected
    notes: Mapped[str | None] = mapped_column(Text)
    planned_for: Mapped[date | None] = mapped_column(Date)          # content planner slot (M5)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TS, default=utcnow, onupdate=utcnow)


class LaunchChecklistItem(Base):
    __tablename__ = "launch_checklist_items"
    __table_args__ = (UniqueConstraint("plan_id", "key", name="uq_launch_checklist_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("channel_plans.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    key: Mapped[str] = mapped_column(String(60))
    section: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(300))
    instructions: Mapped[str] = mapped_column(Text)
    link: Mapped[str | None] = mapped_column(String(300))
    user_controlled: Mapped[bool] = mapped_column(Boolean, default=True)
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    done_at: Mapped[datetime | None] = mapped_column(TS)
    done_by: Mapped[str | None] = mapped_column(String(80))
