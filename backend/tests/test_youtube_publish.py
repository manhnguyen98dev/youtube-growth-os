"""M6: real Google gateway (OAuth device flow, resumable private upload, thumbnail, read-back, visibility)
exercised against a fake YouTube server (httpx.MockTransport). No network, no real credentials."""
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.config import get_settings
from app.integrations import google_oauth, youtube
from app.integrations.youtube import GoogleYouTubeGateway, set_youtube_gateway
from app.services import secrets
from tests.conftest import approve_body

CH = "UCrealChannel0000000000a"
OTHER = "UCsomeoneElse000000000aa"


class FakeYouTube:
    """Just enough of the YouTube Data API v3 to test our client; records every request."""

    def __init__(self, chunk_fail_once=False, thumbnail_status=200, channel=CH, lock_private=False):
        self.videos, self.requests, self.received = {}, [], 0
        self.chunk_fail_once, self.thumbnail_status, self.channel, self.lock_private = \
            chunk_fail_once, thumbnail_status, channel, lock_private
        self.meta, self.total = None, 0

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append((req.method, req.url.path, dict(req.url.params)))
        assert req.headers["authorization"].startswith("Bearer tok-sub")
        p = req.url.path
        if p == "/youtube/v3/channels":
            return httpx.Response(200, json={"items": [{"id": CH, "snippet": {"title": "Kênh Thật"}}]})
        if p == "/upload/youtube/v3/videos" and req.method == "POST":
            self.meta = json.loads(req.content)
            self.total = int(req.headers["x-upload-content-length"])
            return httpx.Response(200, headers={"location": "https://www.googleapis.com/upload/session/abc"})
        if p == "/upload/session/abc":
            rng = req.headers["content-range"]
            if rng.startswith("bytes */"):
                return httpx.Response(308, headers={"range": f"bytes=0-{self.received - 1}"} if self.received else {})
            if self.chunk_fail_once:
                self.chunk_fail_once = False
                self.received += len(req.content) // 2              # half arrived, then the connection broke
                return httpx.Response(503)
            start = int(rng.split(" ")[1].split("-")[0])
            assert start == self.received, (start, self.received)
            self.received += len(req.content)
            if self.received < self.total:
                return httpx.Response(308, headers={"range": f"bytes=0-{self.received - 1}"})
            vid = f"yt{len(self.videos) + 1:09d}"
            self.videos[vid] = {"id": vid, "snippet": {**self.meta["snippet"], "channelId": self.channel},
                                "status": {**self.meta["status"], "uploadStatus": "uploaded"}}
            return httpx.Response(200, json={"id": vid})
        if p == "/upload/youtube/v3/thumbnails/set":
            return httpx.Response(self.thumbnail_status, json={} if self.thumbnail_status == 200 else
                                  {"error": {"errors": [{"reason": "forbidden"}], "message": "no"}})
        if p == "/youtube/v3/videos" and req.method == "GET":
            v = self.videos.get(req.url.params["id"])
            return httpx.Response(200, json={"items": [v] if v else []})
        if p == "/youtube/v3/videos" and req.method == "PUT":
            body = json.loads(req.content)
            st = dict(body["status"])
            if self.lock_private:
                st["privacyStatus"] = "private"
            self.videos[body["id"]]["status"] = {**st, "uploadStatus": "processed"}
            return httpx.Response(200, json=self.videos[body["id"]])
        return httpx.Response(404)


@pytest.fixture()
def real(monkeypatch, db_url):
    state = {}

    def make(**kw):
        fake = FakeYouTube(**kw)
        monkeypatch.setattr(youtube, "CHUNK", 256 * 1024)          # several chunks for a small test file
        monkeypatch.setattr(youtube.time, "sleep", lambda s: None)
        g = GoogleYouTubeGateway(transport=httpx.MockTransport(fake), token_fn=lambda sub: f"tok-{sub}")
        set_youtube_gateway(g)
        state["g"] = g
        secrets.put_token("google:sub1", json.dumps({"refresh_token": "r", "email": "me@example.com"}))
        return fake, g
    yield make
    set_youtube_gateway(None)


