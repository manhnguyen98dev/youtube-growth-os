"""Music-playlist template: folder import -> playlist render -> Shorts -> approval queue (real FFmpeg)."""
import shutil
import subprocess
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg required")


def _song(path: Path, freq: int, secs: int = 40, title: str | None = None) -> Path:
    args = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={secs}",
            "-ac", "2"]
    if title:
        args += ["-metadata", f"title={title}"]
    subprocess.run([*args, str(path)], check=True)
    return path


@pytest.fixture()
def folder(tmp_path):
    d = tmp_path / "Suno downloads"
    d.mkdir()
    _song(d / "Mưa Đêm.mp3", 330, title="Mưa Đêm Phố Cũ")
    _song(d / "Người Cũ (1).mp3", 440)
    _song(d / "Ly Cà Phê Nguội.mp3", 550)
    (d / "Ly Cà Phê Nguội.txt").write_text("[Verse]\nLy cà phê nguội trên bàn\n", encoding="utf-8")
    _song(d / "too-short.mp3", 600, secs=5)
    (d / "notes.docx").write_bytes(b"x")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x334155:s=1280x720", "-frames:v", "1",
                    str(d / "nen.jpg")], check=True)
    return d


def _wait(client, ws, pid, timeout=900):
    t0 = time.time()
    while time.time() - t0 < timeout:
        pl = next(p for p in client.get(f"/api/workspaces/{ws}/music/playlists").json() if p["id"] == pid)
        if pl["status"] != "rendering":
            return pl
        time.sleep(0.5)
    raise AssertionError("render did not finish")


def test_folder_scan_imports_songs_images_lyrics_and_dedupes(client, two_workspaces, folder):
    a, b = two_workspaces
    r = client.put(f"/api/workspaces/{a}/music/folder", json={"path": str(folder / "missing")})
    assert r.status_code == 422 and r.json()["error"]["code"] == "music_folder_missing"
    assert client.put(f"/api/workspaces/{a}/music/folder", json={"path": str(folder)}).status_code == 200
    r = client.post(f"/api/workspaces/{a}/music/scan", json={"style": "chill_buon"}).json()
    assert r["scan"]["tracks"] == 3 and r["scan"]["images"] == 1, r["scan"]
    assert any("ngắn" in x["reason"] for x in r["scan"]["skipped"])
    titles = {t["title"] for t in r["tracks"]}
    assert titles == {"Mưa Đêm Phố Cũ", "Người Cũ", "Ly Cà Phê Nguội"}          # tag title, "(1)" removed
    assert next(t for t in r["tracks"] if t["title"] == "Ly Cà Phê Nguội")["lyrics"].startswith("[Verse]")
    assert r["summary"]["unconfirmed"] == 3
    again = client.post(f"/api/workspaces/{a}/music/scan", json={}).json()
    assert again["scan"]["tracks"] == 0 and again["scan"]["duplicates"] >= 4
    # the other workspace sees nothing
    assert client.get(f"/api/workspaces/{b}/music").json()["tracks"] == []


def test_suno_prompts_are_copy_paste_ready():
    from app.services.music import suno_prompts
    r = suno_prompts("chill_buon", 12, None)
    assert "Vietnamese" in r["style"] and len(r["songs"]) == 12
    assert len({s["title"] for s in r["songs"]}) == 12
    assert any("gói trả phí" in s for s in r["steps"])


