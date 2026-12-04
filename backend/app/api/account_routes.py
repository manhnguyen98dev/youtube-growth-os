"""Per-channel account profile: which Gmail owns the channel, who else manages it, how it can be recovered.

Stored per workspace (WorkspaceSetting "account_profile"); the overview lists every channel's emails in one place.
Passwords and recovery codes are never stored: the model has no field for them and rejects unknown fields.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_session, require_local_token
from app.models import Workspace, WorkspaceSetting, WorkspaceStatus

from app.services.scope import active_authorization, get_workspace

DB = Annotated[Session, Depends(get_session)]
write = [Depends(require_local_token)]
router = APIRouter(prefix="/api")
KEY = "account_profile"
EMAIL = r"^$|^[^@\s]+@[^@\s]+\.[^@\s]+$"


class Manager(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(pattern=EMAIL, max_length=200)
    role: str = Field(default="manager", pattern=r"^(owner|manager|editor|limited_editor|subtitle_editor|viewer)$")
    added_on: str | None = Field(default=None, max_length=10)
    note: str | None = Field(default=None, max_length=200)


class AccountProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    owner_email: str = Field(default="", pattern=EMAIL, max_length=200)
    brand_account: bool = True
    handle: str = Field(default="", max_length=100)
    channel_url: str = Field(default="", max_length=300)
    recovery_email: str = Field(default="", pattern=EMAIL, max_length=200)
    recovery_phone_hint: str = Field(default="", max_length=30, description="e.g. last 3-4 digits only")
    two_step: bool = False
    created_on: str = Field(default="", max_length=10)
    managers: list[Manager] = Field(default_factory=list, max_length=20)
    notes: str = Field(default="", max_length=2000)


def _get(db: Session, ws_id: int) -> AccountProfile:
    row = db.scalar(select(WorkspaceSetting).where(WorkspaceSetting.workspace_id == ws_id, WorkspaceSetting.key == KEY))
    return AccountProfile.model_validate(row.value) if row and row.value else AccountProfile()


@router.get("/workspaces/{workspace_id}/account-profile")
def get_profile(workspace_id: int, db: DB) -> dict:
    get_workspace(db, workspace_id)
    return _get(db, workspace_id).model_dump()


@router.put("/workspaces/{workspace_id}/account-profile", dependencies=write)
def put_profile(workspace_id: int, body: AccountProfile, db: DB) -> dict:
    get_workspace(db, workspace_id)
    row = db.scalar(select(WorkspaceSetting).where(WorkspaceSetting.workspace_id == workspace_id, WorkspaceSetting.key == KEY))
    data = body.model_dump()
    data["owner_email"] = data["owner_email"].strip().lower()
    for m in data["managers"]:
        m["email"] = m["email"].strip().lower()
    if row:
        row.value = data
    else:
        db.add(WorkspaceSetting(workspace_id=workspace_id, key=KEY, value=data))
    db.commit()
    return data


@router.get("/accounts/overview")
def overview(db: DB) -> dict:
    """Every channel with its emails, plus which emails are used by more than one channel."""
    rows, uses = [], {}
    for ws in db.scalars(select(Workspace).where(Workspace.status != WorkspaceStatus.archived).order_by(Workspace.priority, Workspace.id)):
        p = _get(db, ws.id)
        auth = active_authorization(db, ws.id)
        rows.append({"workspace_id": ws.id, "name": ws.name, "status": ws.status.value, "market": ws.market_country,
                     "profile": p.model_dump(),
                     "connected": {"channel_id": auth.youtube_channel_id, "title": auth.channel_title, "is_mock": auth.is_mock} if auth else None,
                     "has_backup_manager": any(m.role in ("owner", "manager") for m in p.managers),
                     "missing": [k for k, ok in (("owner_email", bool(p.owner_email)), ("backup_manager", any(m.role in ("owner", "manager") for m in p.managers)),
                                                 ("recovery", bool(p.recovery_email or p.recovery_phone_hint)), ("two_step", p.two_step),
                                                 ("connected", bool(auth))) if not ok]})
        for e in [p.owner_email] + [m.email for m in p.managers]:
            if e:
                uses.setdefault(e, set()).add(ws.id)
    return {"channels": rows, "emails": sorted(({"email": e, "workspaces": sorted(ids)} for e, ids in uses.items()), key=lambda x: (-len(x["workspaces"]), x["email"]))}
