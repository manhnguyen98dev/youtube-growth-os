"""Publishing — every path re-checks the approval gate and destination channel."""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import ApprovalGateError, Conflict, DestinationMismatch
from app.integrations.youtube import YouTubeGateway
from app.models import PackageState as S, PublishingJob, VideoPackage, Visibility, YouTubeAccount
from app.services.packages import _check_destination, _move, valid_approval_for_current_version
from app.services.scope import active_authorization, get_scoped
from app.services.system import ensure_not_paused

# package_id -> {"sent": bytes, "total": bytes, "phase": str}; read by the UI while an upload runs
PROGRESS: dict[int, dict] = {}


def _account(session: Session, gw: YouTubeGateway, workspace_id: int) -> str | None:
    """The Google account that owns the workspace's channel. A mock mapping can never be used with the real
    gateway (and vice versa): the user must reconnect the channel with a real account."""
    auth = active_authorization(session, workspace_id)
    if auth is None:
        raise DestinationMismatch("Kênh của workspace chưa được kết nối")
    if auth.is_mock != gw.is_mock:
        raise Conflict("Kênh này đang gắn với tài khoản mô phỏng (mock). Hãy ngắt kết nối rồi kết nối lại bằng "
                       "tài khoản Google thật." if not gw.is_mock else
                       "Kênh này gắn tài khoản Google thật nhưng app đang ở chế độ mô phỏng.", code="channel_mode_mismatch")
    acct = session.get(YouTubeAccount, auth.youtube_account_id)
    return acct.google_subject if acct else None


def _ledger(session: Session, gw: YouTubeGateway, workspace_id: int | None) -> None:
    from app.services.quota import quota_day
    from app.models_research import QuotaLedger
    for endpoint, units, outcome in getattr(gw, "ledger", [])[:]:
        session.add(QuotaLedger(workspace_id=workspace_id, quota_day=quota_day(), endpoint=endpoint[:40], units=units,
                                outcome=outcome, is_mock=gw.is_mock))
    if hasattr(gw, "ledger"):
        gw.ledger.clear()


