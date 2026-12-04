"""ORM models for Milestone 1 (multi-channel foundation + approval-state model).

Rules:
- All timestamps are timezone-aware UTC.
- Every channel-specific table carries workspace_id (FK) so the service layer can
  enforce row-level isolation.
- video_versions rows are immutable once created; edits create a new version.
"""
from __future__ import annotations

import enum
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


def _enum(e: type[enum.Enum], name: str) -> Enum:
    # Store enum *values* as VARCHAR + CHECK so SQLite and PostgreSQL behave the same.
    return Enum(e, name=name, native_enum=False, length=40, values_callable=lambda x: [m.value for m in x])


class UTCDateTime(TypeDecorator):
    """Always stores UTC and always returns timezone-aware UTC, on SQLite and PostgreSQL alike."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("Naive datetimes are not allowed; use timezone-aware UTC")
        value = value.astimezone(UTC)
        return value.replace(tzinfo=None) if dialect.name == "sqlite" else value

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


TS = UTCDateTime()


class WorkspaceStatus(str, enum.Enum):
    draft = "draft"          # still being researched in the "Kênh mới" wizard; no automation runs
    active = "active"
    paused = "paused"
    archived = "archived"


class AuthorizationStatus(str, enum.Enum):
    active = "active"
    revoked = "revoked"
    expired = "expired"


class PackageState(str, enum.Enum):
    draft = "draft"
    research_ready = "research_ready"
    production_in_progress = "production_in_progress"
    qa_failed = "qa_failed"
    qa_passed = "qa_passed"
    awaiting_approval = "awaiting_approval"
    approved = "approved"
    uploading_private = "uploading_private"
    uploaded_private = "uploaded_private"
    scheduled = "scheduled"
    published = "published"
    verified = "verified"
    rejected = "rejected"
    changes_requested = "changes_requested"
    upload_failed = "upload_failed"
    approval_expired = "approval_expired"
    cancelled = "cancelled"


class ApprovalStatus(str, enum.Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"
    changes_requested = "changes_requested"
    expired = "expired"
    cancelled = "cancelled"


class Visibility(str, enum.Enum):
    private = "private"
    unlisted = "unlisted"
    public = "public"


class JobStatus(str, enum.Enum):
    queued = "queued"
    running = "running"
    paused = "paused"
    succeeded = "succeeded"
    failed = "failed"
    interrupted = "interrupted"
    cancelled = "cancelled"


class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    market_country: Mapped[str] = mapped_column(String(2), default="US")  # ISO 3166-1 alpha-2
    language: Mapped[str] = mapped_column(String(16), default="en")       # BCP-47
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Ho_Chi_Minh")
    priority: Mapped[int] = mapped_column(Integer, default=5)            # 1 = highest
    status: Mapped[WorkspaceStatus] = mapped_column(_enum(WorkspaceStatus, "workspace_status"), default=WorkspaceStatus.active)
    content_strategy: Mapped[str] = mapped_column(String(20), default="mixed")  # shorts | long_form | mixed
    daily_youtube_quota_units: Mapped[int] = mapped_column(Integer, default=2000)
    monthly_ai_budget_vnd: Mapped[int] = mapped_column(Integer, default=150_000)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TS, default=utcnow, onupdate=utcnow)

    authorization: Mapped[ChannelAuthorization | None] = relationship(
        primaryjoin="and_(Workspace.id==ChannelAuthorization.workspace_id, ChannelAuthorization.status=='active')",
        viewonly=True, uselist=False,
    )


class WorkspaceSetting(Base):
    __tablename__ = "workspace_settings"
    __table_args__ = (UniqueConstraint("workspace_id", "key", name="uq_workspace_settings_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(100))
    value: Mapped[Any] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(TS, default=utcnow, onupdate=utcnow)


class YouTubeAccount(Base):
    """An authorized Google identity. Tokens are NOT stored here, only a reference
    to the OS credential store (Windows Credential Manager) or an encrypted vault entry."""

    __tablename__ = "youtube_accounts"
    __table_args__ = (UniqueConstraint("provider", "google_subject", name="uq_youtube_accounts_subject"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(20))  # mock | google
    google_subject: Mapped[str] = mapped_column(String(128))  # stable account id ("sub"), not email
    display_label: Mapped[str] = mapped_column(String(200))
    token_ref: Mapped[str | None] = mapped_column(String(200))  # e.g. "wincred:GrowthOS/yt/123"
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class ChannelAuthorization(Base):
    """Maps exactly one workspace to exactly one explicitly selected YouTube channel."""

    __tablename__ = "channel_authorizations"
    # At most one ACTIVE authorization per workspace, and a channel may be actively
    # mapped to at most one workspace (prevents cross-posting to the wrong channel).
    __table_args__ = (
        Index("uq_active_auth_per_workspace", "workspace_id", unique=True,
              sqlite_where=text("status = 'active'"), postgresql_where=text("status = 'active'")),
        Index("uq_active_auth_per_channel", "youtube_channel_id", unique=True,
              sqlite_where=text("status = 'active'"), postgresql_where=text("status = 'active'")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    youtube_account_id: Mapped[int] = mapped_column(ForeignKey("youtube_accounts.id", ondelete="RESTRICT"), index=True)
    youtube_channel_id: Mapped[str] = mapped_column(String(64), index=True)  # UC...
    channel_title: Mapped[str] = mapped_column(String(200))
    scopes: Mapped[list[str]] = mapped_column(JSON, default=list)
    status: Mapped[AuthorizationStatus] = mapped_column(_enum(AuthorizationStatus, "authorization_status"), default=AuthorizationStatus.active)
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False)
    verified_at: Mapped[datetime | None] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(TS)


class VideoPackage(Base):
    __tablename__ = "video_packages"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    working_title: Mapped[str] = mapped_column(String(300))
    content_format: Mapped[str] = mapped_column(String(30), default="long_form_candidate")
    state: Mapped[PackageState] = mapped_column(_enum(PackageState, "package_state"), default=PackageState.draft, index=True)
    current_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("video_versions.id", use_alter=True, name="fk_package_current_version", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TS, default=utcnow, onupdate=utcnow)

    versions: Mapped[list[VideoVersion]] = relationship(
        back_populates="package", foreign_keys="VideoVersion.package_id", order_by="VideoVersion.version_number"
    )
    current_version: Mapped[VideoVersion | None] = relationship(foreign_keys=[current_version_id], post_update=True)


class VideoVersion(Base):
    """Immutable snapshot of everything that would be published."""

    __tablename__ = "video_versions"
    __table_args__ = (UniqueConstraint("package_id", "version_number", name="uq_video_versions_number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    package_id: Mapped[int] = mapped_column(ForeignKey("video_packages.id", ondelete="CASCADE"), index=True)
    version_number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(100))  # YouTube title max 100 chars
    description: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    category_id: Mapped[str | None] = mapped_column(String(10))
    playlist_id: Mapped[str | None] = mapped_column(String(64))
    language: Mapped[str | None] = mapped_column(String(16))
    visibility: Mapped[Visibility] = mapped_column(_enum(Visibility, "visibility"), default=Visibility.private)
    scheduled_publish_at: Mapped[datetime | None] = mapped_column(TS)
    video_asset_ref: Mapped[str | None] = mapped_column(String(500))
    video_asset_sha256: Mapped[str | None] = mapped_column(String(64))
    thumbnail_asset_ref: Mapped[str | None] = mapped_column(String(500))
    thumbnail_asset_sha256: Mapped[str | None] = mapped_column(String(64))
    target_channel_id: Mapped[str] = mapped_column(String(64))
    synthetic_media_disclosure: Mapped[bool] = mapped_column(Boolean, default=False)
    qa_warnings: Mapped[list[str]] = mapped_column(JSON, default=list)
    evidence_links: Mapped[list[str]] = mapped_column(JSON, default=list)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    created_by: Mapped[str] = mapped_column(String(100), default="system")
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)

    package: Mapped[VideoPackage] = relationship(back_populates="versions", foreign_keys=[package_id])


class ApprovalRequest(Base):
    __tablename__ = "approval_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    package_id: Mapped[int] = mapped_column(ForeignKey("video_packages.id", ondelete="CASCADE"), index=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("video_versions.id", ondelete="CASCADE"), index=True)
    content_hash: Mapped[str] = mapped_column(String(64))
    target_channel_id: Mapped[str] = mapped_column(String(64))
    status: Mapped[ApprovalStatus] = mapped_column(_enum(ApprovalStatus, "approval_status"), default=ApprovalStatus.pending, index=True)
    requested_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(TS)
    decided_by: Mapped[str | None] = mapped_column(String(100))
    decision_note: Mapped[str | None] = mapped_column(Text)

    version: Mapped[VideoVersion] = relationship()
    package: Mapped[VideoPackage] = relationship()


class ApprovalEvent(Base):
    """Append-only audit trail of every state change on a package / approval."""

    __tablename__ = "approval_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    package_id: Mapped[int] = mapped_column(ForeignKey("video_packages.id", ondelete="CASCADE"), index=True)
    approval_request_id: Mapped[int | None] = mapped_column(ForeignKey("approval_requests.id", ondelete="SET NULL"))
    version_id: Mapped[int | None] = mapped_column(ForeignKey("video_versions.id", ondelete="SET NULL"))
    event_type: Mapped[str] = mapped_column(String(60))
    from_state: Mapped[str | None] = mapped_column(String(40))
    to_state: Mapped[str | None] = mapped_column(String(40))
    actor: Mapped[str] = mapped_column(String(100))
    note: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow, index=True)


class PublishingJob(Base):
    __tablename__ = "publishing_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    package_id: Mapped[int] = mapped_column(ForeignKey("video_packages.id", ondelete="CASCADE"), index=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("video_versions.id", ondelete="CASCADE"))
    approval_request_id: Mapped[int] = mapped_column(ForeignKey("approval_requests.id", ondelete="RESTRICT"))
    action: Mapped[str] = mapped_column(String(30))  # upload_private | schedule | publish
    target_channel_id: Mapped[str] = mapped_column(String(64))
    youtube_video_id: Mapped[str | None] = mapped_column(String(32))
    readback_channel_id: Mapped[str | None] = mapped_column(String(64))
    readback_privacy_status: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(30), default="queued")
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(TS)


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_workspace_type_status", "workspace_id", "job_type", "status"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int | None] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    job_type: Mapped[str] = mapped_column(String(60))
    status: Mapped[JobStatus] = mapped_column(_enum(JobStatus, "job_status"), default=JobStatus.queued)
    priority: Mapped[int] = mapped_column(Integer, default=5)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    idempotency_key: Mapped[str | None] = mapped_column(String(120), unique=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(TS)
    finished_at: Mapped[datetime | None] = mapped_column(TS)


class AppSetting(Base):
    """Global settings. Secrets are stored as references (is_secret_ref=True), never plaintext."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)
    is_secret_ref: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(TS, default=utcnow, onupdate=utcnow)


# Milestone 2 tables (registered on the same metadata)
from app import models_research as _m2  # noqa: E402,F401
from app import models_keywords as _m3  # noqa: E402,F401
from app import models_launch as _m4  # noqa: E402,F401
from app import models_production as _m5  # noqa: E402,F401
from app import models_audience as _m7  # noqa: E402,F401
from app import models_music as _m9  # noqa: E402,F401
