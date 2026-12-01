from __future__ import annotations

from collections import Counter
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api import schemas as sc
from app.api.deps import current_actor, get_session, get_youtube_gateway, require_local_token
from app.config import get_settings
from app.errors import AppError, Conflict, NotFound
from app.integrations import google_oauth
from app.integrations.youtube import MOCK_ACCOUNTS, YouTubeGateway
from app.models import (
    ApprovalEvent,
    AuthorizationStatus,
    ChannelAuthorization,
    YouTubeAccount,
    ApprovalRequest,
    ApprovalStatus,
    PackageState,
    PublishingJob,
    VideoPackage,
    Workspace,
    WorkspaceSetting,
)
from app.services import channels, packages, publisher, scheduler, secrets, system
from app.services.scope import active_authorization, get_scoped, get_workspace

DB = Annotated[Session, Depends(get_session)]
GW = Annotated[YouTubeGateway, Depends(get_youtube_gateway)]
Actor = Annotated[str, Depends(current_actor)]
write = [Depends(require_local_token)]

router = APIRouter(prefix="/api")


def _ws_out(db: Session, ws: Workspace) -> sc.WorkspaceOut:
    out = sc.WorkspaceOut.model_validate(ws)
    auth = active_authorization(db, ws.id)
    out.authorization = sc.ChannelAuthOut.model_validate(auth) if auth else None
    return out


# ------------------------------------------------------------------ workspaces
@router.get("/workspaces", response_model=list[sc.WorkspaceOut])
def list_workspaces(db: DB, limit: int = Query(100, le=500), offset: int = 0):
    rows = db.scalars(select(Workspace).order_by(Workspace.priority, Workspace.id).limit(limit).offset(offset))
    return [_ws_out(db, w) for w in rows]


@router.post("/workspaces", response_model=sc.WorkspaceOut, status_code=201, dependencies=write)
def create_workspace(body: sc.WorkspaceCreate, db: DB):
    if db.scalar(select(Workspace).where(Workspace.slug == body.slug)):
        raise Conflict(f"Slug {body.slug!r} already exists", code="duplicate_slug")
    ws = Workspace(**body.model_dump())
    db.add(ws)
    db.commit()
    scheduler.sync_jobs(db)
    return _ws_out(db, ws)


@router.get("/workspaces/{workspace_id}", response_model=sc.WorkspaceOut)
def get_ws(workspace_id: int, db: DB):
    return _ws_out(db, get_workspace(db, workspace_id))


@router.patch("/workspaces/{workspace_id}", response_model=sc.WorkspaceOut, dependencies=write)
def patch_ws(workspace_id: int, body: sc.WorkspacePatch, db: DB):
    ws = get_workspace(db, workspace_id)
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(ws, k, v)
    db.commit()
    scheduler.sync_jobs(db)
    return _ws_out(db, ws)


@router.get("/workspaces/{workspace_id}/settings")
def get_ws_settings(workspace_id: int, db: DB) -> dict:
    get_workspace(db, workspace_id)
    return {s.key: s.value for s in db.scalars(select(WorkspaceSetting).where(WorkspaceSetting.workspace_id == workspace_id))}


@router.put("/workspaces/{workspace_id}/settings", dependencies=write)
def put_ws_settings(workspace_id: int, body: dict, db: DB) -> dict:
    get_workspace(db, workspace_id)
    for key, value in body.items():
        if any(s in key.lower() for s in ("token", "secret", "password", "api_key")):
            raise Conflict("Secrets must not be stored in workspace settings", code="secret_in_settings")
        row = db.scalar(select(WorkspaceSetting).where(WorkspaceSetting.workspace_id == workspace_id, WorkspaceSetting.key == key))
        if row:
            row.value = value
        else:
            db.add(WorkspaceSetting(workspace_id=workspace_id, key=key, value=value))
    db.commit()
    scheduler.sync_jobs(db)
    return get_ws_settings(workspace_id, db)


# ------------------------------------------------------------------ YouTube connection
@router.get("/integrations/youtube/accounts")
def youtube_accounts(db: DB, gw: GW) -> list[dict]:
    """Accounts the user has authorized. In mock mode these are fixtures, clearly labelled."""
    if not gw.is_mock:
        out = []
        for acct in db.scalars(select(YouTubeAccount).where(YouTubeAccount.provider == "google").order_by(YouTubeAccount.id)):
            if not secrets.get_token(f"google:{acct.google_subject}"):
                continue
            item = {"subject": acct.google_subject, "label": acct.display_label, "is_mock": False, "channels": [], "error": None}
            try:
                info = gw.get_account(acct.google_subject)
                item["channels"] = [{"channel_id": c.channel_id, "title": c.title} for c in info.channels]
            except AppError as e:
                item["error"] = e.message
            publisher._ledger(db, gw, None)
            out.append(item)
        db.commit()
        return out
    return [{"subject": a.subject, "label": a.label, "is_mock": True,
             "channels": [{"channel_id": c.channel_id, "title": c.title} for c in a.channels]}
            for a in MOCK_ACCOUNTS.values()]


