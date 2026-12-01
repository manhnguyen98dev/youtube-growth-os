"""Milestone 4 — Channel Launch Studio (mock YouTube only, no AI)."""
from app.services import launch
from tests.test_keywords import FixedSearch, _prepare, _swap_source


def _plan(client, ws, **body):
    r = client.post(f"/api/workspaces/{ws}/channel-plan/generate", json=body or None)
    assert r.status_code == 200, r.text
    return r.json()


def _validated(client, ws, passed="black hole", failed="cooking pasta"):
    """One keyword that passes the 10-result test and one that fails it."""
    kp = client.post(f"/api/workspaces/{ws}/keywords", json={"phrase": passed}).json()
    kf = client.post(f"/api/workspaces/{ws}/keywords", json={"phrase": failed}).json()
    _swap_source(FixedSearch([f"{passed} explained {i}" for i in range(8)] + ["random"] * 2))
    client.post(f"/api/workspaces/{ws}/keywords/validate", json={"candidate_ids": [kp["id"]]})
    _swap_source(FixedSearch(["unrelated video"] * 10))
    client.post(f"/api/workspaces/{ws}/keywords/validate", json={"candidate_ids": [kf["id"]]})
    return kp, kf


def test_plan_requires_market_brief(client, two_workspaces):
    _, b = two_workspaces
    r = client.post(f"/api/workspaces/{b}/channel-plan/generate")
    assert r.status_code == 400 and r.json()["error"]["code"] == "no_brief"
    assert client.get(f"/api/workspaces/{b}/channel-plan").status_code == 404


def test_generate_full_plan_from_evidence(client, two_workspaces):
    _, b = two_workspaces
    _prepare(client, b)
    out = _plan(client, b)
    assert out["created"] is True
    plan = out["plan"]
    p = plan["payload"]
    assert plan["method"] == "deterministic_v1" and plan["ai_status"] == "not_configured" and plan["version"] == 1
    for key in ("positioning", "name_candidates", "description", "channel_keywords", "pillars", "exclusions",
                "visual_brief", "playlists", "cadence", "backlog_summary"):
        assert p[key], key
    assert p["positioning"]["statement"] and p["positioning"]["audience_promise"]
    assert "do NOT" in p["disclaimer"]                       # keywords don't decide classification
    assert all(n["note"] and n["status"] in ("needs_check", "too_similar", "contains_competitor_name") for n in p["name_candidates"])
    assert p["description"]["char_count"] <= 1000 and p["channel_keywords"]["char_count"] <= 500
    assert plan["inputs"]["brief_id"] == plan["brief_id"] and plan["inputs"]["fingerprint"]
    assert plan["checklist_progress"] == {"done": 0, "total": len(launch.CHECKLIST["en"])}
    assert all(i["user_controlled"] for i in plan["checklist"])


def test_thirty_ideas_are_evidence_linked_and_formats_separate(client, two_workspaces):
    _, b = two_workspaces
    _prepare(client, b)
    plan = _plan(client, b)["plan"]
    ideas = client.get(f"/api/workspaces/{b}/content-ideas").json()
    assert ideas["total"] == 30
    split = plan["payload"]["cadence"]["backlog_split"]
    assert sum(ideas["by_format"].values()) == 30 and ideas["by_format"]["long_form_candidate"] >= split["long_form_candidate"]
    for i in ideas["items"]:
        assert i["format"] in ("short_candidate", "long_form_candidate")
        assert i["evidence"]["brief_id"] == plan["brief_id"]
        assert i["pattern"]["title_template"] and i["pattern"]["source"]
        assert i["adaptation_plan"] and "own" in i["adaptation_plan"]
        assert i["primary_keyword"]["phrase"] and i["primary_keyword"]["status"]
        assert i["label"] == ("experiment" if i["is_experiment"] else "proven_pattern")
        assert i["required_assets"] and i["effort"] in ("low", "medium", "high")
        if i["format"] == "short_candidate":
            assert i["target_duration_seconds"] <= 60
        else:
            assert 300 <= i["target_duration_seconds"] <= 1800
        if not i["is_experiment"]:      # proven = backed by competitor outliers, never low confidence
            assert i["competitor_refs"] and i["confidence"] != "low"
        else:
            assert i["confidence"] == "low"
    assert len({i["title"].lower() for i in ideas["items"]}) == 30   # no duplicate working titles
    assert [i["rank"] for i in ideas["items"]] == list(range(1, 31))
    shorts = client.get(f"/api/workspaces/{b}/content-ideas", params={"format": "short_candidate"}).json()
    assert all(i["format"] == "short_candidate" for i in shorts["items"])


