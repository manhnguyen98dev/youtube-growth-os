"""Video package lifecycle, immutable versions and the mandatory approval gate.

Core guarantees (spec §20.2, §26.2):
* A package can only reach `approved` through approve() — an explicit, authenticated
  user action that names the exact version id, content hash and destination channel.
* Any new version (title/description/tags/thumbnail/video/visibility/schedule change)
  expires an outstanding or granted approval.
* Scheduler/system actors can never approve.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import ApprovalGateError, Conflict, DestinationMismatch, InvalidTransition
from app.models import (
    ApprovalEvent,
    ApprovalRequest,
    ApprovalStatus,
    PackageState as S,
    VideoPackage,
    VideoVersion,
    Visibility,
)
from app.services.scope import active_authorization, get_scoped, get_workspace

ALLOWED_TRANSITIONS: dict[S, set[S]] = {
    S.draft: {S.research_ready, S.production_in_progress, S.cancelled},
    S.research_ready: {S.production_in_progress, S.cancelled},
    S.production_in_progress: {S.qa_passed, S.qa_failed, S.cancelled},
    S.qa_failed: {S.production_in_progress, S.cancelled},
    S.qa_passed: {S.awaiting_approval, S.production_in_progress, S.cancelled},
    S.awaiting_approval: {S.approved, S.rejected, S.changes_requested, S.approval_expired, S.cancelled},
    S.approved: {S.uploading_private, S.approval_expired, S.cancelled},
    S.uploading_private: {S.uploaded_private, S.upload_failed},
    S.upload_failed: {S.uploading_private, S.approval_expired, S.cancelled},
    S.uploaded_private: {S.scheduled, S.published, S.approval_expired, S.cancelled},
    S.scheduled: {S.verified},
    S.published: {S.verified},
    S.verified: set(),
    S.rejected: {S.production_in_progress, S.cancelled},
    S.changes_requested: {S.production_in_progress, S.cancelled},
    S.approval_expired: {S.production_in_progress, S.cancelled},
    S.cancelled: set(),
}

# States a user may request directly via the generic transition endpoint.
# Approval/upload/publish states are reachable ONLY through their dedicated guarded functions.
MANUAL_TARGETS = {S.research_ready, S.production_in_progress, S.cancelled}

# Changing content in these states invalidates an approval.
APPROVAL_SENSITIVE = {S.awaiting_approval, S.approved, S.upload_failed, S.uploaded_private}
EDITABLE = {S.draft, S.research_ready, S.production_in_progress, S.qa_failed, S.qa_passed,
            S.rejected, S.changes_requested, S.approval_expired} | APPROVAL_SENSITIVE

SYSTEM_ACTORS = {"system", "scheduler", "worker", "telegram", "ai", ""}


@dataclass
class VersionInput:
    title: str
    description: str = ""
    tags: list[str] | None = None
    category_id: str | None = None
    playlist_id: str | None = None
    language: str | None = None
    visibility: Visibility = Visibility.private
    scheduled_publish_at: datetime | None = None
    video_asset_ref: str | None = None
    video_asset_sha256: str | None = None
    thumbnail_asset_ref: str | None = None
    thumbnail_asset_sha256: str | None = None
    synthetic_media_disclosure: bool = False
    evidence_links: list[str] | None = None


def compute_content_hash(v: VideoVersion | dict[str, Any]) -> str:
    get = (lambda k: v.get(k)) if isinstance(v, dict) else (lambda k: getattr(v, k))
    sched = get("scheduled_publish_at")
    if isinstance(sched, datetime):
        if sched.tzinfo is None:
            sched = sched.replace(tzinfo=UTC)
        sched = sched.astimezone(UTC).isoformat()
    vis = get("visibility")
    canonical = {
        "title": get("title"),
        "description": get("description") or "",
        "tags": list(get("tags") or []),
        "category_id": get("category_id"),
        "playlist_id": get("playlist_id"),
        "language": get("language"),
        "visibility": vis.value if isinstance(vis, Visibility) else vis,
        "scheduled_publish_at": sched,
        "video": get("video_asset_sha256") or get("video_asset_ref"),
        "thumbnail": get("thumbnail_asset_sha256") or get("thumbnail_asset_ref"),
        "target_channel_id": get("target_channel_id"),
        "synthetic_media_disclosure": bool(get("synthetic_media_disclosure")),
    }
    blob = json.dumps(canonical, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _event(session: Session, pkg: VideoPackage, event_type: str, actor: str, *, frm: S | None = None,
           to: S | None = None, approval: ApprovalRequest | None = None, version_id: int | None = None,
           note: str | None = None, payload: dict | None = None) -> None:
    session.add(ApprovalEvent(
        workspace_id=pkg.workspace_id, package_id=pkg.id,
        approval_request_id=approval.id if approval else None,
        version_id=version_id or (approval.version_id if approval else pkg.current_version_id),
        event_type=event_type, from_state=frm.value if frm else None, to_state=to.value if to else None,
        actor=actor, note=note, payload=payload or {},
    ))


def _move(session: Session, pkg: VideoPackage, to: S, actor: str, event_type: str = "state_changed", **kw) -> None:
    frm = pkg.state
    if to not in ALLOWED_TRANSITIONS[frm]:
        raise InvalidTransition(f"Cannot move package from {frm.value} to {to.value}",
                                details={"from": frm.value, "to": to.value})
    pkg.state = to
    pkg.updated_at = datetime.now(UTC)
    _event(session, pkg, event_type, actor, frm=frm, to=to, **kw)


def _open_approval(session: Session, pkg: VideoPackage) -> ApprovalRequest | None:
    return session.scalar(select(ApprovalRequest).where(
        ApprovalRequest.package_id == pkg.id,
        ApprovalRequest.status.in_([ApprovalStatus.pending, ApprovalStatus.approved]),
    ).order_by(ApprovalRequest.id.desc()))


# ---------------------------------------------------------------- packages / versions

def create_package(session: Session, *, workspace_id: int, working_title: str,
                   content_format: str = "long_form_candidate", actor: str) -> VideoPackage:
    get_workspace(session, workspace_id)
    pkg = VideoPackage(workspace_id=workspace_id, working_title=working_title, content_format=content_format)
    session.add(pkg)
    session.flush()
    _event(session, pkg, "package_created", actor, to=S.draft)
    session.commit()
    return pkg


def add_version(session: Session, *, workspace_id: int, package_id: int, data: VersionInput, actor: str) -> VideoVersion:
    pkg = get_scoped(session, VideoPackage, package_id, workspace_id)
    if pkg.state not in EDITABLE:
        raise InvalidTransition(f"Package in state {pkg.state.value} cannot be edited")
    auth = active_authorization(session, workspace_id)
    if auth is None:
        raise Conflict("Connect a YouTube channel to this workspace before preparing a publish package.",
                       code="workspace_not_connected")

    last = max((v.version_number for v in pkg.versions), default=0)
    ver = VideoVersion(
        workspace_id=workspace_id, package_id=pkg.id, version_number=last + 1,
        title=data.title, description=data.description, tags=list(data.tags or []),
        category_id=data.category_id, playlist_id=data.playlist_id, language=data.language,
        visibility=data.visibility,
        scheduled_publish_at=data.scheduled_publish_at.astimezone(UTC) if data.scheduled_publish_at else None,
        video_asset_ref=data.video_asset_ref, video_asset_sha256=data.video_asset_sha256,
        thumbnail_asset_ref=data.thumbnail_asset_ref, thumbnail_asset_sha256=data.thumbnail_asset_sha256,
        target_channel_id=auth.youtube_channel_id,
        synthetic_media_disclosure=data.synthetic_media_disclosure,
        evidence_links=list(data.evidence_links or []), created_by=actor,
        content_hash="",
    )
    ver.content_hash = compute_content_hash(ver)
    prev = pkg.current_version
    if prev is not None and prev.content_hash == ver.content_hash:
        raise Conflict("No change compared with the current version.", code="no_change")
    session.add(ver)
    session.flush()
    pkg.current_version_id = ver.id
    pkg.current_version = ver
    _event(session, pkg, "version_created", actor, version_id=ver.id,
           payload={"version_number": ver.version_number, "content_hash": ver.content_hash})

    if pkg.state in APPROVAL_SENSITIVE:
        appr = _open_approval(session, pkg)
        if appr is not None:
            appr.status = ApprovalStatus.expired
            appr.decided_at = datetime.now(UTC)
            appr.decision_note = f"Superseded by version {ver.version_number}"
        _move(session, pkg, S.approval_expired, actor, "approval_expired", approval=appr,
              note=f"Package changed (v{ver.version_number}); previous approval is no longer valid")
    elif pkg.state in {S.qa_passed, S.qa_failed, S.rejected, S.changes_requested, S.draft, S.research_ready,
                       S.approval_expired}:
        # New content must go through QA again.
        _move(session, pkg, S.production_in_progress, actor, note="New version requires QA")
    session.commit()
    return ver


def transition(session: Session, *, workspace_id: int, package_id: int, to: S, actor: str) -> VideoPackage:
    if to not in MANUAL_TARGETS:
        raise InvalidTransition(f"State {to.value} can only be reached through its dedicated action")
    pkg = get_scoped(session, VideoPackage, package_id, workspace_id)
    if to == S.cancelled:
        appr = _open_approval(session, pkg)
        if appr is not None:
            appr.status = ApprovalStatus.cancelled
            appr.decided_at = datetime.now(UTC)
    _move(session, pkg, to, actor)
    session.commit()
    return pkg


def record_qa(session: Session, *, workspace_id: int, package_id: int, passed: bool,
              warnings: list[str], actor: str) -> VideoPackage:
    """Milestone-1 stand-in for the QA engine (Milestone 5). Records the outcome on the version."""
    pkg = get_scoped(session, VideoPackage, package_id, workspace_id)
    if pkg.current_version is None:
        raise Conflict("Package has no version to QA", code="no_version")
    if pkg.state != S.production_in_progress:
        raise InvalidTransition(f"QA can only run on production_in_progress, not {pkg.state.value}")
    # QA warnings are informational and stored outside the content hash.
    pkg.current_version.qa_warnings = list(warnings)
    _move(session, pkg, S.qa_passed if passed else S.qa_failed, actor, "qa_recorded",
          payload={"passed": passed, "warnings": warnings})
    session.commit()
    return pkg


def submit_for_approval(session: Session, *, workspace_id: int, package_id: int, actor: str) -> ApprovalRequest:
    pkg = get_scoped(session, VideoPackage, package_id, workspace_id)
    ver = pkg.current_version
    if ver is None:
        raise Conflict("Package has no version", code="no_version")
    if pkg.state != S.qa_passed:
        raise InvalidTransition(f"Only qa_passed packages can be submitted (current: {pkg.state.value})")
    _check_destination(session, workspace_id, ver.target_channel_id)
    appr = ApprovalRequest(workspace_id=workspace_id, package_id=pkg.id, version_id=ver.id,
                           content_hash=ver.content_hash, target_channel_id=ver.target_channel_id)
    session.add(appr)
    session.flush()
    _move(session, pkg, S.awaiting_approval, actor, "submitted_for_approval", approval=appr)
    session.commit()
    return appr


# ---------------------------------------------------------------- approval gate

def _check_destination(session: Session, workspace_id: int, channel_id: str) -> str:
    auth = active_authorization(session, workspace_id)
    if auth is None:
        raise DestinationMismatch("Workspace has no active YouTube channel authorization")
    if auth.youtube_channel_id != channel_id:
        raise DestinationMismatch(
            "Package targets a different channel than the workspace's authorized channel",
            details={"workspace_channel": auth.youtube_channel_id, "package_channel": channel_id})
    return auth.youtube_channel_id


def _assert_actor(actor: str) -> None:
    if actor.strip().lower() in SYSTEM_ACTORS:
        raise ApprovalGateError("Approval decisions require an authenticated human user action")


def approve(session: Session, *, workspace_id: int, approval_id: int, version_id: int, content_hash: str,
            target_channel_id: str, actor: str, note: str | None = None) -> ApprovalRequest:
    _assert_actor(actor)
    appr = get_scoped(session, ApprovalRequest, approval_id, workspace_id)
    pkg = appr.package
    if appr.status != ApprovalStatus.pending or pkg.state != S.awaiting_approval:
        raise ApprovalGateError(f"Approval request is {appr.status.value}; package is {pkg.state.value}",
                                code="approval_not_pending")
    ver = pkg.current_version
    if ver is None or ver.id != appr.version_id or version_id != appr.version_id:
        raise ApprovalGateError("The version you reviewed is not the current version", code="stale_version")
    actual = compute_content_hash(ver)
    if not (actual == ver.content_hash == appr.content_hash == content_hash):
        raise ApprovalGateError("Content hash mismatch: package changed since you reviewed it", code="hash_mismatch")
    if not (target_channel_id == appr.target_channel_id == ver.target_channel_id):
        raise DestinationMismatch("Confirmed channel does not match the package destination")
    _check_destination(session, workspace_id, target_channel_id)

    appr.status = ApprovalStatus.approved
    appr.decided_at = datetime.now(UTC)
    appr.decided_by = actor
    appr.decision_note = note
    _move(session, pkg, S.approved, actor, "approved", approval=appr, note=note,
          payload={"content_hash": content_hash, "target_channel_id": target_channel_id,
                   "title": ver.title, "visibility": ver.visibility.value,
                   "scheduled_publish_at": ver.scheduled_publish_at.isoformat() if ver.scheduled_publish_at else None})
    session.commit()
    return appr


def decide_negative(session: Session, *, workspace_id: int, approval_id: int, decision: ApprovalStatus,
                    actor: str, note: str | None) -> ApprovalRequest:
    assert decision in (ApprovalStatus.rejected, ApprovalStatus.changes_requested)
    _assert_actor(actor)
    appr = get_scoped(session, ApprovalRequest, approval_id, workspace_id)
    if appr.status != ApprovalStatus.pending:
        raise ApprovalGateError(f"Approval request is {appr.status.value}", code="approval_not_pending")
    appr.status = decision
    appr.decided_at = datetime.now(UTC)
    appr.decided_by = actor
    appr.decision_note = note
    to = S.rejected if decision == ApprovalStatus.rejected else S.changes_requested
    _move(session, appr.package, to, actor, decision.value, approval=appr, note=note)
    session.commit()
    return appr


def valid_approval_for_current_version(session: Session, pkg: VideoPackage) -> ApprovalRequest:
    """The single check every publishing path must pass."""
    ver = pkg.current_version
    appr = session.scalar(select(ApprovalRequest).where(
        ApprovalRequest.package_id == pkg.id, ApprovalRequest.status == ApprovalStatus.approved,
    ).order_by(ApprovalRequest.id.desc()))
    if ver is None or appr is None:
        raise ApprovalGateError("No explicit approval exists for this package")
    if appr.version_id != ver.id or appr.content_hash != ver.content_hash or compute_content_hash(ver) != appr.content_hash:
        raise ApprovalGateError("Approval does not match the current version", code="stale_version")
    return appr