@router.get("/integrations/youtube/oauth/status")
def oauth_status(gw: GW) -> dict:
    return {"mode": "mock" if gw.is_mock else "google", "client_configured": google_oauth.configured()}


@router.post("/integrations/youtube/oauth/device", dependencies=write)
def oauth_device_start() -> dict:
    return google_oauth.start_device_flow().public()


@router.get("/integrations/youtube/oauth/device/{flow_id}")
def oauth_device_poll(flow_id: str, db: DB) -> dict:
    f = google_oauth.poll(flow_id)
    if f.status == "connected" and not f.extra.get("saved"):
        acct = db.scalar(select(YouTubeAccount).where(YouTubeAccount.provider == "google",
                                                      YouTubeAccount.google_subject == f.subject))
        label = f.email or "Tài khoản Google"
        if acct is None:
            db.add(YouTubeAccount(provider="google", google_subject=f.subject, display_label=label, is_mock=False,
                                  token_ref=f"os-credential-store:{secrets.SERVICE}/token:google:{f.subject}"))
        else:
            acct.display_label = label
        db.commit()
        f.extra["saved"] = True
    return f.public()


@router.delete("/integrations/youtube/accounts/{subject}", status_code=204, dependencies=write)
def forget_account(subject: str, db: DB) -> None:
    acct = db.scalar(select(YouTubeAccount).where(YouTubeAccount.provider == "google", YouTubeAccount.google_subject == subject))
    if acct is None:
        raise NotFound("Không có tài khoản này")
    used = db.scalar(select(ChannelAuthorization).where(ChannelAuthorization.youtube_account_id == acct.id,
                                                        ChannelAuthorization.status == AuthorizationStatus.active))
    if used is not None:
        raise Conflict("Tài khoản đang gắn với một kênh. Ngắt kết nối kênh trước.", code="account_in_use")
    google_oauth.forget(subject)


@router.post("/workspaces/{workspace_id}/connect-youtube", response_model=sc.ChannelAuthOut, dependencies=write)
def connect_youtube(workspace_id: int, body: sc.ConnectYouTubeIn, db: DB, gw: GW):
    return channels.connect_channel(db, gw, workspace_id=workspace_id, account_subject=body.account_subject,
                                    channel_id=body.channel_id)


@router.delete("/workspaces/{workspace_id}/connect-youtube", status_code=204, dependencies=write)
def disconnect_youtube(workspace_id: int, db: DB):
    channels.disconnect_channel(db, workspace_id=workspace_id)


# ------------------------------------------------------------------ packages
@router.get("/workspaces/{workspace_id}/packages", response_model=list[sc.PackageOut])
def list_packages(workspace_id: int, db: DB, state: PackageState | None = None,
                  limit: int = Query(100, le=500), offset: int = 0):
    get_workspace(db, workspace_id)
    q = select(VideoPackage).where(VideoPackage.workspace_id == workspace_id)
    if state:
        q = q.where(VideoPackage.state == state)
    return list(db.scalars(q.order_by(VideoPackage.updated_at.desc()).limit(limit).offset(offset)))


@router.post("/workspaces/{workspace_id}/packages", response_model=sc.PackageOut, status_code=201, dependencies=write)
def create_pkg(workspace_id: int, body: sc.PackageCreate, db: DB, actor: Actor):
    return packages.create_package(db, workspace_id=workspace_id, actor=actor, **body.model_dump())


@router.get("/workspaces/{workspace_id}/packages/{package_id}", response_model=sc.PackageOut)
def get_pkg(workspace_id: int, package_id: int, db: DB):
    return get_scoped(db, VideoPackage, package_id, workspace_id)


@router.get("/workspaces/{workspace_id}/packages/{package_id}/versions", response_model=list[sc.VersionOut])
def list_versions(workspace_id: int, package_id: int, db: DB):
    return get_scoped(db, VideoPackage, package_id, workspace_id).versions


@router.post("/workspaces/{workspace_id}/packages/{package_id}/versions", response_model=sc.VersionOut,
             status_code=201, dependencies=write)
def add_version(workspace_id: int, package_id: int, body: sc.VersionIn, db: DB, actor: Actor):
    return packages.add_version(db, workspace_id=workspace_id, package_id=package_id,
                                data=packages.VersionInput(**body.model_dump()), actor=actor)


@router.post("/workspaces/{workspace_id}/packages/{package_id}/transition", response_model=sc.PackageOut, dependencies=write)
def transition(workspace_id: int, package_id: int, body: sc.TransitionIn, db: DB, actor: Actor):
    return packages.transition(db, workspace_id=workspace_id, package_id=package_id, to=body.to_state, actor=actor)