def test_playlist_render_shorts_and_approval(client, two_workspaces, folder):
    a, _ = two_workspaces
    client.put(f"/api/workspaces/{a}/music/folder", json={"path": str(folder)})
    lib = client.post(f"/api/workspaces/{a}/music/scan", json={"style": "chill_buon"}).json()
    ids = [t["id"] for t in lib["tracks"]]
    pl = client.post(f"/api/workspaces/{a}/music/playlists", json={"style": "chill_buon", "target_minutes": 60}).json()
    assert len(pl["track_ids"]) == 3 and pl["background_id"] == lib["images"][0]["id"]
    assert "Nhạc Chill Buồn" in pl["title"]
    # 3 x 40 s with two 3 s crossfades = 114 s
    assert abs(pl["planned_duration_s"] - 114) < 0.5
    r = client.patch(f"/api/workspaces/{a}/music/playlists/{pl['id']}",
                     json={"track_ids": list(reversed(ids)), "options": {"fps": 15}})
    assert r.json()["options"]["fps"] == 15
    assert client.post(f"/api/workspaces/{a}/music/playlists/{pl['id']}/submit").json()["error"]["code"] == "not_rendered"

    assert client.post(f"/api/workspaces/{a}/music/playlists/{pl['id']}/render").status_code == 200
    pl = _wait(client, a, pl["id"])
    assert pl["status"] == "rendered", pl["error"]
    assert abs(pl["duration_s"] - 114) < 1.5
    assert [round(c["start"]) for c in pl["chapters"]] == [0, 37, 74]
    assert "00:37 " in pl["seo"]["description"] and "AI" in pl["seo"]["description"]
    assert client.get(pl["render_url"]).status_code == 200
    assert client.get(pl["thumbnail_url"]).status_code == 200

    # nothing goes to the approval queue before the user confirms the rights for every song
    r = client.post(f"/api/workspaces/{a}/music/playlists/{pl['id']}/submit")
    assert r.status_code == 409 and r.json()["error"]["code"] == "rights_not_confirmed"
    assert client.post(f"/api/workspaces/{a}/music/rights", json={"ids": ids}).json()["confirmed"] == 3

    r = client.post(f"/api/workspaces/{a}/music/playlists/{pl['id']}/shorts", json={"count": 2, "seconds": 15})
    assert r.status_code == 200, r.text
    shorts = r.json()["shorts"]
    assert len(shorts) == 2 and client.get(shorts[0]["url"]).status_code == 200

    r = client.post(f"/api/workspaces/{a}/music/playlists/{pl['id']}/submit")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "submitted" and out["package_state"] == "awaiting_approval"
    queue = client.get("/api/approvals").json()
    assert any(x["package_id"] == out["package_id"] for x in queue)
    r = client.post(f"/api/workspaces/{a}/music/playlists/{pl['id']}/shorts/0/submit")
    assert r.status_code == 200 and r.json()["shorts"][0]["package_id"]

    # changing the playlist after rendering blocks submission until it is rendered again
    client.patch(f"/api/workspaces/{a}/music/playlists/{pl['id']}", json={"title": "Tên mới"})
    r = client.post(f"/api/workspaces/{a}/music/playlists/{pl['id']}/submit")
    assert r.status_code == 409 and r.json()["error"]["code"] == "stale_render"


def test_restart_marks_unfinished_render_failed(session, two_workspaces, folder):
    from app.models_music import MusicPlaylist
    from app.services.maintenance import recover_long_runs
    a, _ = two_workspaces
    pl = MusicPlaylist(workspace_id=a, title="x", track_ids=[], status="rendering")
    session.add(pl)
    session.commit()
    assert recover_long_runs(session)["music_renders"] == 1
    session.refresh(pl)
    assert pl.status == "failed" and "Dựng lại" in pl.error


def test_scene_picking_and_image_prompt():
    from app.services import scenes as sc
    assert sc.pick_scene("Mưa Đêm Phố Cũ", None, "chill_buon", 0) == "mua_dem"
    assert sc.pick_scene("Tết Về Quê", None, None, 0) == "xuan"
    assert sc.pick_scene("Ly Cà Phê Nguội", None, None, 0) == "phong_lofi"
    assert sc.pick_scene("Người Cũ", None, "lofi_ngu", 1) in sc.SCENES
    p = sc.illustration_prompt("Mưa Đêm", None, None)
    assert "2D" in p and "no text" in p and "rain" in p


def test_song_scene_and_own_picture(client, two_workspaces, folder):
    a, b = two_workspaces
    shutil.copy(folder / "nen.jpg", folder / "Người Cũ (1).jpg")       # same name as a song -> linked to it
    client.put(f"/api/workspaces/{a}/music/folder", json={"path": str(folder)})
    lib = client.post(f"/api/workspaces/{a}/music/scan", json={}).json()
    t = {x["title"]: x for x in lib["tracks"]}
    assert t["Người Cũ"]["image_id"] and not t["Mưa Đêm Phố Cũ"]["image_id"]
    assert t["Mưa Đêm Phố Cũ"]["image_prompt"] and lib["scenes"]
    aid = t["Mưa Đêm Phố Cũ"]["id"]
    r = client.patch(f"/api/workspaces/{a}/music/assets/{aid}", json={"scene": "xuan", "image_id": t["Người Cũ"]["image_id"]})
    x = next(y for y in r.json()["tracks"] if y["id"] == aid)
    assert x["scene"] == "xuan" and x["image_id"] == t["Người Cũ"]["image_id"]
    r = client.patch(f"/api/workspaces/{a}/music/assets/{aid}", json={"image_id": None})
    assert next(y for y in r.json()["tracks"] if y["id"] == aid)["image_id"] is None
    r = client.patch(f"/api/workspaces/{a}/music/assets/{aid}", json={"image_id": t["Người Cũ"]["id"]})
    assert r.status_code == 422
    assert client.get("/api/music/scenes/dem_sao/preview.jpg").headers["content-type"] == "image/jpeg"
    assert client.get("/api/music/scenes/nope/preview.jpg").status_code == 404


