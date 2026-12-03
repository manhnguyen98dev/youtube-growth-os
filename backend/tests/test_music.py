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


def _wait(client, ws, pid, timeout=120):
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
