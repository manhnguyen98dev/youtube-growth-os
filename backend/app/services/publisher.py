"""Publishing — every path re-checks the approval gate and destination channel."""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import ApprovalGateError, DestinationMismatch
from app.integrations.youtube import YouTubeGateway
from app.models import PackageState as S, PublishingJob, VideoPackage, Visibility
from app.services.packages import _check_destination, _move, valid_approval_for_current_version
from app.services.scope import get_scoped
from app.services.system import ensure_not_paused


def upload_private(session: Session, gw: YouTubeGateway, *, workspace_id: int, package_id: int,
                   actor: str) -> PublishingJob:
    ensure_not_paused(session)
    pkg = get_scoped(session, VideoPackage, package_id, workspace_id)
    if pkg.state == S.uploaded_private:  # idempotent
        job = session.scalar(select(PublishingJob).where(
            PublishingJob.package_id == pkg.id, PublishingJob.version_id == pkg.current_version_id,
            PublishingJob.action == "upload_private", PublishingJob.status == "succeeded"))
        if job:
            return job
    if pkg.state not in (S.approved, S.upload_failed):
        raise ApprovalGateError(f"Upload requires an approved package (current: {pkg.state.value})")
    appr = valid_approval_for_current_version(session, pkg)
    ver = pkg.current_version
    channel = _check_destination(session, workspace_id, ver.target_channel_id)

    job = PublishingJob(workspace_id=workspace_id, package_id=pkg.id, version_id=ver.id,
                        approval_request_id=appr.id, action="upload_private", target_channel_id=channel,
                        is_mock=gw.is_mock, status="running")
    session.add(job)
    _move(session, pkg, S.uploading_private, actor, "upload_started", approval=appr)
    session.commit()

    try:
        vid = gw.upload_private(channel_id=channel, title=ver.title, description=ver.description,
                                tags=ver.tags, video_asset_ref=ver.video_asset_ref)
        job.youtube_video_id = vid
        remote = gw.get_video(vid)
        job.readback_channel_id = remote.channel_id
        job.readback_privacy_status = remote.privacy_status
        if remote.channel_id != channel:
            raise DestinationMismatch(f"Read-back channel {remote.channel_id} != workspace channel {channel}")
        if remote.privacy_status != "private":
            raise ApprovalGateError(f"Read-back privacy is {remote.privacy_status}, expected private")
    except Exception as exc:  # noqa: BLE001 — record any failure, then re-raise
        job.status = "failed"
        job.error = str(exc)
        job.completed_at = datetime.now(UTC)
        _move(session, pkg, S.upload_failed, actor, "upload_failed", approval=appr, note=str(exc))
        session.commit()
        raise
    job.status = "succeeded"
    job.completed_at = datetime.now(UTC)
    _move(session, pkg, S.uploaded_private, actor, "uploaded_private", approval=appr,
          payload={"youtube_video_id": vid, "mock": gw.is_mock})
    session.commit()
    return job


def schedule_or_publish(session: Session, gw: YouTubeGateway, *, workspace_id: int, package_id: int,
                        actor: str) -> PublishingJob:
    """Applies the *approved* visibility/schedule to the privately uploaded video, then verifies it."""
    ensure_not_paused(session)
    pkg = get_scoped(session, VideoPackage, package_id, workspace_id)
    if pkg.state != S.uploaded_private:
        raise ApprovalGateError(f"Publishing requires an approved, privately uploaded package (current: {pkg.state.value})")
    appr = valid_approval_for_current_version(session, pkg)
    ver = pkg.current_version
    channel = _check_destination(session, workspace_id, ver.target_channel_id)
    upload = session.scalar(select(PublishingJob).where(
        PublishingJob.package_id == pkg.id, PublishingJob.version_id == ver.id,
        PublishingJob.action == "upload_private", PublishingJob.status == "succeeded"))
    if upload is None or not upload.youtube_video_id:
        raise ApprovalGateError("No private upload exists for the approved version")
    remote = gw.get_video(upload.youtube_video_id)
    if remote.channel_id != channel:
        raise DestinationMismatch(f"Uploaded video belongs to {remote.channel_id}, not {channel}")

    action = "schedule" if ver.scheduled_publish_at else "publish"
    job = PublishingJob(workspace_id=workspace_id, package_id=pkg.id, version_id=ver.id, approval_request_id=appr.id,
                        action=action, target_channel_id=channel, youtube_video_id=upload.youtube_video_id,
                        is_mock=gw.is_mock, status="running")
    session.add(job)
    session.flush()
    if ver.scheduled_publish_at:
        # YouTube requires privacyStatus=private together with publishAt for scheduled release.
        gw.set_visibility(upload.youtube_video_id, privacy_status=Visibility.private.value,
                          publish_at=ver.scheduled_publish_at)
        _move(session, pkg, S.scheduled, actor, "scheduled", approval=appr,
              payload={"publish_at": ver.scheduled_publish_at.isoformat(), "target_visibility": ver.visibility.value})
    else:
        gw.set_visibility(upload.youtube_video_id, privacy_status=ver.visibility.value, publish_at=None)
        _move(session, pkg, S.published, actor, "published", approval=appr, payload={"visibility": ver.visibility.value})

    remote = gw.get_video(upload.youtube_video_id)
    job.readback_channel_id = remote.channel_id
    job.readback_privacy_status = remote.privacy_status
    ok = remote.channel_id == channel and (
        (ver.scheduled_publish_at is not None and remote.publish_at == ver.scheduled_publish_at)
        or (ver.scheduled_publish_at is None and remote.privacy_status == ver.visibility.value))
    job.status = "succeeded" if ok else "verify_failed"
    job.completed_at = datetime.now(UTC)
    if ok:
        _move(session, pkg, S.verified, actor, "verified", approval=appr, payload={"youtube_video_id": remote.video_id})
    session.commit()
    return job
