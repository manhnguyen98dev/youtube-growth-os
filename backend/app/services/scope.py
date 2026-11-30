"""Row-level workspace isolation. Every channel-scoped read/write goes through here.

A record that exists but belongs to another workspace is reported as NOT FOUND, so
one workspace cannot even learn whether another workspace's id exists.
"""
from __future__ import annotations

from typing import TypeVar

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import NotFound
from app.models import AuthorizationStatus, ChannelAuthorization, Workspace

T = TypeVar("T")


def get_workspace(session: Session, workspace_id: int) -> Workspace:
    ws = session.get(Workspace, workspace_id)
    if ws is None:
        raise NotFound(f"Workspace {workspace_id} not found")
    return ws


def get_scoped(session: Session, model: type[T], record_id: int, workspace_id: int) -> T:
    obj = session.get(model, record_id)
    if obj is None or getattr(obj, "workspace_id") != workspace_id:
        raise NotFound(f"{model.__name__} {record_id} not found in workspace {workspace_id}")
    return obj


def active_authorization(session: Session, workspace_id: int) -> ChannelAuthorization | None:
    return session.scalar(
        select(ChannelAuthorization).where(
            ChannelAuthorization.workspace_id == workspace_id,
            ChannelAuthorization.status == AuthorizationStatus.active,
        )
    )