def test_cinema_look_renders_with_player_bar(client, two_workspaces, folder):
    a, _ = two_workspaces
    client.put(f"/api/workspaces/{a}/music/folder", json={"path": str(folder)})
    lib = client.post(f"/api/workspaces/{a}/music/scan", json={"style": "chill_buon"}).json()
    pl = client.post(f"/api/workspaces/{a}/music/playlists", json={"style": "chill_buon", "target_minutes": 60}).json()
    r = client.patch(f"/api/workspaces/{a}/music/playlists/{pl['id']}",
                     json={"options": {"visual": "cinema", "fps": 15, "brand": "Mưa Đêm Chill", "thumb_title": "Đến Khi Nào"}})
    assert r.json()["options"]["visual"] == "cinema" and r.json()["options"]["thumb_title"] == "Đến Khi Nào"
    assert pl["background_id"] == lib["images"][0]["id"]
    assert client.post(f"/api/workspaces/{a}/music/playlists/{pl['id']}/render").status_code == 200
    pl = _wait(client, a, pl["id"])
    assert pl["status"] == "rendered", pl["error"]
    assert abs(pl["duration_s"] - 114) < 1.5
    r = client.post(f"/api/workspaces/{a}/music/playlists/{pl['id']}/shorts", json={"count": 1, "seconds": 15})
    assert r.status_code == 200, r.text


def test_ai_photos_with_gemini_mocked(client, two_workspaces, folder, monkeypatch):
    import base64
    import io

    import httpx
    from PIL import Image
    a, _ = two_workspaces
    client.put(f"/api/workspaces/{a}/music/folder", json={"path": str(folder)})
    client.post(f"/api/workspaces/{a}/music/scan", json={"style": "chill_buon"})
    pl = client.post(f"/api/workspaces/{a}/music/playlists", json={"style": "chill_buon"}).json()
    assert "Cinematic" in pl["photo_prompt"] and "no text" in pl["photo_prompt"]
    lib = client.get(f"/api/workspaces/{a}/music").json()
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    from app.services import secrets
    monkeypatch.setattr(secrets, "_stored", lambda name: None)
    assert client.get(f"/api/workspaces/{a}/music").json()["ai_photos"] is False
    r = client.post(f"/api/workspaces/{a}/music/playlists/{pl['id']}/photos", json={"count": 1})
    assert r.status_code in (409, 412, 422, 503) and r.json()["error"]["code"] == "gemini_not_configured"

    monkeypatch.setenv("GEMINI_API_KEY", "test-key-123456")
    calls = []
    colors = iter(["#203040", "#405060", "#506070"])

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append((url, headers, json))
        buf = io.BytesIO()
        Image.new("RGB", (64, 36), next(colors)).save(buf, "PNG")
        if "preview" in url:
            raise AssertionError("first model should have worked")
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(buf.getvalue()).decode()}}]}}]})
    monkeypatch.setattr(httpx, "post", fake_post)
    r = client.post(f"/api/workspaces/{a}/music/playlists/{pl['id']}/photos", json={"count": 2, "prompt": "đêm mưa"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert len(out["generated"]) == 2 and len(out["images"]) == len(lib["images"]) + 2
    assert calls[0][1]["x-goog-api-key"] == "test-key-123456"
    assert calls[0][2]["generationConfig"]["imageConfig"]["aspectRatio"] == "16:9"
    img = next(i for i in out["images"] if i["id"] == out["generated"][0])
    assert img["source"] == "gemini" and "đêm mưa" in img["notes"]

    def quota(url, headers=None, json=None, timeout=None):
        return httpx.Response(429, json={"error": {"message": "Quota exceeded"}})
    monkeypatch.setattr(httpx, "post", quota)
    r = client.post(f"/api/workspaces/{a}/music/playlists/{pl['id']}/photos", json={"count": 1})
    assert r.status_code == 502 and "hạn mức" in r.json()["error"]["message"]
