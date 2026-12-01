from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, text
from fastapi.testclient import TestClient

from app import db as dbmod
from app.config import get_settings
from app.integrations.youtube import MockYouTubeGateway, set_youtube_gateway
from app.migrate import upgrade

TOKEN = "test-token-123456"


@pytest.fixture()
def db_url(tmp_path, monkeypatch):
    # Default: throwaway SQLite file. Set TEST_DATABASE_URL to run the same suite on PostgreSQL
    # (the database is wiped before every test — never point it at real data).
    url = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{(tmp_path / 'test.db').as_posix()}"
    if url.startswith("postgresql"):
        eng = create_engine(url)
        with eng.begin() as c:
            c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
        eng.dispose()
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("LOCAL_API_TOKEN", TOKEN)
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    # real credentials from the developer's environment must never reach the automated suite
    for var in ("ELEVENLABS_API_KEY", "PEXELS_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY", "TELEGRAM_BOT_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    # Never touch the real YouTube API or start background jobs from the automated suite.
    monkeypatch.setenv("YOUTUBE_DATA_PROVIDER", "mock")
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    get_settings.cache_clear()
    upgrade(url)            # schema comes from Alembic, never create_all
    dbmod.init_engine(url)
    yield url
    get_settings.cache_clear()


@pytest.fixture()
def session(db_url):
    s = next(dbmod.get_session())
    yield s
    s.close()


@pytest.fixture()
def gw():
    g = MockYouTubeGateway()
    set_youtube_gateway(g)
    yield g
    set_youtube_gateway(None)


@pytest.fixture()
def yt():
    from app.integrations.youtube_data import MockYouTubeData, set_youtube_data
    src = MockYouTubeData()
    set_youtube_data(src)
    yield src
    set_youtube_data(None)


@pytest.fixture()
def client(db_url, gw, yt):
    from app.main import create_app
    with TestClient(create_app()) as c:
        c.headers.update({"X-Local-Token": TOKEN, "X-Actor": "manh"})
        yield c


A_CH = "UCmockAAAAAAAAAAAAAAAAAA"
B_CH = "UCmockBBBBBBBBBBBBBBBBBB"


@pytest.fixture()
def two_workspaces(client):
    """Two isolated workspaces, each mapped to a distinct mock-authorized channel."""
    a = client.post("/api/workspaces", json={"slug": "ws-a", "name": "A", "market_country": "VN", "language": "vi"}).json()
    b = client.post("/api/workspaces", json={"slug": "ws-b", "name": "B", "market_country": "US", "language": "en"}).json()
    r = client.post(f"/api/workspaces/{a['id']}/connect-youtube", json={"account_subject": "mock-google-sub-001", "channel_id": A_CH})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/workspaces/{b['id']}/connect-youtube", json={"account_subject": "mock-google-sub-002", "channel_id": B_CH})
    assert r.status_code == 200, r.text
    return a["id"], b["id"]


def make_package(client, ws: int, *, title="Video title", visibility="public", scheduled=None, submit=True):
    p = client.post(f"/api/workspaces/{ws}/packages", json={"working_title": title}).json()
    body = {"title": title, "description": "desc", "tags": ["x"], "visibility": visibility,
            "video_asset_ref": "demo://v.mp4", "thumbnail_asset_ref": "demo://t.png"}
    if scheduled:
        body["scheduled_publish_at"] = scheduled
    v = client.post(f"/api/workspaces/{ws}/packages/{p['id']}/versions", json=body)
    assert v.status_code == 201, v.text
    assert client.post(f"/api/workspaces/{ws}/packages/{p['id']}/qa", json={"passed": True}).status_code == 200
    appr = None
    if submit:
        r = client.post(f"/api/workspaces/{ws}/packages/{p['id']}/submit")
        assert r.status_code == 200, r.text
        appr = r.json()
    return p["id"], v.json(), appr


def approve_body(ws, version, channel):
    return {"workspace_id": ws, "version_id": version["id"], "content_hash": version["content_hash"],
            "target_channel_id": channel}