@router.post("/workspaces/{workspace_id}/packages/{package_id}/qa", response_model=sc.PackageOut, dependencies=write)
def qa(workspace_id: int, package_id: int, body: sc.QAIn, db: DB, actor: Actor):
    return packages.record_qa(db, workspace_id=workspace_id, package_id=package_id, passed=body.passed,
                              warnings=body.warnings, actor=actor)


@router.post("/workspaces/{workspace_id}/packages/{package_id}/submit", response_model=sc.ApprovalOut, dependencies=write)
def submit(workspace_id: int, package_id: int, db: DB, actor: Actor):
    return packages.submit_for_approval(db, workspace_id=workspace_id, package_id=package_id, actor=actor)


@router.get("/workspaces/{workspace_id}/events", response_model=list[sc.EventOut])
def events(workspace_id: int, db: DB, package_id: int | None = None, limit: int = Query(200, le=1000), offset: int = 0):
    get_workspace(db, workspace_id)
    q = select(ApprovalEvent).where(ApprovalEvent.workspace_id == workspace_id)
    if package_id is not None:
        q = q.where(ApprovalEvent.package_id == package_id)
    return list(db.scalars(q.order_by(ApprovalEvent.id.desc()).limit(limit).offset(offset)))


@router.get("/workspaces/{workspace_id}/publishing", response_model=list[sc.PublishingJobOut])
def publishing_jobs(workspace_id: int, db: DB, limit: int = Query(100, le=500), offset: int = 0):
    get_workspace(db, workspace_id)
    return list(db.scalars(select(PublishingJob).where(PublishingJob.workspace_id == workspace_id)
                           .order_by(PublishingJob.id.desc()).limit(limit).offset(offset)))


# ------------------------------------------------------------------ approval queue
def _approval_detail(db: Session, a: ApprovalRequest) -> sc.ApprovalDetailOut:
    ws = db.get(Workspace, a.workspace_id)
    auth = active_authorization(db, a.workspace_id)
    base = sc.ApprovalOut.model_validate(a).model_dump()
    return sc.ApprovalDetailOut(
        **base, workspace_name=ws.name,
        channel_title=auth.channel_title if auth and auth.youtube_channel_id == a.target_channel_id else None,
        channel_is_mock=bool(auth and auth.is_mock), package_state=a.package.state,
        working_title=a.package.working_title, version=sc.VersionOut.model_validate(a.version),
        is_current_version=a.package.current_version_id == a.version_id,
    )


@router.get("/approvals", response_model=list[sc.ApprovalDetailOut])
def list_approvals(db: DB, workspace_id: int | None = None, status: ApprovalStatus | None = ApprovalStatus.pending,
                   limit: int = Query(100, le=500), offset: int = 0):
    """Portfolio-wide queue (read-only). Decisions are always workspace-scoped."""
    q = select(ApprovalRequest)
    if workspace_id is not None:
        q = q.where(ApprovalRequest.workspace_id == workspace_id)
    if status is not None:
        q = q.where(ApprovalRequest.status == status)
    return [_approval_detail(db, a) for a in db.scalars(q.order_by(ApprovalRequest.requested_at).limit(limit).offset(offset))]


@router.get("/approvals/{approval_id}", response_model=sc.ApprovalDetailOut)
def get_approval(approval_id: int, workspace_id: int, db: DB):
    return _approval_detail(db, get_scoped(db, ApprovalRequest, approval_id, workspace_id))


@router.post("/approvals/{approval_id}/approve", response_model=sc.ApprovalOut, dependencies=write)
def approve(approval_id: int, body: sc.ApproveIn, db: DB, actor: Actor):
    return packages.approve(db, workspace_id=body.workspace_id, approval_id=approval_id, version_id=body.version_id,
                            content_hash=body.content_hash, target_channel_id=body.target_channel_id,
                            actor=actor, note=body.note)


@router.post("/approvals/{approval_id}/reject", response_model=sc.ApprovalOut, dependencies=write)
def reject(approval_id: int, body: sc.DecisionIn, db: DB, actor: Actor):
    return packages.decide_negative(db, workspace_id=body.workspace_id, approval_id=approval_id,
                                    decision=ApprovalStatus.rejected, actor=actor, note=body.note)


@router.post("/approvals/{approval_id}/request-changes", response_model=sc.ApprovalOut, dependencies=write)
def request_changes(approval_id: int, body: sc.DecisionIn, db: DB, actor: Actor):
    return packages.decide_negative(db, workspace_id=body.workspace_id, approval_id=approval_id,
                                    decision=ApprovalStatus.changes_requested, actor=actor, note=body.note)


