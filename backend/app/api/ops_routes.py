"""Milestone 8 — notifications (Telegram), daily report preview, backups, background job overview."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_session, require_local_token
from app.services import maintenance, notify, scheduler

DB = Annotated[Session, Depends(get_session)]
write = [Depends(require_local_token)]
router = APIRouter(prefix="/api")


class PrefsIn(BaseModel):
    daily_report: bool | None = None
    events: bool | None = None
    report_time: str | None = None


@router.get("/notifications/telegram")
def telegram_status(db: DB) -> dict:
    return notify.status(db)


@router.post("/notifications/telegram/detect-chat", dependencies=write)
def telegram_detect(db: DB) -> dict:
    return {**notify.detect_chat(db), **notify.status(db)}


@router.post("/notifications/telegram/test", dependencies=write)
def telegram_test(db: DB) -> dict:
    sent = notify.send(db, "✅ YouTube Growth OS đã kết nối Telegram. Bạn sẽ nhận báo cáo hằng ngày và tin khi có video cần duyệt.")
    return {"sent": sent, "message": "Đã gửi tin thử" if sent else "Chưa đủ cấu hình (cần bot token và chat)"}


@router.put("/notifications/prefs", dependencies=write)
def put_prefs(body: PrefsIn, db: DB) -> dict:
    return notify.set_prefs(db, body.model_dump(exclude_unset=True))


@router.get("/reports/daily/preview")
def report_preview(db: DB) -> dict:
    return {"text": notify.build_report(db)}


@router.post("/reports/daily/send", dependencies=write)
def report_send(db: DB) -> dict:
    sent = notify.send(db, notify.build_report(db))
    return {"sent": sent}


@router.get("/backups")
def backups() -> dict:
    return {"items": maintenance.list_backups(), "keep": maintenance.KEEP_BACKUPS,
            "dir": str(maintenance.backup_dir())}


@router.post("/backups", dependencies=write)
def backup_now() -> dict:
    return maintenance.backup_now()


@router.get("/system/background")
def background() -> dict:
    return scheduler.status()


@router.post("/system/shutdown", dependencies=write)
def shutdown(request: Request) -> dict:
    """Graceful stop requested by the desktop shell on quit. Only the installed app (desktop sidecar) registers a
    server handle; a dev server started with plain uvicorn ignores it."""
    server = getattr(request.app.state, "server", None)
    if server is None:
        return {"stopping": False}
    server.should_exit = True
    return {"stopping": True}
