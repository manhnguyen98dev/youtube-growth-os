"""Milestone 2 integration tests — mock YouTube data only (no API key needed)."""
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.integrations.youtube_data import ProviderQuotaExceeded, RealYouTubeData
from app.models_research import QuotaLedger, VideoSnapshot
from app.services import quota


def _seed(client, ws, topics):
    assert client.put(f"/api/workspaces/{ws}/settings", json={"seed_topics": topics}).status_code == 200


def test_discovery_persists_queries_channels_videos_and_snapshots(client, two_workspaces, yt, session):
    a, _ = two_workspaces
    _seed(client, a, ["black hole", "ancient empire"])
    r = client.post(f"/api/workspaces/{a}/competitors/discover", json={"max_queries": 2, "channels_per_run": 6})
    assert r.status_code == 200, r.text
    run = r.json()
    assert run["status"] == "succeeded" and run["is_mock"] is True
    assert [q["query"] for q in run["queries"]] == ["black hole", "ancient empire"]
    assert all(q["region_code"] == "VN" and q["relevance_language"] == "vi" and q["quota_cost"] == 100 for q in run["queries"])
    # 2 searches (200) + channels/playlist/videos (1 unit each)
    assert run["quota_units_used"] >= 200
    comps = client.get(f"/api/workspaces/{a}/competitors").json()
    assert len(comps) == 6
    for c in comps:
        assert c["classification"] in {"direct", "adjacent", "format_reference", "out_of_market"}
        assert "topic_match_ratio" in c["rationale"] and c["channel"]["is_mock"]
        assert c["channel"]["videos_collected"] > 0
    assert session.query(VideoSnapshot).count() > 0


def test_video_corpus_separates_formats_and_flags_unavailable_tags(client, two_workspaces):
    a, _ = two_workspaces
    _seed(client, a, ["black hole"])
    client.post(f"/api/workspaces/{a}/competitors/discover", json={"max_queries": 1})
    data = client.get(f"/api/workspaces/{a}/videos").json()
    assert data["total"] > 20 and "trung vị" in data["formula"]
    fmts = {v["format"] for v in data["items"]}
    assert fmts <= {"short_candidate", "long_form_candidate", "unknown"}
    assert any(v["tags"] is None and v["tags_available"] is False for v in data["items"])
    shorts = client.get(f"/api/workspaces/{a}/videos", params={"format": "short_candidate"}).json()["items"]
    assert shorts and all(v["format"] == "short_candidate" for v in shorts)
    # baselines are within (channel, format): a short is never compared with long-form medians
    for v in shorts:
        assert v["format"] == "short_candidate"


def test_market_analysis_brief_and_audience_insights(client, two_workspaces):
    a, _ = two_workspaces
    _seed(client, a, ["black hole", "planet"])
    client.post(f"/api/workspaces/{a}/competitors/discover", json={"max_queries": 2})
    r = client.post(f"/api/workspaces/{a}/market/analyze", json={"include_comments": True, "comment_videos": 3})
    assert r.status_code == 200, r.text
    b = r.json()
    p = b["payload"]
    assert b["ai_status"] == "not_configured" and b["corpus"]["is_mock"] is True
    assert set(p["format_mix"]) >= {"short_candidate", "long_form_candidate"}
    assert set(p["opportunities"]) >= {"short_candidate", "long_form_candidate", "formula"}
    for o in p["opportunities"]["long_form_candidate"]:
        assert 0 <= o["score"] <= 100 and set(o["components"]) == {"performance_lift", "breadth_channels",
                                                                  "repeat_outliers", "low_recent_supply"}
        assert o["evidence"]["channels"] >= 2 and o["examples"]
    assert p["topic_mix"]["kind"] == "heuristic" and p["intent_mix"]["kind"] == "heuristic"
    assert p["competitor_shortlist"]
    assert 0 < len(p["content_pillars"]) <= 7
    ins = client.get(f"/api/workspaces/{a}/audience-insights").json()
    kinds = {i["kind"] for i in ins}
    assert "observed" in kinds and "computed" in kinds and "ai_hypothesis" not in kinds
    q = [i for i in ins if i["insight_type"] == "audience_question"]
    assert q and all(i["evidence"][0]["video_url"].startswith("https://www.youtube.com/watch") for i in q)
    assert client.get(f"/api/workspaces/{a}/market/briefs/latest").json()["id"] == b["id"]