def _approved_package(client, ws, *, visibility="public", scheduled=None):
    media = get_settings().media_root
    (media / "pub").mkdir(parents=True, exist_ok=True)
    (media / "pub" / "v.mp4").write_bytes(b"\x00" * (700 * 1024 + 123))
    (media / "pub" / "t.png").write_bytes(b"\x89PNG fake")
    p = client.post(f"/api/workspaces/{ws}/packages", json={"working_title": "Real"}).json()
    body = {"title": "Mặt trời hoạt động thế nào?", "description": "desc", "tags": ["mặt trời"], "visibility": visibility,
            "video_asset_ref": "pub/v.mp4", "thumbnail_asset_ref": "pub/t.png", "category_id": "28", "language": "vi",
            "synthetic_media_disclosure": True}
    if scheduled:
        body["scheduled_publish_at"] = scheduled
    v = client.post(f"/api/workspaces/{ws}/packages/{p['id']}/versions", json=body).json()
    client.post(f"/api/workspaces/{ws}/packages/{p['id']}/qa", json={"passed": True})
    appr = client.post(f"/api/workspaces/{ws}/packages/{p['id']}/submit").json()
    r = client.post(f"/api/approvals/{appr['id']}/approve", json=approve_body(ws, v, CH))
    assert r.status_code == 200, r.text
    return p["id"], appr


def _ws(client):
    ws = client.post("/api/workspaces", json={"slug": "real", "name": "Real", "market_country": "VN", "language": "vi"}).json()
    return ws["id"]


def test_connect_real_channel_upload_private_resume_and_schedule(client, real):
    fake, g = real(chunk_fail_once=True, thumbnail_status=403)
    ws = _ws(client)
    accts = client.get("/api/integrations/youtube/accounts").json()
    assert accts == []                                                # no YouTubeAccount row yet
    r = client.post(f"/api/workspaces/{ws}/connect-youtube", json={"account_subject": "sub1", "channel_id": CH})
    assert r.status_code == 200 and r.json()["is_mock"] is False, r.text
    accts = client.get("/api/integrations/youtube/accounts").json()
    assert accts[0]["channels"] == [{"channel_id": CH, "title": "Kênh Thật"}]
    when = (datetime.now(UTC) + timedelta(days=1)).replace(microsecond=0)
    pid, appr = _approved_package(client, ws, scheduled=when.isoformat())
    up = client.post(f"/api/approvals/{appr['id']}/upload-private", json={"workspace_id": ws})
    assert up.status_code == 200, up.text
    up = up.json()
    assert up["is_mock"] is False and up["youtube_video_id"] == "yt000000001" and up["readback_privacy_status"] == "private"
    assert "thumbnail" in up["error"]                                 # warning, not a failure
    assert fake.received == fake.total == 700 * 1024 + 123            # resumed after the broken chunk
    sn, st = fake.meta["snippet"], fake.meta["status"]
    assert st["privacyStatus"] == "private" and st["containsSyntheticMedia"] is True and not st["selfDeclaredMadeForKids"]
    assert sn["categoryId"] == "28" and sn["defaultAudioLanguage"] == "vi"
    pub = client.post(f"/api/publishing/{pid}/schedule", json={"workspace_id": ws}).json()
    assert pub["status"] == "succeeded" and pub["action"] == "schedule"
    status = fake.videos["yt000000001"]["status"]
    assert status["privacyStatus"] == "private" and status["publishAt"].startswith(when.strftime("%Y-%m-%dT%H:%M:%S"))
    assert status["containsSyntheticMedia"] is True                   # carried over by videos.update
    from sqlalchemy import select
    from app import db as dbmod
    from app.models_research import QuotaLedger
    s = next(dbmod.get_session())
    eps = [x.endpoint for x in s.scalars(select(QuotaLedger).where(QuotaLedger.workspace_id == ws))]
    assert "videos.insert" in eps and "videos.update" in eps and "thumbnails.set" in eps
    s.close()


