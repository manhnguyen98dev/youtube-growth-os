"""Milestone 8 — Telegram notifications and the daily portfolio report (spec §11, §26.2).

Telegram is notification-only: no approval through Telegram (it cannot securely identify the user + exact
package version), so every message points back to the desktop app. The bot token lives in the OS credential
store (secrets), the chat id is a plain app setting. Nothing is sent unless both are configured.
"""
from __future__ import annotations

import html
import logging
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import AppError, IntegrationNotConfigured, ValidationFailed
from app.models import (AppSetting, ApprovalEvent, Job, JobStatus, PackageState, VideoPackage, Workspace,
                        WorkspaceStatus)
from app.services import secrets

log = logging.getLogger("growth_os.notify")
API = "https://api.telegram.org"
CHAT_KEY = "telegram_chat_id"
CURSOR_KEY = "telegram_last_event_id"
LAST_REPORT_KEY = "telegram_last_report_day"
PREFS_KEY = "notification_prefs"
DEFAULT_PREFS = {"daily_report": True, "report_time": None, "events": True}
EVENT_TEXT = {
    "submitted_for_approval": "🟡 Video chờ bạn duyệt",
    "approval_expired": "⚠️ Bản đã duyệt bị thay đổi, cần duyệt lại",
    "uploaded_private": "✅ Đã tải lên YouTube (riêng tư)",
    "upload_failed": "❌ Tải lên thất bại",
    "scheduled": "🗓 Đã hẹn giờ đăng",
    "published": "🚀 Đã xuất bản",
    "verified": "✔️ YouTube xác nhận đúng như đã duyệt",
}
_transport: httpx.BaseTransport | None = None      # tests inject a MockTransport


class TelegramError(AppError):
    status_code = 502
    code = "telegram_error"


def _setting(s: Session, key: str, default=None):
    row = s.get(AppSetting, key)
    return row.value if row is not None else default


def _put(s: Session, key: str, value) -> None:
    row = s.get(AppSetting, key)
    if row is None:
        s.add(AppSetting(key=key, value=value))
    else:
        row.value = value
    s.commit()


def prefs(s: Session) -> dict:
    return {**DEFAULT_PREFS, **(_setting(s, PREFS_KEY) or {})}


def set_prefs(s: Session, body: dict) -> dict:
    p = prefs(s)
    if "daily_report" in body:
        p["daily_report"] = bool(body["daily_report"])
    if "events" in body:
        p["events"] = bool(body["events"])
    if "report_time" in body:
        t = body["report_time"]
        if t is not None:
            try:
                hh, mm = (int(x) for x in str(t).split(":"))
                assert 0 <= hh < 24 and 0 <= mm < 60
            except Exception:  # noqa: BLE001
                raise ValidationFailed("Giờ báo cáo dạng HH:MM", code="invalid_time") from None
            t = f"{hh:02d}:{mm:02d}"
        p["report_time"] = t
    _put(s, PREFS_KEY, p)
    return p


def chat_id(s: Session) -> str | None:
    return get_settings().telegram_chat_id or _setting(s, CHAT_KEY)


def configured(s: Session) -> bool:
    return bool(secrets.get("telegram_bot_token") and chat_id(s))


def _call(method: str, **payload) -> dict:
    token = secrets.get("telegram_bot_token")
    if not token:
        raise IntegrationNotConfigured("Chưa có Telegram bot token. Thêm trong Cài đặt.", code="telegram_not_configured")
    try:
        with httpx.Client(timeout=20, transport=_transport) as h:
            r = h.post(f"{API}/bot{token}/{method}", json=payload)
    except httpx.HTTPError as e:
        raise TelegramError(f"Không kết nối được Telegram: {type(e).__name__}") from None
    d = r.json() if r.content else {}
    if not d.get("ok"):
        raise TelegramError(f"Telegram lỗi {r.status_code}: {d.get('description') or 'unknown'}")
    return d


