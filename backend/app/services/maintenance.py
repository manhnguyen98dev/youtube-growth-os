"""Milestone 8 — restart recovery for long-running work and daily local backups (spec §31, §33).

A restart never re-runs or approves anything. Anything left half-done is marked as interrupted with a plain
message so the user decides what to do next.
"""
from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import PackageState, PublishingJob, VideoPackage
from app.models_audience import CommentRun
from app.models_research import DiscoveryRun

log = logging.getLogger("growth_os.maintenance")
KEEP_BACKUPS = 7
RESTART_NOTE = ("Ứng dụng bị tắt trong lúc tải lên. Video có thể đã có trên YouTube ở chế độ riêng tư: "
                "kiểm tra YouTube Studio trước khi thử tải lại.")


def recover_long_runs(s: Session) -> dict:
    from app.services.packages import _move
    now = datetime.now(UTC)
    n_comments = s.execute(update(CommentRun).where(CommentRun.status == "running")
                           .values(status="interrupted", error="Bị dừng do ứng dụng khởi động lại", finished_at=now)
                           ).rowcount or 0
    n_research = s.execute(update(DiscoveryRun).where(DiscoveryRun.status == "running")
                           .values(status="failed", error="Interrupted by application restart",
                                   finished_at=now)).rowcount or 0
    n_upload = 0
    for job in s.scalars(select(PublishingJob).where(PublishingJob.status == "running")):
        job.status = "interrupted"
        job.error = RESTART_NOTE
        job.completed_at = now
        pkg = s.get(VideoPackage, job.package_id)
        if pkg is not None and pkg.state == PackageState.uploading_private:
            _move(s, pkg, PackageState.upload_failed, "system", "upload_failed", note=RESTART_NOTE)
        n_upload += 1
    s.commit()
    from app.services.music import recover as recover_music
    n_music = recover_music(s)
    return {"comment_runs": n_comments, "research_runs": n_research, "uploads": n_upload, "music_renders": n_music}


def backup_dir() -> Path:
    return get_settings().data_dir / "backups"


def sqlite_path() -> Path | None:
    url = get_settings().database_url
    if not url.startswith("sqlite:///"):
        return None
    return Path(url.removeprefix("sqlite:///"))


def backup_now(now: datetime | None = None) -> dict:
    """Consistent online copy via SQLite's backup API (safe while the app writes). Keeps the newest 7.
    PostgreSQL installs are expected to use pg_dump; we report that instead of pretending."""
    src = sqlite_path()
    if src is None:
        return {"status": "skipped", "reason": "Cơ sở dữ liệu không phải SQLite; dùng pg_dump để sao lưu."}
    if not src.exists():
        return {"status": "skipped", "reason": "Chưa có cơ sở dữ liệu"}
    d = backup_dir()
    d.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%d-%H%M%S")
    dst = d / f"growth_os-{stamp}.db"
    a, b = sqlite3.connect(src), sqlite3.connect(dst)
    try:
        a.backup(b)
    finally:                      # `with sqlite3.connect()` does not close; Windows then refuses to delete old copies
        b.close()
        a.close()
    old = sorted(d.glob("growth_os-*.db"))[:-KEEP_BACKUPS]
    for p in old:
        p.unlink(missing_ok=True)
    log.info("Backup written: %s", dst.name)
    return {"status": "ok", "file": dst.name, "bytes": dst.stat().st_size, "kept": min(KEEP_BACKUPS, len(list(d.glob('growth_os-*.db'))))}


def list_backups() -> list[dict]:
    d = backup_dir()
    if not d.exists():
        return []
    return [{"file": p.name, "bytes": p.stat().st_size,
             "created_at": datetime.fromtimestamp(p.stat().st_mtime, UTC).isoformat()}
            for p in sorted(d.glob("growth_os-*.db"), reverse=True)]