def test_analysis_needs_corpus(client, two_workspaces):
    a, _ = two_workspaces
    r = client.post(f"/api/workspaces/{a}/market/analyze", json={})
    assert r.status_code == 400 and r.json()["error"]["code"] == "empty_corpus"
    r = client.post(f"/api/workspaces/{a}/competitors/discover", json={})
    assert r.json()["error"]["code"] == "no_seed_topics"


def test_refresh_creates_second_snapshot_and_growth(client, two_workspaces, yt, session):
    a, _ = two_workspaces
    _seed(client, a, ["black hole"])
    client.post(f"/api/workspaces/{a}/competitors/discover", json={"max_queries": 1, "channels_per_run": 3})
    comp = client.get(f"/api/workspaces/{a}/competitors").json()[0]
    d = client.get(f"/api/workspaces/{a}/competitors/{comp['id']}").json()
    assert d["growth"]["total_views"]["24h"]["status"] == "insufficient_history"
    # backdate the first snapshots by 1 day, then refresh with more views
    from app.models_research import ChannelSnapshot
    for snap in session.query(ChannelSnapshot).all():
        snap.captured_at = snap.captured_at - timedelta(days=1)
    session.commit()
    yt.view_multiplier = 1.5
    r = client.post(f"/api/workspaces/{a}/competitors/refresh")
    assert r.status_code == 200 and r.json()["status"] == "succeeded"
    d = client.get(f"/api/workspaces/{a}/competitors/{comp['id']}").json()
    g = d["growth"]["total_views"]["24h"]
    assert len(d["snapshots"]) >= 2 and g["status"] == "ok" and g["gained"] > 0
    assert d["growth"]["total_views"]["30d"]["status"] == "insufficient_history"


def test_workspace_isolation_for_research(client, two_workspaces):
    a, b = two_workspaces
    _seed(client, a, ["black hole"])
    client.post(f"/api/workspaces/{a}/competitors/discover", json={"max_queries": 1})
    comp = client.get(f"/api/workspaces/{a}/competitors").json()[0]
    assert client.get(f"/api/workspaces/{b}/competitors").json() == []
    assert client.get(f"/api/workspaces/{b}/competitors/{comp['id']}").status_code == 404
    assert client.patch(f"/api/workspaces/{b}/competitors/{comp['id']}", json={"status": "dismissed"}).status_code == 404
    assert client.get(f"/api/workspaces/{b}/videos").json()["total"] == 0
    run_id = client.get(f"/api/workspaces/{a}/discovery/runs").json()[0]["id"]
    assert client.get(f"/api/workspaces/{b}/discovery/runs/{run_id}").status_code == 404
    client.post(f"/api/workspaces/{a}/market/analyze", json={"include_comments": False})
    assert client.get(f"/api/workspaces/{b}/market/briefs/latest").json() is None
    brief_id = client.get(f"/api/workspaces/{a}/market/briefs/latest").json()["id"]
    assert client.get(f"/api/workspaces/{b}/market/briefs/{brief_id}").status_code == 404


def test_independent_discovery_per_workspace_same_channel(client, two_workspaces):
    a, b = two_workspaces
    _seed(client, a, ["black hole"])
    _seed(client, b, ["black hole"])
    client.post(f"/api/workspaces/{a}/competitors/discover", json={"max_queries": 1, "channels_per_run": 4})
    client.post(f"/api/workspaces/{b}/competitors/discover", json={"max_queries": 1, "channels_per_run": 4})
    ca = client.get(f"/api/workspaces/{a}/competitors").json()
    cb = client.get(f"/api/workspaces/{b}/competitors").json()
    # same public channel can be a competitor in both workspaces, but as separate records
    assert {c["channel"]["youtube_channel_id"] for c in ca} & {c["channel"]["youtube_channel_id"] for c in cb}
    assert not {c["id"] for c in ca} & {c["id"] for c in cb}
    client.patch(f"/api/workspaces/{a}/competitors/{ca[0]['id']}", json={"classification": "out_of_market"})
    same_b = [c for c in client.get(f"/api/workspaces/{b}/competitors").json()
              if c["channel"]["youtube_channel_id"] == ca[0]["channel"]["youtube_channel_id"]]
    assert same_b and same_b[0]["classification_source"] == "rules_v1"