def test_readback_on_other_channel_fails(client, real):
    real(channel=OTHER)
    ws = _ws(client)
    client.post(f"/api/workspaces/{ws}/connect-youtube", json={"account_subject": "sub1", "channel_id": CH})
    pid, appr = _approved_package(client, ws, visibility="public")
    r = client.post(f"/api/approvals/{appr['id']}/upload-private", json={"workspace_id": ws})
    assert r.status_code == 409 and r.json()["error"]["code"] == "destination_channel_mismatch"
    st = client.get(f"/api/workspaces/{ws}/packages/{pid}").json()["state"]
    assert st == "upload_failed"


def test_unaudited_project_keeps_video_private(client, real):
    real(lock_private=True, thumbnail_status=200)
    ws = _ws(client)
    client.post(f"/api/workspaces/{ws}/connect-youtube", json={"account_subject": "sub1", "channel_id": CH})
    pid, appr = _approved_package(client, ws, visibility="public")
    up = client.post(f"/api/approvals/{appr['id']}/upload-private", json={"workspace_id": ws}).json()
    assert up["error"] is None
    pub = client.post(f"/api/publishing/{pid}/schedule", json={"workspace_id": ws}).json()
    assert pub["status"] == "verify_failed" and "audit" in pub["error"]
    assert client.get(f"/api/workspaces/{ws}/packages/{pid}").json()["state"] == "published"


def test_mock_mapping_cannot_be_used_with_real_gateway(client, two_workspaces, real):
    from tests.conftest import make_package, A_CH
    a, _ = two_workspaces
    pid, v, appr = make_package(client, a)
    client.post(f"/api/approvals/{appr['id']}/approve", json=approve_body(a, v, A_CH))
    real()
    r = client.post(f"/api/approvals/{appr['id']}/upload-private", json={"workspace_id": a})
    assert r.status_code == 409 and r.json()["error"]["code"] == "channel_mode_mismatch"


def test_device_flow_stores_refresh_token_never_returns_it(client, monkeypatch, real):
    real()
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "GOCSPX-secret")
    polls = {"n": 0}
    idt = "x." + __import__("base64").urlsafe_b64encode(json.dumps({"sub": "sub9", "email": "kenh@example.com"}).encode()).decode().rstrip("=") + ".y"

    def google(req: httpx.Request) -> httpx.Response:
        form = dict(x.split("=", 1) for x in req.content.decode().split("&"))
        if req.url.path == "/device/code":
            assert "youtube" in form["scope"]
            return httpx.Response(200, json={"device_code": "dev", "user_code": "ABCD-EFGH", "verification_url":
                                             "https://www.google.com/device", "expires_in": 1800, "interval": 0})
        polls["n"] += 1
        if polls["n"] == 1:
            return httpx.Response(428, json={"error": "authorization_pending"})
        return httpx.Response(200, json={"access_token": "at", "refresh_token": "SECRET-REFRESH", "expires_in": 3600,
                                         "scope": "openid email https://www.googleapis.com/auth/youtube", "id_token": idt})
    monkeypatch.setattr(google_oauth, "_http", lambda: httpx.Client(transport=httpx.MockTransport(google)))
    f = client.post("/api/integrations/youtube/oauth/device").json()
    assert f["user_code"] == "ABCD-EFGH" and "device_code" not in f
    assert client.get(f"/api/integrations/youtube/oauth/device/{f['flow_id']}").json()["status"] == "pending"
    r = client.get(f"/api/integrations/youtube/oauth/device/{f['flow_id']}")
    assert r.json()["status"] == "connected" and r.json()["email"] == "kenh@example.com"
    assert "SECRET-REFRESH" not in r.text
    assert json.loads(secrets.get_token("google:sub9"))["refresh_token"] == "SECRET-REFRESH"
    labels = [a["label"] for a in client.get("/api/integrations/youtube/accounts").json()]
    assert "kenh@example.com" in labels
    assert client.delete("/api/integrations/youtube/accounts/sub9").status_code == 204
    assert secrets.get_token("google:sub9") is None
