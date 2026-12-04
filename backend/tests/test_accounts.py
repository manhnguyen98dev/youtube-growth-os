"""Draft channels (research first, create later) and the per-channel account profile."""
from tests.test_keywords import _prepare


def test_draft_workspace_research_then_create(client):
    r = client.post("/api/workspaces", json={"slug": "nhap-thien-van", "name": "Nháp · thiên văn", "market_country": "US",
                                             "language": "en", "status": "draft"})
    assert r.status_code == 201 and r.json()["status"] == "draft"
    ws = r.json()["id"]
    _prepare(client, ws)
    plan = client.post(f"/api/workspaces/{ws}/channel-plan/generate").json()["plan"]
    names = [n["name"] for n in plan["payload"]["name_candidates"]]
    assert names and not any(n.startswith("Nháp") for n in names)       # the draft label is never suggested
    keys = [c["key"] for c in plan["checklist"]]
    assert {"gmail", "backup_manager", "recovery", "connect_app"} <= set(keys) and keys[0] == "gmail"
    # "Tạo kênh": accept the plan, name the workspace, make it active
    pick = names[1]
    assert client.patch(f"/api/workspaces/{ws}/channel-plans/{plan['id']}",
                        json={"edits": {"chosen_name": pick}, "status": "accepted"}).status_code == 200
    out = client.patch(f"/api/workspaces/{ws}", json={"name": pick, "status": "active"}).json()
    assert out["name"] == pick and out["status"] == "active"


def test_account_profile_per_channel_and_overview(client, two_workspaces):
    a, b = two_workspaces
    assert client.get(f"/api/workspaces/{a}/account-profile").json()["owner_email"] == ""
    body = {"owner_email": "Kenh.A@gmail.com", "recovery_email": "backup@gmail.com", "two_step": True,
            "managers": [{"email": "backup@gmail.com", "role": "manager", "added_on": "2026-12-04"}]}
    r = client.put(f"/api/workspaces/{a}/account-profile", json=body)
    assert r.status_code == 200 and r.json()["owner_email"] == "kenh.a@gmail.com"
    client.put(f"/api/workspaces/{b}/account-profile", json={"owner_email": "kenh.b@gmail.com",
                                                              "managers": [{"email": "backup@gmail.com"}]})
    assert client.get(f"/api/workspaces/{b}/account-profile").json()["owner_email"] == "kenh.b@gmail.com"
    assert client.get(f"/api/workspaces/{a}/account-profile").json()["owner_email"] == "kenh.a@gmail.com"
    ov = client.get("/api/accounts/overview").json()
    rows = {c["workspace_id"]: c for c in ov["channels"]}
    assert rows[a]["has_backup_manager"] and "two_step" not in rows[a]["missing"] and "two_step" in rows[b]["missing"]
    shared = next(e for e in ov["emails"] if e["email"] == "backup@gmail.com")
    assert sorted(shared["workspaces"]) == sorted([a, b])


def test_account_profile_rejects_passwords_and_bad_emails(client, two_workspaces):
    a, _ = two_workspaces
    assert client.put(f"/api/workspaces/{a}/account-profile", json={"owner_email": "x@gmail.com", "password": "hunter2"}).status_code == 422
    assert client.put(f"/api/workspaces/{a}/account-profile", json={"owner_email": "not-an-email"}).status_code == 422


def test_music_niche_gets_music_names_and_seed_tags(client):
    from app.services import launch
    ws = client.post("/api/workspaces", json={"slug": "nhap-ballad", "name": "Nháp · ballad", "market_country": "VN",
                                              "language": "vi", "status": "draft"}).json()["id"]
    _prepare(client, ws, topics=("nhạc ballad buồn", "nhạc tâm trạng"))
    plan = client.post(f"/api/workspaces/{ws}/channel-plan/generate").json()["plan"]
    names = [n["name"] for n in plan["payload"]["name_candidates"]]
    assert "Ballad Buồn Radio" in names and "Ballad Buồn & Tâm Trạng" in names
    assert not any("Dễ Hiểu" in n or "Hỏi Đáp" in n for n in names)
    assert "kênh nhạc" in plan["payload"]["positioning"]["statement"]
    assert plan["effective"]["channel_keywords"]                       # falls back to the typed topics
    assert launch.is_music(["lofi việt"]) and not launch.is_music(["thiên văn học"])
