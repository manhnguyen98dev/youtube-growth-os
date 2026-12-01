"""Background competitor refresh (APScheduler) with per-workspace schedules and a global
concurrency ceiling (spec §15, §31). Jobs never overlap for one workspace (max_instances=1),
respect the global emergency pause and the persisted quota budget, and a restart simply
re-registers schedules (no catch-up storm: coalesce=True)."""
from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Workspace, WorkspaceSetting, WorkspaceStatus
from app.models_research import Competitor

log = logging.getLogger("growth_os.scheduler")
DEFAULT_REFRESH_HOURS = 24

_scheduler: BackgroundScheduler | None = None
_slots: threading.BoundedSemaphore | None = None


def refresh_hours(s: Session, ws_id: int) -> int:
    row = s.scalar(select(WorkspaceSetting).where(WorkspaceSetting.workspace_id == ws_id,
                                                  WorkspaceSetting.key == "competitor_refresh_hours"))
    try:
        return max(1, int(row.value)) if row else DEFAULT_REFRESH_HOURS
    except (TypeError, ValueError):
        return DEFAULT_REFRESH_HOURS


def run_refresh(ws_id: int) -> str:
    """Job body. Returns an outcome string (also used by tests)."""
    from app.db import get_session
    from app.integrations.youtube_data import get_youtube_data
    from app.services import research, system

    assert _slots is not None
    if not _slots.acquire(blocking=False):
        log.info("Skip refresh ws=%s: global concurrency ceiling reached", ws_id)
        return "skipped_concurrency"
    s = next(get_session())
    try:
        ws = s.get(Workspace, ws_id)
        if ws is None or ws.status != WorkspaceStatus.active:
            return "skipped_inactive"
        if system.is_paused(s):
            return "skipped_paused"
        if not s.scalar(select(Competitor.id).where(Competitor.workspace_id == ws_id, Competitor.status != "dismissed").limit(1)):
            return "skipped_no_competitors"
        run = research.refresh_competitors(s, get_youtube_data(), ws_id, trigger="scheduler")
        return run.status
    except Exception as e:  # noqa: BLE001 — logged; the run row already records the failure
        log.warning("Scheduled refresh failed ws=%s: %s", ws_id, type(e).__name__)
        return "failed"
    finally:
        s.close()
        _slots.release()


def run_inbox_scan() -> int:
    """Drop-folder import for every active production project (M5)."""
    from app.db import get_session
    from app.services import production, system

    s = next(get_session())
    try:
        if system.is_paused(s):
            return 0
        return production.scan_all_inboxes(s)
    except Exception as e:  # noqa: BLE001
        log.warning("Inbox scan failed: %s", type(e).__name__)
        return 0
    finally:
        s.close()


def sync_jobs(s: Session) -> None:
    """(Re)register one refresh job per active workspace using its own interval."""
    if _scheduler is None:
        return
    wanted = {}
    for ws in s.scalars(select(Workspace).where(Workspace.status == WorkspaceStatus.active)):
        wanted[f"refresh:{ws.id}"] = (ws.id, refresh_hours(s, ws.id), ws.priority)
    for job in _scheduler.get_jobs():
        if job.id.startswith("refresh:") and job.id not in wanted:
            job.remove()
    for jid, (ws_id, hours, prio) in wanted.items():
        trig = IntervalTrigger(hours=hours, start_date=datetime.now(UTC) + timedelta(minutes=5 + prio))
        existing = _scheduler.get_job(jid)
        if existing and getattr(existing.trigger, "interval", None) == timedelta(hours=hours):
            continue
        _scheduler.add_job(run_refresh, trig, args=[ws_id], id=jid, replace_existing=True, max_instances=1,
                           coalesce=True, misfire_grace_time=3600, name=f"Competitor refresh ws={ws_id}")


def start(session: Session | None = None, *, enabled: bool | None = None) -> BackgroundScheduler | None:
    global _scheduler, _slots
    cfg = get_settings()
    if not (cfg.scheduler_enabled if enabled is None else enabled):
        return None
    _slots = threading.BoundedSemaphore(max(1, cfg.scheduler_max_concurrent_jobs))
    if _scheduler is None:
        _scheduler = BackgroundScheduler(timezone="UTC", job_defaults={"max_instances": 1, "coalesce": True})
        _scheduler.start()
    if _scheduler.get_job("inbox-scan") is None:
        _scheduler.add_job(run_inbox_scan, IntervalTrigger(seconds=max(10, cfg.inbox_scan_seconds)), id="inbox-scan",
                           replace_existing=True, max_instances=1, coalesce=True, name="Production drop-folder scan")
    if session is not None:
        sync_jobs(session)
    return _scheduler


def shutdown() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None


def status() -> dict:
    if _scheduler is None:
        return {"running": False, "jobs": []}
    return {"running": True, "max_concurrent": get_settings().scheduler_max_concurrent_jobs,
            "jobs": [{"id": j.id, "name": j.name, "next_run_at": j.next_run_time.isoformat() if j.next_run_time else None,
                      "interval_hours": getattr(j.trigger, "interval", timedelta()).total_seconds() / 3600}
                     for j in _scheduler.get_jobs()]}