def test_strategy_controls_backlog_split(client, two_workspaces):
    _, b = two_workspaces
    _prepare(client, b)
    client.patch(f"/api/workspaces/{b}", json={"content_strategy": "shorts"})
    plan = _plan(client, b)["plan"]
    c = plan["payload"]["cadence"]
    assert c["backlog_split"] == {"long_form_candidate": 6, "short_candidate": 24}
    assert c["shorts_per_week"] > c["long_form_per_week"]
    by = client.get(f"/api/workspaces/{b}/content-ideas").json()["by_format"]
    assert by["short_candidate"] >= 24 and by["long_form_candidate"] <= 6


def test_validated_keywords_drive_channel_keywords_and_exclusions(client, two_workspaces):
    _, b = two_workspaces
    _prepare(client, b)
    kp, kf = _validated(client, b)
    p = _plan(client, b)["plan"]["payload"]
    phrases = [i["phrase"] for i in p["channel_keywords"]["items"]]
    assert "black hole" in phrases and "cooking pasta" not in phrases
    assert all(i["status"] in ("passed", "provisional") for i in p["channel_keywords"]["items"])
    excl = [e for e in p["exclusions"] if e["kind"] == "failed_keyword"]
    assert any(e["keyword_id"] == kf["id"] and "0/10" in e["reason"] for e in excl)
    assert not any("cooking" in pl["term"] for pl in p["pillars"])
    ideas = client.get(f"/api/workspaces/{b}/content-ideas").json()["items"]
    assert not any((i["primary_keyword"] or {}).get("phrase") == "cooking pasta" for i in ideas)
    assert any((i["primary_keyword"] or {}).get("id") == kp["id"] for i in ideas)


def test_generate_is_idempotent_and_versioned(client, two_workspaces):
    _, b = two_workspaces
    _prepare(client, b)
    first = _plan(client, b)
    again = _plan(client, b)
    assert again["created"] is False and again["plan"]["id"] == first["plan"]["id"]
    forced = _plan(client, b, force=True)
    assert forced["created"] is True and forced["plan"]["version"] == 2
    # new evidence (a validated keyword) changes the fingerprint -> new version without force
    _validated(client, b)
    v3 = _plan(client, b)
    assert v3["created"] is True and v3["plan"]["version"] == 3
    hist = client.get(f"/api/workspaces/{b}/channel-plans").json()
    assert [h["version"] for h in hist] == [3, 2, 1]
    # ideas listing defaults to the latest plan; old plans stay readable
    assert {i["plan_id"] for i in client.get(f"/api/workspaces/{b}/content-ideas").json()["items"]} == {v3["plan"]["id"]}
    old = client.get(f"/api/workspaces/{b}/content-ideas", params={"plan_id": first["plan"]["id"]}).json()
    assert old["total"] == 30


