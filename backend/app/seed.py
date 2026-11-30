"""Two-workspace MOCK demo. Every channel here is a fixture labelled [MOCK]; nothing is real YouTube data.

    python -m app.seed            # migrate + seed (skips if workspaces already exist)
    python -m app.seed --reset    # wipe demo DB first (SQLite only)
"""
from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.config import get_settings
from app.db import get_session, init_engine
from app.integrations.youtube import get_youtube_gateway
from app.migrate import upgrade
from app.models import Workspace
from app.services import channels, packages
from app.services.packages import VersionInput

ACTOR = "seed-script"


def seed() -> None:
    settings = get_settings()
    if "--reset" in sys.argv and settings.database_url.startswith("sqlite:///"):
        from pathlib import Path
        for suffix in ("", "-wal", "-shm"):
            Path(settings.database_url.removeprefix("sqlite:///") + suffix).unlink(missing_ok=True)
    upgrade()
    init_engine()
    db = next(get_session())
    gw = get_youtube_gateway()
    if db.scalar(select(Workspace)):
        print("Workspaces already exist — skipping seed. Use --reset to start over.")
        return

    a = Workspace(slug="khoa-hoc-de-hieu", name="Khoa Học Dễ Hiểu", market_country="VN", language="vi",
                  timezone="Asia/Ho_Chi_Minh", priority=1, content_strategy="long_form",
                  description="Giải thích khoa học phổ thông bằng tiếng Việt (demo).", monthly_ai_budget_vnd=250_000)
    b = Workspace(slug="history-in-60", name="History in 60 Seconds", market_country="US", language="en",
                  timezone="America/New_York", priority=2, content_strategy="shorts",
                  description="Short history explainers for a US audience (demo).", monthly_ai_budget_vnd=150_000)
    db.add_all([a, b])
    db.commit()
    channels.connect_channel(db, gw, workspace_id=a.id, account_subject="mock-google-sub-001",
                             channel_id="UCmockAAAAAAAAAAAAAAAAAA")
    channels.connect_channel(db, gw, workspace_id=b.id, account_subject="mock-google-sub-002",
                             channel_id="UCmockBBBBBBBBBBBBBBBBBB")

    def make(ws, title, v: VersionInput, *, qa: bool | None = None, warnings=(), submit=False, fmt="long_form_candidate"):
        p = packages.create_package(db, workspace_id=ws.id, working_title=title, content_format=fmt, actor=ACTOR)
        packages.add_version(db, workspace_id=ws.id, package_id=p.id, data=v, actor=ACTOR)
        if qa is not None:
            packages.record_qa(db, workspace_id=ws.id, package_id=p.id, passed=qa, warnings=list(warnings), actor=ACTOR)
        if submit:
            packages.submit_for_approval(db, workspace_id=ws.id, package_id=p.id, actor=ACTOR)
        return p

    tomorrow = (datetime.now(UTC) + timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    make(a, "Vì sao bầu trời có màu xanh?", VersionInput(
        title="Vì sao bầu trời màu xanh? Giải thích trong 8 phút",
        description="Tán xạ Rayleigh giải thích đơn giản.\n\nNguồn: NASA, Britannica.\n#khoahoc #vatly",
        tags=["khoa học", "vật lý", "bầu trời"], category_id="27", language="vi", visibility="public",
        scheduled_publish_at=tomorrow, video_asset_ref="demo://render/sky-v1.mp4",
        thumbnail_asset_ref="demo://thumb/sky-v1.png", synthetic_media_disclosure=True,
        evidence_links=["https://www.youtube.com/results?search_query=v%C3%AC+sao+b%E1%BA%A7u+tr%E1%BB%9Di+m%C3%A0u+xanh"]),
        qa=True, warnings=["Loudness -13.2 LUFS (target -14 ± 1)"], submit=True)
    make(a, "Lỗ đen hoạt động thế nào?", VersionInput(
        title="Lỗ đen hoạt động như thế nào?", language="vi", video_asset_ref="demo://render/bh-v1.mp4"))
    make(b, "Why Rome fell in 60 seconds", VersionInput(
        title="Why Did Rome Really Fall? #shorts", description="The short version. #history #rome",
        tags=["history", "rome"], category_id="27", language="en", visibility="public",
        video_asset_ref="demo://render/rome-v1.mp4", thumbnail_asset_ref="demo://thumb/rome-v1.png"),
        qa=True, submit=True, fmt="short_candidate")
    make(b, "The shortest war in history", VersionInput(
        title="The 38-Minute War", language="en", video_asset_ref="demo://render/war-v1.mp4"),
        qa=False, warnings=["Missing subtitles", "Black frames at 00:41"], fmt="short_candidate")
    print(f"Seeded 2 MOCK workspaces into {settings.database_url}")


if __name__ == "__main__":
    seed()
