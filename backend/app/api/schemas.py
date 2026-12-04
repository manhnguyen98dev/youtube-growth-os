from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models import ApprovalStatus, AuthorizationStatus, PackageState, Visibility, WorkspaceStatus


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class WorkspaceCreate(BaseModel):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,79}$")
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    market_country: str = Field(default="US", pattern=r"^[A-Z]{2}$")
    language: str = Field(default="en", max_length=16)
    timezone: str = "Asia/Ho_Chi_Minh"
    priority: int = Field(default=5, ge=1, le=10)
    content_strategy: str = Field(default="mixed", pattern=r"^(shorts|long_form|mixed)$")
    daily_youtube_quota_units: int = Field(default=2000, ge=0, le=100_000)
    monthly_ai_budget_vnd: int = Field(default=150_000, ge=0)
    status: WorkspaceStatus = WorkspaceStatus.active

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        from zoneinfo import ZoneInfo
        ZoneInfo(v)
        return v


class WorkspacePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    market_country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    language: str | None = None
    timezone: str | None = None
    priority: int | None = Field(default=None, ge=1, le=10)
    status: WorkspaceStatus | None = None
    content_strategy: str | None = Field(default=None, pattern=r"^(shorts|long_form|mixed)$")
    daily_youtube_quota_units: int | None = Field(default=None, ge=0)
    monthly_ai_budget_vnd: int | None = Field(default=None, ge=0)


class ChannelAuthOut(ORM):
    id: int
    youtube_channel_id: str
    channel_title: str
    status: AuthorizationStatus
    is_mock: bool
    scopes: list[str]
    verified_at: datetime | None


class WorkspaceOut(ORM):
    id: int
    slug: str
    name: str
    description: str | None
    market_country: str
    language: str
    timezone: str
    priority: int
    status: WorkspaceStatus
    content_strategy: str
    daily_youtube_quota_units: int
    monthly_ai_budget_vnd: int
    created_at: datetime
    authorization: ChannelAuthOut | None = None


class ConnectYouTubeIn(BaseModel):
    account_subject: str
    channel_id: str = Field(pattern=r"^UC[A-Za-z0-9_-]{22}$")


class VersionIn(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=5000)
    tags: list[str] = Field(default_factory=list)
    category_id: str | None = None
    playlist_id: str | None = None
    language: str | None = None
    visibility: Visibility = Visibility.private
    scheduled_publish_at: datetime | None = None
    video_asset_ref: str | None = None
    video_asset_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    thumbnail_asset_ref: str | None = None
    thumbnail_asset_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    synthetic_media_disclosure: bool = False
    evidence_links: list[str] = Field(default_factory=list)

    @field_validator("scheduled_publish_at")
    @classmethod
    def _aware(cls, v: datetime | None) -> datetime | None:
        if v is not None and v.tzinfo is None:
            raise ValueError("scheduled_publish_at must include a timezone offset")
        return v


class VersionOut(ORM):
    id: int
    version_number: int
    title: str
    description: str
    tags: list[str]
    category_id: str | None
    playlist_id: str | None
    language: str | None
    visibility: Visibility
    scheduled_publish_at: datetime | None
    video_asset_ref: str | None
    video_asset_sha256: str | None = None
    thumbnail_asset_ref: str | None
    thumbnail_asset_sha256: str | None = None
    target_channel_id: str
    synthetic_media_disclosure: bool
    qa_warnings: list[str]
    evidence_links: list[str]
    content_hash: str
    created_by: str
    created_at: datetime


class PackageCreate(BaseModel):
    working_title: str = Field(min_length=1, max_length=300)
    content_format: str = Field(default="long_form_candidate",
                                pattern=r"^(short_candidate|long_form_candidate|unknown)$")


class PackageOut(ORM):
    id: int
    workspace_id: int
    working_title: str
    content_format: str
    state: PackageState
    current_version: VersionOut | None
    created_at: datetime
    updated_at: datetime


class TransitionIn(BaseModel):
    to_state: PackageState


class QAIn(BaseModel):
    passed: bool
    warnings: list[str] = Field(default_factory=list)


class ApproveIn(BaseModel):
    workspace_id: int
    version_id: int
    content_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    target_channel_id: str
    note: str | None = None


class DecisionIn(BaseModel):
    workspace_id: int
    note: str | None = None


class ScopedIn(BaseModel):
    workspace_id: int


class ApprovalOut(ORM):
    id: int
    workspace_id: int
    package_id: int
    version_id: int
    content_hash: str
    target_channel_id: str
    status: ApprovalStatus
    requested_at: datetime
    decided_at: datetime | None
    decided_by: str | None
    decision_note: str | None


class ApprovalDetailOut(ApprovalOut):
    workspace_name: str
    channel_title: str | None
    channel_is_mock: bool
    package_state: PackageState
    working_title: str
    version: VersionOut
    is_current_version: bool


class EventOut(ORM):
    id: int
    package_id: int
    approval_request_id: int | None
    version_id: int | None
    event_type: str
    from_state: str | None
    to_state: str | None
    actor: str
    note: str | None
    payload: dict[str, Any]
    created_at: datetime


class PublishingJobOut(ORM):
    id: int
    package_id: int
    version_id: int
    action: str
    target_channel_id: str
    youtube_video_id: str | None
    readback_channel_id: str | None
    readback_privacy_status: str | None
    status: str
    is_mock: bool
    error: str | None
    created_at: datetime


class JobOut(ORM):
    id: int
    workspace_id: int | None
    job_type: str
    status: str
    attempts: int
    last_error: str | None
    created_at: datetime