def status(s: Session) -> dict:
    return {"token_configured": bool(secrets.get("telegram_bot_token")), "chat_id_configured": bool(chat_id(s)),
            "chat_id_hint": (lambda c: f"…{str(c)[-4:]}" if c else None)(chat_id(s)), "prefs": prefs(s),
            "approval_via_telegram": False,
            "note": "Telegram chỉ dùng để báo tin. Duyệt video luôn làm trong app."}


def detect_chat(s: Session) -> dict:
    """The user sends any message (e.g. /start) to their bot; we read the latest private chat from getUpdates."""
    d = _call("getUpdates", limit=20, timeout=0)
    chats = [u.get("message", {}).get("chat") for u in d.get("result", []) if u.get("message")]
    private = [c for c in chats if c and c.get("type") == "private"]
    if not private:
        raise ValidationFailed("Chưa thấy tin nhắn nào. Mở bot của bạn trong Telegram, bấm Start (hoặc gửi một tin bất kỳ), rồi thử lại.",
                               code="telegram_no_chat")
    c = private[-1]
    _put(s, CHAT_KEY, str(c["id"]))
    return {"chat_id_hint": f"…{str(c['id'])[-4:]}", "name": c.get("first_name") or c.get("username")}


def send(s: Session, text: str) -> bool:
    if not configured(s):
        return False
    _call("sendMessage", chat_id=chat_id(s), text=text[:4000], parse_mode="HTML", disable_web_page_preview=True)
    return True


# ------------------------------------------------------------------------------------- events
def flush_events(s: Session) -> int:
    """Sends one message per important package event since the last cursor. Crash-safe: the cursor only moves
    after a successful send, and on first run it starts at the latest event (no backlog flood)."""
    if not configured(s) or not prefs(s)["events"]:
        return 0
    last = _setting(s, CURSOR_KEY)
    newest = s.scalar(select(func.max(ApprovalEvent.id))) or 0
    if last is None:
        _put(s, CURSOR_KEY, newest)
        return 0
    rows = list(s.scalars(select(ApprovalEvent).where(ApprovalEvent.id > int(last),
                                                      ApprovalEvent.event_type.in_(tuple(EVENT_TEXT)))
                          .order_by(ApprovalEvent.id).limit(30)))
    sent = 0
    for e in rows:
        ws = s.get(Workspace, e.workspace_id)
        pkg = s.get(VideoPackage, e.package_id)
        title = (pkg.current_version.title if pkg and pkg.current_version else (pkg.working_title if pkg else "")) or ""
        lines = [f"<b>{EVENT_TEXT[e.event_type]}</b>", f"Kênh: {html.escape(ws.name if ws else '?')}",
                 f"Video: {html.escape(title)}"]
        vid = (e.payload or {}).get("youtube_video_id")
        if vid and not (e.payload or {}).get("mock"):
            lines.append(f"https://studio.youtube.com/video/{vid}/edit")
        if e.note and e.event_type == "upload_failed":
            lines.append(html.escape(e.note[:300]))
        if e.event_type == "submitted_for_approval":
            lines.append("Mở app → Hàng chờ duyệt để xem và duyệt đúng phiên bản này.")
        send(s, "\n".join(lines))
        _put(s, CURSOR_KEY, e.id)
        sent += 1
    if not rows and newest > int(last):
        _put(s, CURSOR_KEY, newest)
    return sent