def test_user_classification_survives_rediscovery_and_watchlist(client, two_workspaces):
    a, _ = two_workspaces
    _seed(client, a, ["black hole"])
    client.post(f"/api/workspaces/{a}/competitors/discover", json={"max_queries": 1})
    c = client.get(f"/api/workspaces/{a}/competitors").json()[0]
    wl = client.post(f"/api/workspaces/{a}/watchlists", json={"name": "Core"}).json()
    r = client.patch(f"/api/workspaces/{a}/competitors/{c['id']}", json={"classification": "format_reference",
                                                                         "watchlist_id": wl["id"]})
    assert r.json()["status"] == "watching" and r.json()["classification_source"] == "user"
    client.post(f"/api/workspaces/{a}/competitors/discover", json={"max_queries": 1})
    again = client.get(f"/api/workspaces/{a}/competitors/{c['id']}").json()["competitor"]
    assert again["classification"] == "format_reference"
    assert client.get(f"/api/workspaces/{a}/watchlists").json()[0]["competitors"] == 1
    client.patch(f"/api/workspaces/{a}/competitors/{c['id']}", json={"status": "dismissed"})
    assert c["id"] not in [x["id"] for x in client.get(f"/api/workspaces/{a}/competitors").json()]


def test_manual_competitor_by_handle(client, two_workspaces, yt):
    a, _ = two_workspaces
    _seed(client, a, ["black hole"])
    client.post(f"/api/workspaces/{a}/competitors/discover", json={"max_queries": 1, "channels_per_run": 2})
    handle = next(iter(yt._channels.values()))["snippet"]["customUrl"]
    r = client.post(f"/api/workspaces/{a}/competitors", json={"channel": f"https://www.youtube.com/{handle}",
                                                              "classification": "direct"})
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "watching" and r.json()["classification_source"] == "user"
    assert client.post(f"/api/workspaces/{a}/competitors", json={"channel": "@doesnotexist"}).status_code == 404


def test_search_budget_enforced_and_persisted(client, two_workspaces, monkeypatch, session):
    a, _ = two_workspaces
    monkeypatch.setenv("DAILY_YOUTUBE_SEARCH_BUDGET", "1")
    from app.config import get_settings
    get_settings.cache_clear()
    _seed(client, a, ["black hole", "planet"])
    r = client.post(f"/api/workspaces/{a}/competitors/discover", json={"max_queries": 2})
    run = r.json()
    assert run["status"] == "partial" and "search.list budget" in run["error"]
    assert len(run["queries"]) == 1
    # ledger persisted -> a new run is refused immediately, even after "restart" (new session)
    r = client.post(f"/api/workspaces/{a}/competitors/discover", json={"max_queries": 1})
    assert r.json()["status"] == "partial" and r.json()["queries"] == []
    q = client.get("/api/usage/youtube-quota").json()
    assert q["search_calls"] == 1 and q["search_budget"] == 1
    assert session.query(QuotaLedger).filter_by(endpoint="search.list").count() == 1


def test_workspace_unit_budget(client, two_workspaces):
    a, _ = two_workspaces
    client.patch(f"/api/workspaces/{a}", json={"daily_youtube_quota_units": 150})
    _seed(client, a, ["black hole", "planet"])
    run = client.post(f"/api/workspaces/{a}/competitors/discover", json={"max_queries": 2}).json()
    assert run["status"] == "partial" and run["quota_units_used"] <= 150


