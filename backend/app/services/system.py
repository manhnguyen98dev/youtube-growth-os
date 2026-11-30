from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.errors import SystemPaused
from app.models import AppSetting, Job, JobStatus

GLOBAL_PAUSE_KEY = "global_emergency_pause"


def is_paused(session: Session) -> bool:
    row = session.get(AppSetting, GLOBAL_PAUSE_KEY)
    return bool(row and row.value)


def set_paused(session: Session, paused: bool) -> None:
    row = session.get(AppSetting, GLOBAL_PAUSE_KEY)
    if row is None:
        session.add(AppSetting(key=GLOBAL_PAUSE_KEY, value=paused))
    else:
        row.value = paused
    session.commit()


def ensure_not_paused(session: Session) -> None:
    if is_paused(session):
        raise SystemPaused("Global emergency pause is on. Resume in Automation Center to continue.")


def recover_after_restart(session: Session) -> int:
    """Jobs left 'running' by a crash/restart become 'interrupted' (never silently re-run).
    Approval state is untouched: a restart can never approve or publish anything."""
    res = session.execute(
        update(Job).where(Job.status == JobStatus.running)
        .values(status=JobStatus.interrupted, finished_at=datetime.now(UTC),
                last_error="Interrupted by application restart")
    )
    session.commit()
    return res.rowcount or 0


def list_jobs(session: Session, workspace_id: int | None, limit: int, offset: int) -> list[Job]:
    q = select(Job).order_by(Job.id.desc()).limit(limit).offset(offset)
    if workspace_id is not None:
        q = q.where(Job.workspace_id == workspace_id)
    return list(session.scalars(q))