# ------------------------------------------------------------------------------------- daily report
def _reset_local(now: datetime, tz: ZoneInfo) -> str:
    """YouTube quota resets at midnight Pacific; shown in the user's time zone (15:00 or 16:00 in Vietnam)."""
    pac = now.astimezone(ZoneInfo("America/Los_Angeles"))
    nxt = (pac + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return nxt.astimezone(tz).strftime("%H:%M")


def build_report(s: Session, now: datetime | None = None) -> str:
    from app.models_audience import CommentCluster, LearningInsight
    from app.models_production import ProductionProject, ProductionTask
    from app.services.quota import usage
    now = now or datetime.now(UTC)
    since = now - timedelta(days=1)
    tz = ZoneInfo(get_settings().report_timezone)
    lines = [f"<b>📊 Báo cáo Growth OS — {now.astimezone(tz).strftime('%d/%m/%Y')}</b>"]
    total_wait = 0
    for ws in s.scalars(select(Workspace).where(Workspace.status == WorkspaceStatus.active).order_by(Workspace.priority, Workspace.id)):
        states = dict(s.execute(select(VideoPackage.state, func.count()).where(VideoPackage.workspace_id == ws.id)
                                .group_by(VideoPackage.state)).all())
        waiting = states.get(PackageState.awaiting_approval, 0)
        total_wait += waiting
        tasks = s.scalar(select(func.count()).select_from(ProductionTask).where(
            ProductionTask.workspace_id == ws.id, ProductionTask.status == "open")) or 0
        producing = s.scalar(select(func.count()).select_from(ProductionProject).where(
            ProductionProject.workspace_id == ws.id, ProductionProject.status.in_(("in_production", "waiting_manual", "qa_failed")))) or 0
        events = dict(s.execute(select(ApprovalEvent.event_type, func.count()).where(
            ApprovalEvent.workspace_id == ws.id, ApprovalEvent.created_at >= since).group_by(ApprovalEvent.event_type)).all())
        q = usage(s, workspace_id=ws.id)
        lines += ["", f"<b>{html.escape(ws.name)}</b>"]
        lines.append(f"• Chờ bạn duyệt: <b>{waiting}</b> · Đang sản xuất: {producing} · Việc cần bạn làm: {tasks}")
        done = [f"{events[k]} {lbl}" for k, lbl in (("uploaded_private", "tải lên"), ("published", "xuất bản"),
                                                     ("scheduled", "hẹn giờ"), ("upload_failed", "lỗi tải lên")) if events.get(k)]
        if done:
            lines.append("• 24h qua: " + ", ".join(done))
        over = " (đã hết, mở lại lúc " + _reset_local(now, tz) + ")" if q["units"] >= ws.daily_youtube_quota_units else ""
        lines.append(f"• Quota YouTube hôm nay: {q['units']}/{ws.daily_youtube_quota_units}{over}")
        new_clusters = s.scalar(select(func.count()).select_from(CommentCluster).where(
            CommentCluster.workspace_id == ws.id, CommentCluster.status == "new", CommentCluster.created_at >= since,
            CommentCluster.category.in_(("request", "question", "confusion")))) or 0
        if new_clusters:
            lines.append(f"• {new_clusters} chủ đề bình luận mới đáng làm video")
        best = s.scalar(select(LearningInsight).where(LearningInsight.workspace_id == ws.id,
                                                      LearningInsight.confidence.in_(("medium", "high")))
                        .order_by(LearningInsight.median_ratio.desc()).limit(1))
        if best:
            lines.append(f"• Học được: {html.escape(best.statement)}")
    failed = s.scalar(select(func.count()).select_from(Job).where(Job.status == JobStatus.failed, Job.finished_at >= since)) or 0
    if failed:
        lines += ["", f"⚠️ {failed} tác vụ nền bị lỗi trong 24h — xem Automation Center."]
    from app.services import system
    if system.is_paused(s):
        lines += ["", "⏸ Hệ thống đang tạm dừng."]
    lines += ["", f"Tổng cộng {total_wait} video chờ duyệt. Duyệt trong app, không duyệt qua Telegram."]
    return "\n".join(lines)


def maybe_send_daily_report(s: Session, now: datetime | None = None) -> bool:
    """Called every few minutes; sends once per local day after the configured time."""
    if not configured(s) or not prefs(s)["daily_report"]:
        return False
    now = now or datetime.now(UTC)
    cfg = get_settings()
    tz = ZoneInfo(cfg.report_timezone)
    local = now.astimezone(tz)
    hh, mm = (int(x) for x in (prefs(s)["report_time"] or cfg.report_time).split(":"))
    if (local.hour, local.minute) < (hh, mm) or _setting(s, LAST_REPORT_KEY) == local.date().isoformat():
        return False
    send(s, build_report(s, now))
    _put(s, LAST_REPORT_KEY, local.date().isoformat())
    return True
