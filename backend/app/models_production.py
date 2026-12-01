"""ORM models for Milestone 5 — Content planner and production (spec §25.2, §25.3).

- production_templates: channel-specific templates (hook, structure, pacing, title + thumbnail principles)
  derived from several winning references; references kept as provenance, never copied.
- production_projects: one per selected idea; holds the structured script (versioned counter), SEO draft
  and the link to the immutable video package created at the end.
- production_stages: the 16-stage pipeline; a stage that needs a tool without a supported API waits in
  `waiting_for_manual_action` with a task card. Nothing is marked done unless its artifact exists.
- production_tasks: human task cards (exact prompts / instructions / expected files).
- production_assets: every imported or generated file with sha256, technical metadata and provenance.
- production_qa_runs: technical / editorial / rights QA reports (append-only).
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, Date, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models import TS, utcnow


class ProductionTemplate(Base):
    __tablename__ = "production_templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    format: Mapped[str] = mapped_column(String(30))                 # short_candidate | long_form_candidate
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    hook_type: Mapped[str] = mapped_column(String(40))
    structure: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)   # [{key,label,target_seconds,guide}]
    pacing: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)            # words/sec, cut interval…
    title_patterns: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    thumbnail_principles: Mapped[list[str]] = mapped_column(JSON, default=list)
    references: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # provenance only
    source: Mapped[str] = mapped_column(String(30), default="derived")             # derived | user
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TS, default=utcnow, onupdate=utcnow)


class ProductionProject(Base):
    __tablename__ = "production_projects"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    idea_id: Mapped[int | None] = mapped_column(ForeignKey("content_ideas.id", ondelete="SET NULL"), index=True)
    template_id: Mapped[int | None] = mapped_column(ForeignKey("production_templates.id", ondelete="SET NULL"))
    package_id: Mapped[int | None] = mapped_column(ForeignKey("video_packages.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(300))
    format: Mapped[str] = mapped_column(String(30))
    language: Mapped[str | None] = mapped_column(String(16))
    # planning | in_production | waiting_manual | qa_failed | ready_for_approval | submitted | cancelled
    status: Mapped[str] = mapped_column(String(30), default="in_production", index=True)
    planned_publish_date: Mapped[date | None] = mapped_column(Date)
    brief: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)        # research brief (evidence snapshot)
    sources: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # [{url, title, note, added_by}]
    outline: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    script: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)       # {revision, status, sections:[…]}
    shotlist: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    seo: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    confirmations: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # fact_check / rights, who + when
    options: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)        # burn_captions, voice_provider…
    created_by: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TS, default=utcnow, onupdate=utcnow)

    stages: Mapped[list[ProductionStage]] = relationship(order_by="ProductionStage.position", cascade="all, delete-orphan")


class ProductionStage(Base):
    __tablename__ = "production_stages"
    __table_args__ = (UniqueConstraint("project_id", "key", name="uq_production_stage_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("production_projects.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    key: Mapped[str] = mapped_column(String(40))
    mode: Mapped[str] = mapped_column(String(20))           # auto | manual | hybrid
    # pending | waiting_for_manual_action | done | skipped | failed
    status: Mapped[str] = mapped_column(String(30), default="pending")
    provider: Mapped[str | None] = mapped_column(String(40))
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime | None] = mapped_column(TS)
    finished_at: Mapped[datetime | None] = mapped_column(TS)


class ProductionTask(Base):
    __tablename__ = "production_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("production_projects.id", ondelete="CASCADE"), index=True)
    stage_key: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(300))
    tool: Mapped[str | None] = mapped_column(String(80))
    instructions: Mapped[str] = mapped_column(Text)
    prompts: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    expected: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)   # {kind, min_count, drop_folder}
    status: Mapped[str] = mapped_column(String(20), default="open")       # open | done | skipped | cancelled
    resolution_note: Mapped[str | None] = mapped_column(Text)
    resolved_by: Mapped[str | None] = mapped_column(String(80))
    resolved_at: Mapped[datetime | None] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class ProductionAsset(Base):
    __tablename__ = "production_assets"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("production_projects.id", ondelete="CASCADE"), index=True)
    # voiceover | image | video_clip | music | sfx | render | subtitle | thumbnail | other
    kind: Mapped[str] = mapped_column(String(20), index=True)
    filename: Mapped[str] = mapped_column(String(300))
    rel_path: Mapped[str] = mapped_column(String(500))      # relative to the media root
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    mime: Mapped[str | None] = mapped_column(String(80))
    duration_seconds: Mapped[float | None] = mapped_column(Float)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    # generated_local | imported_manual | ai_tool_manual | user_recorded | local_tts
    origin: Mapped[str] = mapped_column(String(30))
    license: Mapped[str | None] = mapped_column(String(200))
    ai_generated: Mapped[bool] = mapped_column(Boolean, default=False)
    provenance: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    position: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class ProductionQaRun(Base):
    __tablename__ = "production_qa_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("production_projects.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))          # technical | editorial | rights
    passed: Mapped[bool] = mapped_column(Boolean)
    checks: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)   # [{key,label,status,detail}]
    render_asset_id: Mapped[int | None] = mapped_column(ForeignKey("production_assets.id", ondelete="SET NULL"))
    script_revision: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
