"""M8: Telegram notifications + daily report (fake Telegram server), backups, restart recovery, desktop entrypoint."""
import json
from datetime import UTC, datetime

import httpx
import pytest

from app.services import maintenance, notify
from tests.conftest import approve_body, make_package, A_CH


class FakeTelegram:
    def __init__(self, updates=None):
        self.sent, self.calls = [], []
        self.updates = updates if updates is not None else [
            {"update_id": 1, "message": {"chat": {"id": -100, "type": "group"}}},
            {"update_id": 2, "message": {"chat": {"id": 987654321, "type": "private", "first_name": "Mạnh"}}}]

    def __call__(self, req: httpx.Request) -> httpx.Response:
        method = req.url.path.rsplit("/", 1)[-1]
        assert req.url.path.startswith("/botTESTTOKEN:abc/")
        self.calls.append(method)
        body = json.loads(req.content or b"{}")
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"username": "growth_bot"}})
        if method == "getUpdates":
            return httpx.Response(200, json={"ok": True, "result": self.updates})
        if method == "sendMessage":
            self.sent.append(body)
            return httpx.Response(200, json={"ok": True, "result": {"message_id": len(self.sent)}})
        return httpx.Response(404, json={"ok": False, "description": "Not Found"})


@pytest.fixture()
def tg(monkeypatch, db_url):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "TESTTOKEN:abc")
    fake = FakeTelegram()
    monkeypatch.setattr(notify, "_transport", httpx.MockTransport(fake))
    return fake


def test_telegram_setup_events_and_report(client, two_workspaces, tg):
    a, _ = two_workspaces
    st = client.get("/api/notifications/telegram").json()
    assert st["token_configured"] and not st["chat_id_configured"] and st["approval_via_telegram"] is False
    r = client.post("/api/settings/integrations/telegram_bot_token/test").json()
    assert r["ok"] and "@growth_bot" in r["message"]
    r = client.post("/api/notifications/telegram/detect-chat").json()
    assert r["chat_id_hint"] == "…4321" and r["name"] == "Mạnh" and r["chat_id_configured"]
    assert client.post("/api/notifications/telegram/test").json()["sent"] is True
    assert tg.sent[-1]["chat_id"] == "987654321"

    from app import db as dbmod
    s = next(dbmod.get_session())
    assert notify.flush_events(s) == 0          # first run only sets the cursor: no backlog flood
    pid, v, appr = make_package(client, a, title="Vì sao <bầu trời> xanh?")
    n_before = len(tg.sent)
    assert notify.flush_events(s) == 1
    msg = tg.sent[-1]["text"]
    assert "chờ bạn duyệt" in msg and "&lt;bầu trời&gt;" in msg and "Hàng chờ duyệt" in msg
    assert notify.flush_events(s) == 0 and len(tg.sent) == n_before + 1        # no duplicates
    # approve + mock upload → "uploaded" message; mock video ids get no Studio link
    client.post(f"/api/approvals/{appr['id']}/approve", json=approve_body(a, v, A_CH))
    client.post(f"/api/approvals/{appr['id']}/upload-private", json={"workspace_id": a})
    notify.flush_events(s)
    assert "Đã tải lên YouTube" in tg.sent[-1]["text"] and "studio.youtube.com" not in tg.sent[-1]["text"]

    rep = client.get("/api/reports/daily/preview").json()["text"]
    assert "<b>A</b>" in rep and "Chờ bạn duyệt" in rep and "1 tải lên" in rep and "không duyệt qua Telegram" in rep
    # once a day, only after the configured local time
    client.put("/api/notifications/prefs", json={"report_time": "7:00"})
    early = datetime(2026, 12, 2, 23, 30, tzinfo=UTC)     # 06:30 in Vietnam
    late = datetime(2026, 12, 3, 0, 30, tzinfo=UTC)       # 07:30 in Vietnam
    assert notify.maybe_send_daily_report(s, early) is False
    assert notify.maybe_send_daily_report(s, late) is True
    assert notify.maybe_send_daily_report(s, late) is False
    assert client.put("/api/notifications/prefs", json={"report_time": "25:00"}).status_code == 422
    s.close()


def test_telegram_not_configured_sends_nothing(client, db_url, monkeypatch):
    monkeypatch.setattr(notify, "_transport", httpx.MockTransport(lambda r: pytest.fail("no network expected")))
    from app import db as dbmod
    s = next(dbmod.get_session())
    assert notify.send(s, "x") is False and notify.flush_events(s) == 0
    assert notify.maybe_send_daily_report(s) is False
    assert client.post("/api/notifications/telegram/test").json()["sent"] is False
    s.close()


def test_detect_chat_without_message(client, tg):
    tg.updates.clear()
    r = client.post("/api/notifications/telegram/detect-chat")
    assert r.status_code == 422 and r.json()["error"]["code"] == "telegram_no_chat"


def test_backup_keeps_seven(client):
    for i in range(9):
        r = maintenance.backup_now(datetime(2026, 12, 1, 0, 0, i, tzinfo=UTC))
    if r["status"] == "skipped":               # PostgreSQL test run
        assert "pg_dump" in r["reason"]
        return
    items = client.get("/api/backups").json()["items"]
    assert len(items) == 7 and items[0]["file"] == "growth_os-20261201-000008.db"


def test_restart_recovery_marks_interrupted_upload(client, two_workspaces):
    from app import db as dbmod
    from app.models import PackageState, PublishingJob, VideoPackage
    from app.models_audience import CommentRun
    a, _ = two_workspaces
    pid, v, appr = make_package(client, a)
    client.post(f"/api/approvals/{appr['id']}/approve", json=approve_body(a, v, A_CH))
    s = next(dbmod.get_session())
    pkg = s.get(VideoPackage, pid)
    from app.services.packages import _move
    _move(s, pkg, PackageState.uploading_private, "manh", "upload_started")
    s.add(PublishingJob(workspace_id=a, package_id=pid, version_id=v["id"], approval_request_id=appr["id"],
                        action="upload_private", target_channel_id=A_CH, status="running", is_mock=True))
    s.add(CommentRun(workspace_id=a, scope="own", status="running"))
    s.commit()
    r = maintenance.recover_long_runs(s)
    assert r == {"comment_runs": 1, "research_runs": 0, "uploads": 1, "music_renders": 0}
    s.expire_all()
    assert s.get(VideoPackage, pid).state == PackageState.upload_failed
    job = s.query(PublishingJob).one()
    assert job.status == "interrupted" and "YouTube Studio" in job.error
    s.close()


def test_scheduler_registers_m8_jobs(db_url):
    from app.services import scheduler
    try:
        scheduler.start(None, enabled=True)
        ids = {j["id"] for j in scheduler.status()["jobs"]}
        assert {"inbox-scan", "notify", "own-stats", "own-comments", "backup"} <= ids
    finally:
        scheduler.shutdown()


def test_serve_refuses_default_token(monkeypatch, tmp_path):
    from app import serve
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LOCAL_API_TOKEN", "dev-local-token-change-me")
    with pytest.raises(SystemExit):
        serve.prepare_env()
