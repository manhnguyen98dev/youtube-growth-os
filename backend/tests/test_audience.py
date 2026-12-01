"""M7 — comment insights (aggregate, no personal data), draft-only replies, own-channel learning."""
from datetime import UTC, datetime, timedelta

from app.integrations.youtube_data import set_youtube_data
from app.services import audience as au
from tests.conftest import B_CH
from tests.test_keywords import _prepare

NOW = datetime.now(UTC)


def _ts(days):
    return (NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


class OwnChannel:
    """Fake YouTube data for the workspace's own channel (mock mode, matches the mock channel mapping)."""
    is_mock = True

    def __init__(self, views=None):
        self.vids = [f"own{i:08d}abc"[:11] for i in range(6)]
        self.views = views or [5000, 900, 1200, 15000, 800, 1000]
        self.calls = []

    def list_channels(self, ids):
        self.calls.append(("channels.list", ids))
        return [{"id": B_CH, "snippet": {"title": "History in 60 Seconds", "publishedAt": _ts(400)},
                 "statistics": {"subscriberCount": "1000", "viewCount": "50000", "videoCount": "6"},
                 "contentDetails": {"relatedPlaylists": {"uploads": "UUown"}}}]

    def playlist_video_ids(self, pl, n):
        return self.vids[:n]

    def list_videos(self, ids):
        out = []
        for i, v in enumerate(self.vids):
            if v in ids:
                fmt = "PT45S" if i % 2 else "PT8M"
                out.append({"id": v, "snippet": {"title": f"Video {i} why rome fell" if i % 2 == 0 else f"Top 5 facts {i}",
                                                  "publishedAt": _ts(10 + i)},
                            "statistics": {"viewCount": str(self.views[i]), "likeCount": "10", "commentCount": "3"},
                            "contentDetails": {"duration": fmt}})
        return out

    def comment_threads(self, video_id, n):
        texts = [("Can you make a video about the roman army?", 40), ("Please make a part 2 about the roman army", 12),
                 ("Why did the roman army collapse so fast?", 30), ("Why did the roman army lose to the goths?", 8),
                 ("I don't understand the roman army reforms", 5), ("Great video, thanks!", 2),
                 ("This is wrong, roman army numbers are incorrect", 3), ("first", 0)]
        items = []
        for i, (t, likes) in enumerate(texts):
            items.append({"id": f"t{video_id}{i}", "snippet": {"totalReplyCount": 1 if i == 5 else 0, "topLevelComment": {
                "id": f"c{video_id}{i}", "snippet": {"textOriginal": t, "likeCount": likes, "publishedAt": _ts(1),
                                                     "authorDisplayName": "Real Person", "authorChannelId": {"value": "UCperson"}}}},
                          "replies": {"comments": [{"snippet": {"authorChannelId": {"value": B_CH}}}]} if i == 5 else {}})
        return items


def test_classify_vi_en():
    assert au.classify("Làm thêm video về hố đen đi ad", "vi") == "request"
    assert au.classify("Tại sao ánh sáng không thoát ra được?", "vi") == "question"
    assert au.classify("Mình vẫn không hiểu đoạn chân trời sự kiện", "vi") == "confusion"
    assert au.classify("Sai rồi, số liệu này không đúng", "vi") == "objection"
    assert au.classify("Video hay quá, cảm ơn ad", "vi") == "praise"
    assert au.classify("Can you make a part 2?", "en") == "request"
    assert au.classify("ok", "en") == "other"


def test_competitor_comments_become_aggregate_insights_without_personal_data(client, two_workspaces):
    _, b = two_workspaces
    _prepare(client, b)
    r = client.post(f"/api/workspaces/{b}/audience/collect", json={"scope": "competitors", "videos": 5})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["run"]["status"] == "succeeded" and d["run"]["comments"] > 0 and d["run"]["quota_units"] == d["run"]["videos"]
    assert d["totals"]["question"] > 0 and d["totals"]["request"] > 0
    assert "Real Person" not in r.text and "author" not in r.text.lower()
    c = d["categories"]["request"][0]
    assert c["label_kind"] == "paraphrase_template" and c["samples"][0]["kind"] == "exact_excerpt"
    assert c["samples"][0]["url"].startswith("https://www.youtube.com/watch?v=")
    # cluster -> evidence-linked idea, cluster marked used
    idea = client.post(f"/api/workspaces/{b}/audience/clusters/{c['id']}/idea", json={}).json()
    assert idea["source"] == "comments" and idea["evidence"]["kind"] == "audience_comments"
    assert idea["evidence"]["exact_excerpts"]
    assert client.post(f"/api/workspaces/{b}/audience/clusters/{c['id']}/idea", json={}).status_code == 409
    # dismiss hides a cluster
    other = d["categories"]["question"][0]
    client.patch(f"/api/workspaces/{b}/audience/clusters/{other['id']}", json={"status": "dismissed"})
    ids = [x["id"] for x in client.get(f"/api/workspaces/{b}/audience/insights").json()["categories"]["question"]]
    assert other["id"] not in ids


def test_isolation_and_token(client, two_workspaces):
    a, b = two_workspaces
    _prepare(client, b)
    d = client.post(f"/api/workspaces/{b}/audience/collect", json={"videos": 3}).json()
    cid = next(x for v in d["categories"].values() for x in v)["id"]
    assert client.patch(f"/api/workspaces/{a}/audience/clusters/{cid}", json={"status": "dismissed"}).status_code == 404
    assert client.get(f"/api/workspaces/{a}/audience/insights").json()["comments_stored"] == 0
    assert client.post(f"/api/workspaces/{b}/audience/collect", json={}, headers={"X-Local-Token": "x"}).status_code == 401


def test_own_comments_reply_drafts_are_draft_only(client, two_workspaces):
    _, b = two_workspaces
    src = OwnChannel()
    set_youtube_data(src)
    d = client.post(f"/api/workspaces/{b}/audience/collect", json={"scope": "own", "videos": 2}).json()
    assert d["run"]["status"] == "succeeded", d
    themes = {c["theme"] for c in d["categories"]["request"] + d["categories"]["question"]}
    assert "roman army" in themes
    r = client.post(f"/api/workspaces/{b}/audience/reply-drafts").json()
    assert r["created"] > 0
    items = r["items"]
    assert all(x["comment"]["excerpt"] != "Great video, thanks!" for x in items)     # already answered by the creator
    q = next(x for x in items if x["comment"]["category"] == "question")
    assert q["has_placeholders"]
    url = f"/api/workspaces/{b}/audience/reply-drafts/{q['id']}"
    assert client.patch(url, json={"status": "approved"}).json()["error"]["code"] == "placeholders_left"
    assert client.patch(url, json={"status": "done"}).status_code == 422
    client.patch(url, json={"text": "Mainly because of money and politics, more in the next video!"})
    ok = client.patch(url, json={"status": "approved"}).json()
    assert ok["status"] == "approved" and ok["decided_by"] == "manh" and ok["kind"] == "user"
    assert client.patch(url, json={"status": "approved"}, headers={"X-Actor": "scheduler"}).status_code == 422
    assert client.patch(url, json={"status": "done"}).json()["status"] == "done"
    pin = client.get(f"/api/workspaces/{b}/audience/pinned-comment/{src.vids[0]}").json()
    assert pin["text"] and "roman army" in pin["text"] and pin["kind"] == "template_draft"


def test_own_channel_learning_and_studio_csv(client, two_workspaces):
    _, b = two_workspaces
    set_youtube_data(OwnChannel())
    r = client.post(f"/api/workspaces/{b}/learning/refresh").json()
    assert r["refresh"]["videos"] == 6 and len(r["videos"]) == 6
    assert all(v["ratio_vs_channel_median"] is not None for v in r["videos"])
    fmt = {l["value"]: l for l in r["learnings"] if l["dimension"] == "format"}
    assert set(fmt) == {"short_candidate", "long_form_candidate"}
    assert fmt["long_form_candidate"]["median_ratio"] > fmt["short_candidate"]["median_ratio"]
    assert fmt["long_form_candidate"]["confidence"] == "low"                      # 3 videos only
    vids = [v["video_id"] for v in r["videos"]]
    csv = "Content,Video title,Views,Impressions,Impressions click-through rate (%),Average view duration,Average percentage viewed (%)\n"
    csv += "Total,,1000,9000,5.1,0:00:40,40\n"
    for i, v in enumerate(vids):
        csv += f"{v},t,{100 * (i + 1)},{1000 * (i + 1)},{4 + i},0:01:{10 + i:02d},{30 + i}\n"
    up = client.post(f"/api/workspaces/{b}/learning/studio-csv", files={"file": ("export.csv", csv.encode(), "text/csv")},
                     data={"period": "28 ngày"}).json()
    assert up["import"]["imported"] == 6 and up["import"]["skipped_rows"] == 1
    v0 = next(v for v in up["videos"] if v["video_id"] == vids[0])
    assert v0["ctr_percent"] == 4.0 and v0["avg_view_duration_seconds"] == 70
    assert any(l["median_ctr"] is not None for l in up["learnings"])
    bad = client.post(f"/api/workspaces/{b}/learning/studio-csv", files={"file": ("x.csv", b"a,b\n1,2\n", "text/csv")})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "csv_missing_content"


def test_learning_signals_reorder_schedule(session, client, two_workspaces):
    from app.models_audience import LearningInsight
    from app.models_launch import ContentIdea
    from app.services import production
    _, b = two_workspaces
    for k, pillar in enumerate(["Weak", "Strong"]):
        session.add(ContentIdea(workspace_id=b, rank=k + 1, source="manual", title=f"Idea {pillar}", format="long_form_candidate",
                                pillar=pillar, status="selected"))
    session.add(LearningInsight(workspace_id=b, dimension="pillar", value="Strong", videos=5, median_ratio=2.0,
                                confidence="medium", statement="x"))
    session.add(LearningInsight(workspace_id=b, dimension="pillar", value="Weak", videos=2, median_ratio=3.0,
                                confidence="low", statement="low confidence is ignored"))
    session.commit()
    production.schedule_ideas(session, b)
    ideas = {i.pillar: i.planned_for for i in session.query(ContentIdea).filter_by(workspace_id=b)}
    assert ideas["Strong"] < ideas["Weak"]


def test_channel_without_public_videos_is_not_an_error(client, two_workspaces):
    from app.integrations.youtube_data import YouTubeApiError

    class NoPublic(OwnChannel):
        def playlist_video_ids(self, pl, n):          # what YouTube answers for a channel with only private uploads
            raise YouTubeApiError("YouTube /playlistItems failed: HTTP 404 playlistNotFound",
                                  details={"status": 404, "reason": "playlistNotFound"})
    _, b = two_workspaces
    set_youtube_data(NoPublic())
    r = client.post(f"/api/workspaces/{b}/learning/refresh")
    assert r.status_code == 200, r.text
    assert r.json()["refresh"]["videos"] == 0 and "chưa có video công khai" in r.json()["refresh"]["note"]
    run = client.post(f"/api/workspaces/{b}/audience/collect", json={"scope": "own"}).json()["run"]
    assert run["status"] == "succeeded" and run["comments"] == 0