def test_user_edits_and_acceptance(client, two_workspaces):
    _, b = two_workspaces
    _prepare(client, b)
    p1 = _plan(client, b)["plan"]
    r = client.patch(f"/api/workspaces/{b}/channel-plans/{p1['id']}",
                     json={"edits": {"chosen_name": "My Channel", "description": "Hello"}, "status": "accepted"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["effective"]["name"] == "My Channel" and body["effective"]["description"] == "Hello"
    assert body["payload"]["description"]["text"] != "Hello"     # generated evidence kept separately
    assert body["status"] == "accepted" and body["accepted_at"]
    bad = client.patch(f"/api/workspaces/{b}/channel-plans/{p1['id']}", json={"edits": {"payload": {}}})
    assert bad.status_code == 422
    long = client.patch(f"/api/workspaces/{b}/channel-plans/{p1['id']}", json={"edits": {"description": "x" * 1001}})
    assert long.status_code == 422
    kws = client.patch(f"/api/workspaces/{b}/channel-plans/{p1['id']}", json={"edits": {"channel_keywords": ["k" * 60] * 9}})
    assert kws.status_code == 422
    p2 = _plan(client, b, force=True)["plan"]
    client.patch(f"/api/workspaces/{b}/channel-plans/{p2['id']}", json={"status": "accepted"})
    assert client.get(f"/api/workspaces/{b}/channel-plans/{p1['id']}").json()["status"] == "archived"


def test_checklist_and_idea_status(client, two_workspaces):
    _, b = two_workspaces
    _prepare(client, b)
    plan = _plan(client, b)["plan"]
    item = plan["checklist"][0]
    r = client.patch(f"/api/workspaces/{b}/launch-checklist/{item['id']}", json={"done": True}).json()
    assert r["done"] is True and r["done_by"] == "manh" and r["done_at"]
    assert client.get(f"/api/workspaces/{b}/channel-plan").json()["checklist_progress"]["done"] == 1
    idea = client.get(f"/api/workspaces/{b}/content-ideas").json()["items"][0]
    r = client.patch(f"/api/workspaces/{b}/content-ideas/{idea['id']}", json={"status": "selected", "notes": "go"})
    assert r.json()["status"] == "selected"
    assert client.patch(f"/api/workspaces/{b}/content-ideas/{idea['id']}", json={"status": "published"}).status_code == 422
    sel = client.get(f"/api/workspaces/{b}/content-ideas", params={"status": "selected"}).json()
    assert sel["total"] == 1


def test_manual_idea_is_an_experiment(client, two_workspaces):
    _, b = two_workspaces
    _prepare(client, b)
    _plan(client, b)
    r = client.post(f"/api/workspaces/{b}/content-ideas",
                    json={"title": "My own idea", "format": "short_candidate", "keyword": "mars rover"})
    assert r.status_code == 201
    i = r.json()
    assert i["source"] == "manual" and i["is_experiment"] and i["label"] == "experiment" and i["confidence"] == "low"
    assert i["primary_keyword"]["phrase"] == "mars rover" and i["primary_keyword"]["status"] == "candidate"
    assert client.get(f"/api/workspaces/{b}/content-ideas").json()["total"] == 31
    assert client.post(f"/api/workspaces/{b}/content-ideas", json={"title": "x", "format": "video"}).status_code == 422


def test_workspace_isolation(client, two_workspaces):
    a, b = two_workspaces
    _prepare(client, b)
    plan = _plan(client, b)["plan"]
    idea = client.get(f"/api/workspaces/{b}/content-ideas").json()["items"][0]
    assert client.get(f"/api/workspaces/{a}/channel-plans/{plan['id']}").status_code == 404
    assert client.patch(f"/api/workspaces/{a}/channel-plans/{plan['id']}", json={"status": "accepted"}).status_code == 404
    assert client.patch(f"/api/workspaces/{a}/content-ideas/{idea['id']}", json={"status": "selected"}).status_code == 404
    item = plan["checklist"][0]
    assert client.patch(f"/api/workspaces/{a}/launch-checklist/{item['id']}", json={"done": True}).status_code == 404
    assert client.get(f"/api/workspaces/{a}/content-ideas", params={"plan_id": plan["id"]}).status_code == 404
    assert client.get(f"/api/workspaces/{a}/channel-plans").json() == []


def test_writes_need_local_token(client, two_workspaces):
    _, b = two_workspaces
    r = client.post(f"/api/workspaces/{b}/channel-plan/generate", headers={"X-Local-Token": "wrong"})
    assert r.status_code == 401


def test_vietnamese_plan_and_name_similarity(client, two_workspaces):
    a, _ = two_workspaces
    _prepare(client, a)
    p = _plan(client, a)["plan"]
    assert "tiếng Việt" in p["payload"]["positioning"]["statement"]
    assert p["checklist"][0]["title"] == launch.CHECKLIST["vi"][0][2]
    ideas = client.get(f"/api/workspaces/{a}/content-ideas").json()["items"]
    assert all("Không dùng lại" in i["adaptation_plan"] for i in ideas)


def test_name_candidates_flag_competitor_lookalikes():
    class W:
        name = "Space Facts Daily"
    out = launch._name_candidates(W(), [{"name": "Black Hole", "term": "black hole"}], [], ["Black Hole Explained", "Other"], "en")
    by = {n["name"]: n for n in out}
    assert by["Black Hole Explained"]["status"] == "too_similar"
    assert by["The Black Hole Corner"]["status"] == "needs_check"
    out2 = launch._name_candidates(W(), [{"name": "History", "term": "history"}], [], ["HISTORY"], "en")
    by2 = {n["name"]: n["status"] for n in out2}
    assert by2["History Explained"] == "contains_competitor_name" and by2["Space Facts Daily"] == "needs_check"
    assert by["Black Hole Explained"]["similar_competitors"] == ["Black Hole Explained"]
    assert by["Space Facts Daily"]["status"] == "needs_check"


def test_title_templates_cover_both_languages():
    assert launch._title("vi", "question", "short_candidate", "hố đen") == "Hố đen là gì?"
    assert launch._title("en", "comparison", "long_form_candidate", "mars") == "What is mars, and why does it matter?"
    q = launch._title("en", "audience_question", "short_candidate", "x", question="Why is space dark? I wonder a lot.")
    assert q == "Your question: Why is space dark?"