@router.post("/approvals/{approval_id}/upload-private", response_model=sc.PublishingJobOut, dependencies=write)
def upload_private(approval_id: int, body: sc.ScopedIn, db: DB, gw: GW, actor: Actor):
    appr = get_scoped(db, ApprovalRequest, approval_id, body.workspace_id)
    return publisher.upload_private(db, gw, workspace_id=body.workspace_id, package_id=appr.package_id, actor=actor)


@router.post("/workspaces/{workspace_id}/packages/{package_id}/upload-private", response_model=sc.PublishingJobOut,
             dependencies=write)
def upload_private_by_package(workspace_id: int, package_id: int, db: DB, gw: GW, actor: Actor):
    return publisher.upload_private(db, gw, workspace_id=workspace_id, package_id=package_id, actor=actor)


@router.get("/workspaces/{workspace_id}/publishing-jobs", response_model=list[sc.PublishingJobOut])
def publishing_jobs(workspace_id: int, db: DB, limit: int = Query(100, le=500)):
    get_workspace(db, workspace_id)
    return db.scalars(select(PublishingJob).where(PublishingJob.workspace_id == workspace_id)
                      .order_by(PublishingJob.id.desc()).limit(limit)).all()


@router.get("/workspaces/{workspace_id}/packages/{package_id}/upload-progress")
def upload_progress(workspace_id: int, package_id: int, db: DB) -> dict:
    get_scoped(db, VideoPackage, package_id, workspace_id)
    return publisher.PROGRESS.get(package_id) or {"phase": "idle"}


@router.post("/publishing/{package_id}/schedule", response_model=sc.PublishingJobOut, dependencies=write)
def schedule(package_id: int, body: sc.ScopedIn, db: DB, gw: GW, actor: Actor):
    return publisher.schedule_or_publish(db, gw, workspace_id=body.workspace_id, package_id=package_id, actor=actor)


# ------------------------------------------------------------------ portfolio / system
@router.get("/portfolio/summary")
def portfolio_summary(db: DB) -> dict:
    items = []
    for ws in db.scalars(select(Workspace).order_by(Workspace.priority, Workspace.id)):
        states = Counter(dict(db.execute(select(VideoPackage.state, func.count()).where(
            VideoPackage.workspace_id == ws.id).group_by(VideoPackage.state)).all()))
        auth = active_authorization(db, ws.id)
        items.append({
            "workspace": sc.WorkspaceOut.model_validate(ws).model_dump(mode="json", exclude={"authorization"}),
            "channel": {"id": auth.youtube_channel_id, "title": auth.channel_title, "is_mock": auth.is_mock} if auth else None,
            "packages_by_state": {k.value: v for k, v in states.items()},
            "awaiting_approval": states.get(PackageState.awaiting_approval, 0),
            "in_production": sum(states.get(s, 0) for s in (PackageState.draft, PackageState.research_ready,
                                  PackageState.production_in_progress, PackageState.qa_failed, PackageState.qa_passed,
                                  PackageState.changes_requested, PackageState.approval_expired)),
            "scheduled": states.get(PackageState.scheduled, 0),
            "published": states.get(PackageState.published, 0) + states.get(PackageState.verified, 0),
        })
    return {
        "workspaces": items,
        "totals": {
            "workspaces": len(items),
            "connected_channels": sum(1 for i in items if i["channel"]),
            "awaiting_approval": sum(i["awaiting_approval"] for i in items),
            "in_production": sum(i["in_production"] for i in items),
        },
        "global_pause": system.is_paused(db),
    }


@router.get("/system/status")
def system_status(db: DB, gw: GW) -> dict:
    s = get_settings()
    def cfg(v) -> str:
        return "configured" if v else "missing"
    return {
        "global_pause": system.is_paused(db),
        "database": "postgresql" if s.database_url.startswith("postgresql") else "sqlite",
        "providers": {
            "youtube": {"mode": "mock" if gw.is_mock else "google",
                        "oauth_client": cfg(google_oauth.configured()), "verified_real": False},
            "claude": cfg(s.anthropic_api_key), "gemini": cfg(s.gemini_api_key),
            "telegram": cfg(s.telegram_bot_token and s.telegram_chat_id),
            "vidiq": cfg(s.vidiq_api_key), "elevenlabs": cfg(s.elevenlabs_api_key),
            "google_flow": "manual_handoff_only",
        },
    }


@router.post("/system/pause", dependencies=write)
def pause(db: DB) -> dict:
    system.set_paused(db, True)
    return {"global_pause": True}


@router.post("/system/resume", dependencies=write)
def resume(db: DB) -> dict:
    system.set_paused(db, False)
    return {"global_pause": False}


@router.get("/jobs", response_model=list[sc.JobOut])
def jobs(db: DB, workspace_id: int | None = None, limit: int = Query(100, le=500), offset: int = 0):
    return system.list_jobs(db, workspace_id, limit, offset)