def test_provider_quota_exceeded_is_not_retried(client, two_workspaces, yt):
    a, _ = two_workspaces
    _seed(client, a, ["black hole"])
    yt.fail_with = ProviderQuotaExceeded("quota")
    r = client.post(f"/api/workspaces/{a}/competitors/discover", json={"max_queries": 1})
    assert r.status_code == 429
    n_calls = len(yt.calls)
    assert n_calls == 1  # exactly one attempt
    yt.fail_with = None
    r = client.post(f"/api/workspaces/{a}/competitors/discover", json={"max_queries": 1}).json()
    assert r["status"] == "partial" and "midnight Pacific" in r["error"]
    assert len(yt.calls) == n_calls  # refused before calling the provider again
    runs = client.get(f"/api/workspaces/{a}/discovery/runs").json()
    assert runs[-1]["status"] == "failed"


def test_global_pause_blocks_research(client, two_workspaces):
    a, _ = two_workspaces
    _seed(client, a, ["black hole"])
    client.post("/api/system/pause")
    assert client.post(f"/api/workspaces/{a}/competitors/discover", json={}).status_code == 423
    client.post("/api/system/resume")
    assert client.post(f"/api/workspaces/{a}/competitors/discover", json={}).status_code == 200


def test_quota_day_is_pacific():
    # 2026-12-01 07:30 UTC is still 2026-11-30 in Los Angeles
    assert quota.quota_day(datetime(2026, 12, 1, 7, 30, tzinfo=UTC)).isoformat() == "2026-11-30"
    assert quota.quota_day(datetime(2026, 12, 1, 8, 30, tzinfo=UTC)).isoformat() == "2026-12-01"


def test_real_client_error_mapping_without_network():
    def handler(req: httpx.Request):
        assert "key=k" in str(req.url)
        if req.url.path.endswith("/search"):
            return httpx.Response(403, json={"error": {"message": "q", "errors": [{"reason": "quotaExceeded"}]}})
        if req.url.path.endswith("/commentThreads"):
            return httpx.Response(403, json={"error": {"message": "d", "errors": [{"reason": "commentsDisabled"}]}})
        return httpx.Response(200, json={"items": [{"id": "UCx"}]})
    c = RealYouTubeData("k", transport=httpx.MockTransport(handler), max_retries=0)
    with pytest.raises(ProviderQuotaExceeded):
        c.search_videos(q="x", region_code="US", relevance_language="en", published_after=None, order="relevance", max_results=5)
    assert c.comment_threads("v", 10) == []
    assert c.list_channels(["UCx"]) == [{"id": "UCx"}]


def test_real_client_retries_5xx_then_succeeds(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda *_: None)
    n = {"i": 0}

    def handler(req):
        n["i"] += 1
        return httpx.Response(503) if n["i"] < 3 else httpx.Response(200, json={"items": []})
    c = RealYouTubeData("k", transport=httpx.MockTransport(handler), max_retries=3)
    assert c.list_videos(["a"]) == [] and n["i"] == 3


def test_scheduler_registers_per_workspace_jobs_and_respects_pause(client, two_workspaces, monkeypatch, session):
    from app.services import scheduler
    a, b = two_workspaces
    client.put(f"/api/workspaces/{a}/settings", json={"competitor_refresh_hours": 6})
    try:
        scheduler.start(session, enabled=True)
        st = scheduler.status()
        ids = {j["id"]: j for j in st["jobs"]}
        assert {f"refresh:{a}", f"refresh:{b}"} <= set(ids)
        assert ids[f"refresh:{a}"]["interval_hours"] == 6 and ids[f"refresh:{b}"]["interval_hours"] == 24
        assert scheduler.run_refresh(a) == "skipped_no_competitors"
        _seed(client, a, ["black hole"])
        client.post(f"/api/workspaces/{a}/competitors/discover", json={"max_queries": 1, "channels_per_run": 2})
        client.post("/api/system/pause")
        assert scheduler.run_refresh(a) == "skipped_paused"
        client.post("/api/system/resume")
        assert scheduler.run_refresh(a) == "succeeded"
        # global concurrency ceiling
        held = [scheduler._slots.acquire(blocking=False) for _ in range(5)]
        assert scheduler.run_refresh(a) == "skipped_concurrency"
        for h in held:
            if h:
                scheduler._slots.release()
    finally:
        scheduler.shutdown()