def _media(ref: str | None):
    return get_settings().media_root / ref if ref else None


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
    account = _account(session, gw, workspace_id)
    if PROGRESS.get(pkg.id, {}).get("phase") in ("uploading", "verifying"):
        raise Conflict("Gói này đang được tải lên", code="upload_in_progress")

    job = PublishingJob(workspace_id=workspace_id, package_id=pkg.id, version_id=ver.id,
                        approval_request_id=appr.id, action="upload_private", target_channel_id=channel,
                        is_mock=gw.is_mock, status="running")
    session.add(job)
    _move(session, pkg, S.uploading_private, actor, "upload_started", approval=appr)
    session.commit()

    PROGRESS[pkg.id] = {"sent": 0, "total": 0, "phase": "uploading"}

    def progress(sent: int, total: int) -> None:
        PROGRESS[pkg.id] = {"sent": sent, "total": total, "phase": "uploading"}

    notes: list[str] = []
    try:
        vid = gw.upload_private(channel_id=channel, title=ver.title, description=ver.description,
                                tags=ver.tags, video_asset_ref=ver.video_asset_ref, account=account,
                                video_path=_media(ver.video_asset_ref), category_id=ver.category_id,
                                language=ver.language, synthetic=ver.synthetic_media_disclosure, progress=progress)
        job.youtube_video_id = vid
        PROGRESS[pkg.id] = {**PROGRESS[pkg.id], "phase": "verifying"}
        thumb = _media(ver.thumbnail_asset_ref)
        if thumb is not None and hasattr(gw, "set_thumbnail"):
            try:
                gw.set_thumbnail(vid, thumb, account=account)
            except Exception as exc:  # noqa: BLE001 — custom thumbnails need a phone-verified channel
                notes.append(f"Chưa đặt được thumbnail: {str(getattr(exc, 'message', exc)).rstrip('.')}. Kênh cần xác minh số điện thoại "
                             "để dùng thumbnail tuỳ chỉnh; bạn có thể tải thumbnail lên trong YouTube Studio.")
        remote = gw.get_video(vid, account=account)
        job.readback_channel_id = remote.channel_id
        job.readback_privacy_status = remote.privacy_status
        if remote.channel_id != channel:
            raise DestinationMismatch(f"Read-back channel {remote.channel_id} != workspace channel {channel}")
        if remote.privacy_status != "private":
            raise ApprovalGateError(f"Read-back privacy is {remote.privacy_status}, expected private")
        if remote.title != ver.title:
            notes.append(f"Tiêu đề YouTube trả về khác bản đã duyệt: “{remote.title}”")
        if remote.upload_status in ("failed", "rejected"):
            raise ApprovalGateError(f"YouTube báo video {remote.upload_status}: "
                                    f"{remote.failure_reason or remote.rejection_reason}")
    except Exception as exc:  # noqa: BLE001 — record any failure, then re-raise
        job.status = "failed"
        job.error = str(getattr(exc, "message", exc))
        job.completed_at = datetime.now(UTC)
        _ledger(session, gw, workspace_id)
        _move(session, pkg, S.upload_failed, actor, "upload_failed", approval=appr, note=job.error)
        session.commit()
        PROGRESS.pop(pkg.id, None)
        raise
    finally:
        if PROGRESS.get(pkg.id, {}).get("phase") != "uploading":
            PROGRESS.pop(pkg.id, None)
    job.status = "succeeded"
    job.error = " ".join(notes) or None
    job.completed_at = datetime.now(UTC)
    _ledger(session, gw, workspace_id)
    _move(session, pkg, S.uploaded_private, actor, "uploaded_private", approval=appr,
          payload={"youtube_video_id": vid, "mock": gw.is_mock, "notes": notes})
    session.commit()
    PROGRESS.pop(pkg.id, None)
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
    account = _account(session, gw, workspace_id)
    remote = gw.get_video(upload.youtube_video_id, account=account)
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
                          publish_at=ver.scheduled_publish_at, account=account)
        _move(session, pkg, S.scheduled, actor, "scheduled", approval=appr,
              payload={"publish_at": ver.scheduled_publish_at.isoformat(), "target_visibility": ver.visibility.value})
    else:
        gw.set_visibility(upload.youtube_video_id, privacy_status=ver.visibility.value, publish_at=None, account=account)
        _move(session, pkg, S.published, actor, "published", approval=appr, payload={"visibility": ver.visibility.value})

    remote = gw.get_video(upload.youtube_video_id, account=account)
    job.readback_channel_id = remote.channel_id
    job.readback_privacy_status = remote.privacy_status
    ok = remote.channel_id == channel and (
        (ver.scheduled_publish_at is not None and remote.publish_at == ver.scheduled_publish_at)
        or (ver.scheduled_publish_at is None and remote.privacy_status == ver.visibility.value))
    job.status = "succeeded" if ok else "verify_failed"
    if not ok and not gw.is_mock and remote.privacy_status == "private" and ver.visibility != Visibility.private:
        job.error = ("YouTube vẫn giữ video ở chế độ riêng tư. Project Google Cloud chưa qua kiểm duyệt YouTube API "
                     "(audit) thì mọi video tải lên bằng API bị khoá riêng tư. Hãy gửi form audit, hoặc tự đổi "
                     "chế độ hiển thị trong YouTube Studio.")
    elif not ok:
        job.error = f"Đọc lại không khớp: kênh {remote.channel_id}, chế độ {remote.privacy_status}, hẹn giờ {remote.publish_at}"
    job.completed_at = datetime.now(UTC)
    _ledger(session, gw, workspace_id)
    if ok:
        _move(session, pkg, S.verified, actor, "verified", approval=appr, payload={"youtube_video_id": remote.video_id})
    session.commit()
    return job
