"""Milestone 3 — Keyword Lab (mock YouTube + mock vidIQ only)."""
import pytest

from app.integrations import vidiq as vq
from app.models_keywords import KeywordSearchResult
from app.services.keywords import classify_result


@pytest.fixture()
def vidiq_mock():
    from app.api.keyword_routes import set_vidiq
    set_vidiq(vq.MockVidiq())
    yield
    set_vidiq(None)


def _prepare(client, ws, topics=("black hole", "planet")):
    client.put(f"/api/workspaces/{ws}/settings", json={"seed_topics": list(topics)})
    assert client.post(f"/api/workspaces/{ws}/competitors/discover", json={"max_queries": len(topics)}).status_code == 200
    assert client.post(f"/api/workspaces/{ws}/market/analyze", json={"include_comments": True}).status_code == 200


class FixedSearch:
    """YouTube data source whose search returns a fixed list of results (for exact score checks)."""
    is_mock = True

    def __init__(self, titles):
        self.titles = titles
        self.calls = 0

    def search_videos(self, **kw):
        self.calls += 1
        return [{"id": {"videoId": f"v{i:03d}"}, "snippet": {"title": t, "description": "", "channelTitle": "C"}}
                for i, t in enumerate(self.titles)]

    def list_videos(self, ids):  # full descriptions (hashtags live there)
        return [{"id": i, "snippet": {"description": "#fromfull" if i == "v000" else ""}} for i in ids]


def _swap_source(src):
    from app.integrations.youtube_data import set_youtube_data
    set_youtube_data(src)


def test_generate_candidates_from_evidence(client, two_workspaces):
    a, _ = two_workspaces
    _prepare(client, a)
    r = client.post(f"/api/workspaces/{a}/keywords/generate")
    assert r.status_code == 200, r.text
    assert r.json()["created"] > 0
    items = client.get(f"/api/workspaces/{a}/keywords").json()["items"]
    kinds = {i["kind"] for i in items}
    assert "keyword" in kinds and "hashtag" in kinds
    for i in items:
        assert i["sources"] and i["youtube_relevance"] is None and i["status"] == "candidate"
    assert any(s["type"] == "breakout_hashtag" for i in items for s in i["sources"])
    # idempotent: regenerating does not duplicate
    total = len(items)
    client.post(f"/api/workspaces/{a}/keywords/generate")
    assert len(client.get(f"/api/workspaces/{a}/keywords").json()["items"]) == total


def test_generate_needs_brief(client, two_workspaces):
    a, _ = two_workspaces
    assert client.post(f"/api/workspaces/{a}/keywords/generate").json()["error"]["code"] == "no_brief"


def test_manual_keyword_normalization_dedupes(client, two_workspaces):
    a, _ = two_workspaces
    k1 = client.post(f"/api/workspaces/{a}/keywords", json={"phrase": "Black  Hole!"}).json()
    k2 = client.post(f"/api/workspaces/{a}/keywords", json={"phrase": "black hole"}).json()
    assert k1["id"] == k2["id"] and k1["normalized"] == "black hole"
    assert set(k2["variants"]) == {"Black  Hole!", "black hole"}
    h = client.post(f"/api/workspaces/{a}/keywords", json={"phrase": "#Black Hole"}).json()
    assert h["kind"] == "hashtag" and h["normalized"] == "blackhole"


@pytest.mark.parametrize("same,expected_score,passed", [(6, 6.0, True), (5, 5.0, False), (10, 10.0, True), (0, 0.0, False)])
def test_relevance_score_formula_and_threshold(client, two_workspaces, same, expected_score, passed):
    a, _ = two_workspaces
    k = client.post(f"/api/workspaces/{a}/keywords", json={"phrase": "black hole"}).json()
    titles = [f"Inside a black hole {i}" for i in range(same)] + [f"Cooking pasta {i}" for i in range(10 - same)]
    _swap_source(FixedSearch(titles))
    r = client.post(f"/api/workspaces/{a}/keywords/validate", json={"candidate_ids": [k["id"]]}).json()
    assert r["audited"] == 1 and r["quota_units_used"] == 101
    item = client.get(f"/api/workspaces/{a}/keywords").json()["items"][0]
    rel = item["youtube_relevance"]
    assert rel["score"] == expected_score and rel["passed"] is passed and rel["inspected"] == 10
    assert rel["provisional"] is False and item["status"] == ("passed" if passed else "failed")
    audit = client.get(f"/api/workspaces/{a}/keywords/{k['id']}/search-audits").json()[0]
    assert len(audit["results"]) == 10 and [x["rank"] for x in audit["results"]] == list(range(1, 11))
    assert all(x["url"].startswith("https://www.youtube.com/watch?v=") and x["reason"] for x in audit["results"])
    assert audit["region_code"] == "VN" and audit["relevance_language"] == "vi" and audit["personalized"] is False
    passed_only = client.get(f"/api/workspaces/{a}/keywords", params={"passed_only": True}).json()["items"]
    assert len(passed_only) == (1 if passed else 0)


def test_related_results_do_not_count_as_same_topic(client, two_workspaces):
    a, _ = two_workspaces
    k = client.post(f"/api/workspaces/{a}/keywords", json={"phrase": "black hole"}).json()
    client.patch(f"/api/workspaces/{a}", json={"language": "en"})
    titles = ["Black hole explained"] * 3 + ["Holes in black jeans"] * 2 + ["Space facts"] * 5
    src = FixedSearch(titles)
    _swap_source(src)
    client.post(f"/api/workspaces/{a}/keywords/validate", json={"candidate_ids": [k["id"]]})
    rel = client.get(f"/api/workspaces/{a}/keywords").json()["items"][0]["youtube_relevance"]
    # "Holes in black jeans" contains both words (en, any order) -> classified same_topic by rules? No: 'hole' != 'holes'
    assert rel["same_topic"] == 3 and rel["score"] == 3.0
    assert rel["related_topic"] + rel["not_relevant"] == 7


def test_fewer_than_ten_results_is_provisional_not_extrapolated(client, two_workspaces):
    a, _ = two_workspaces
    k = client.post(f"/api/workspaces/{a}/keywords", json={"phrase": "black hole"}).json()
    _swap_source(FixedSearch(["black hole"] * 6))  # 6/6 relevant, but only 6 results
    client.post(f"/api/workspaces/{a}/keywords/validate", json={"candidate_ids": [k["id"]]})
    item = client.get(f"/api/workspaces/{a}/keywords").json()["items"][0]
    rel = item["youtube_relevance"]
    assert rel["inspected"] == 6 and rel["score"] == 6.0  # 6/10*10, NOT 6/6*10
    assert rel["provisional"] is True and item["status"] == "provisional"


def test_threshold_is_configurable(client, two_workspaces):
    a, _ = two_workspaces
    client.put(f"/api/workspaces/{a}/settings", json={"keyword_relevance_threshold": 7})
    k = client.post(f"/api/workspaces/{a}/keywords", json={"phrase": "black hole"}).json()
    _swap_source(FixedSearch(["black hole"] * 7 + ["x"] * 3))
    r = client.post(f"/api/workspaces/{a}/keywords/validate", json={"candidate_ids": [k["id"]]}).json()
    assert r["threshold"] == 7 and r["passed"] == 0  # 7 is not > 7


def test_history_is_kept_on_revalidation(client, two_workspaces, session):
    a, _ = two_workspaces
    k = client.post(f"/api/workspaces/{a}/keywords", json={"phrase": "black hole"}).json()
    _swap_source(FixedSearch(["black hole"] * 10))
    client.post(f"/api/workspaces/{a}/keywords/validate", json={"candidate_ids": [k["id"]]})
    _swap_source(FixedSearch(["black hole"] * 2 + ["x"] * 8))
    client.post(f"/api/workspaces/{a}/keywords/validate", json={"candidate_ids": [k["id"]]})
    audits = client.get(f"/api/workspaces/{a}/keywords/{k['id']}/search-audits").json()
    assert [x["score"] for x in audits] == [2.0, 10.0]
    assert session.query(KeywordSearchResult).count() == 20


def test_vidiq_only_after_pass_and_missing_metrics_stay_missing(client, two_workspaces, vidiq_mock):
    a, _ = two_workspaces
    k = client.post(f"/api/workspaces/{a}/keywords", json={"phrase": "black hole"}).json()
    r = client.post(f"/api/workspaces/{a}/keywords/{k['id']}/vidiq-rescore")
    assert r.status_code == 409 and r.json()["error"]["code"] == "relevance_not_passed"
    _swap_source(FixedSearch(["black hole"] * 9 + ["x"]))
    client.post(f"/api/workspaces/{a}/keywords/validate", json={"candidate_ids": [k["id"]]})
    item = client.post(f"/api/workspaces/{a}/keywords/{k['id']}/vidiq-rescore").json()
    v = item["vidiq"]
    assert v["source"] == "mock" and v["is_mock"]
    if v["status"] == "ok":
        assert set(v["metrics"]) == {"search_volume", "competition"}
        assert "overall_score" in v["unavailable_fields"] and "overall_score" not in v["metrics"]
    # YouTube relevance and vidIQ stay separate
    assert item["youtube_relevance"]["score"] == 9.0
    comps = item["ranking"]["components"]
    assert comps["youtube_relevance"] == 36.0


def test_vidiq_not_found_is_unavailable_not_zero(client, two_workspaces, vidiq_mock):
    a, _ = two_workspaces
    # find a phrase the mock does not know (hash % 5 == 0)
    phrase = next(p for p in (f"topic {i}" for i in range(200)) if sum(map(ord, vq.normalize_keyword(p))) % 5 == 0)
    k = client.post(f"/api/workspaces/{a}/keywords", json={"phrase": phrase}).json()
    _swap_source(FixedSearch([phrase] * 10))
    client.post(f"/api/workspaces/{a}/keywords/validate", json={"candidate_ids": [k["id"]]})
    item = client.post(f"/api/workspaces/{a}/keywords/{k['id']}/vidiq-rescore").json()
    assert item["vidiq"]["status"] == "not_found" and item["vidiq"]["metrics"] == {}
    assert item["ranking"]["components"]["vidiq_demand"] is None
    assert item["ranking"]["coverage_pct"] < 100


def test_vidiq_without_connection_is_unavailable(client, two_workspaces):
    a, _ = two_workspaces
    k = client.post(f"/api/workspaces/{a}/keywords", json={"phrase": "black hole"}).json()
    _swap_source(FixedSearch(["black hole"] * 10))
    client.post(f"/api/workspaces/{a}/keywords/validate", json={"candidate_ids": [k["id"]]})
    item = client.post(f"/api/workspaces/{a}/keywords/{k['id']}/vidiq-rescore").json()
    assert item["vidiq"]["status"] == "unavailable" and item["vidiq"]["metrics"] == {}
    st = client.get("/api/integrations/vidiq/status").json()
    assert st["direct_api"] == "not_connected" and st["export_import"] == "available"


def test_vidiq_export_import_reads_only_present_columns(client, two_workspaces):
    a, _ = two_workspaces
    k = client.post(f"/api/workspaces/{a}/keywords", json={"phrase": "Black Hole"}).json()
    csv = "Keyword,Search Volume,Competition\nblack hole,\"12,400\",37\nwormhole,1.2K,\n"
    r = client.post(f"/api/workspaces/{a}/vidiq/import", json={"csv": csv, "geography": "Global"}).json()
    assert r["rows"] == 2 and r["matched_candidates"] == 1
    assert set(r["fields_present"]) == {"search_volume", "competition"} and "overall_score" in r["fields_missing"]
    item = client.get(f"/api/workspaces/{a}/keywords").json()["items"][0]
    assert item["vidiq"]["metrics"] == {"search_volume": 12400, "competition": 37}
    assert item["vidiq"]["source"] == "vidiq_export" and item["vidiq"]["geography"] == "Global"
    w = client.post(f"/api/workspaces/{a}/keywords", json={"phrase": "wormhole"}).json()
    assert w["vidiq"]["metrics"] == {"search_volume": 1200}  # empty competition cell stays missing
    bad = client.post(f"/api/workspaces/{a}/vidiq/import", json={"csv": "foo,bar\n1,2"})
    assert bad.json()["error"]["code"] == "invalid_vidiq_export"
    assert k["id"]


def test_keyword_isolation(client, two_workspaces):
    a, b = two_workspaces
    k = client.post(f"/api/workspaces/{a}/keywords", json={"phrase": "black hole"}).json()
    assert client.get(f"/api/workspaces/{b}/keywords").json()["items"] == []
    assert client.get(f"/api/workspaces/{b}/keywords/{k['id']}/search-audits").status_code == 404
    assert client.post(f"/api/workspaces/{b}/keywords/validate", json={"candidate_ids": [k["id"]]}).status_code == 404
    assert client.patch(f"/api/workspaces/{b}/keywords/{k['id']}", json={"status": "archived"}).status_code == 404


def test_validation_respects_search_budget(client, two_workspaces, monkeypatch):
    a, _ = two_workspaces
    monkeypatch.setenv("DAILY_YOUTUBE_SEARCH_BUDGET", "2")
    from app.config import get_settings
    get_settings.cache_clear()
    ids = [client.post(f"/api/workspaces/{a}/keywords", json={"phrase": p}).json()["id"] for p in ("aa bb", "cc dd", "ee ff")]
    _swap_source(FixedSearch(["aa bb"] * 10))
    r = client.post(f"/api/workspaces/{a}/keywords/validate", json={"candidate_ids": ids}).json()
    assert r["audited"] == 2 and "budget" in r["error"]


def test_end_to_end_with_mock_corpus(client, two_workspaces, vidiq_mock):
    a, _ = two_workspaces
    _prepare(client, a)
    client.post(f"/api/workspaces/{a}/keywords/generate")
    r = client.post(f"/api/workspaces/{a}/keywords/validate", json={"limit": 4}).json()
    assert r["audited"] == 4
    items = [i for i in client.get(f"/api/workspaces/{a}/keywords").json()["items"] if i["youtube_relevance"]]
    assert len(items) == 4 and all(i["ranking"]["components"]["youtube_relevance"] is not None for i in items)


# ---------------------------------------------------------------- classifier unit tests
def test_classifier_rules():
    assert classify_result("keyword", "black hole", "What is a Black Hole?", "", "en")[0] == "same_topic"
    assert classify_result("keyword", "black hole", "Hole found in black box", "", "en")[0] == "same_topic"  # all words
    assert classify_result("keyword", "black hole", "The black cat", "", "en")[0] == "related_topic"
    assert classify_result("keyword", "black hole", "Galaxies", "a black hole video", "en")[0] == "related_topic"
    assert classify_result("keyword", "black hole", "Pasta", "", "en")[0] == "not_relevant"
    assert classify_result("keyword", "black hole", "", "", "en")[0] == "uncertain"
    assert classify_result("keyword", "hố đen", "Bên trong Hố Đen có gì?", "", "vi")[0] == "same_topic"
    assert classify_result("keyword", "hố đen", "Ho den la gi", "", "vi")[0] == "related_topic"  # no-diacritic match
    assert classify_result("keyword", "lỗ đen vũ trụ", "Lỗ đen nuốt sao", "", "vi")[0] == "related_topic"
    assert classify_result("hashtag", "vutru", "Khám phá #VuTru", "", "vi")[0] == "same_topic"
    assert classify_result("hashtag", "vutru", "Lịch sử Việt Nam", "", "vi")[0] == "not_relevant"
    assert classify_result("hashtag", "vutru", "Hello", "#vutru #space", "vi")[0] == "same_topic"


def test_vidiq_export_parser_numbers():
    rows = vq.parse_export("keyword\tvolume\toverall\nA b\t2.5M\t\n")
    assert rows == {"a b": {"search_volume": 2500000}}


def test_hashtag_found_only_in_full_description(client, two_workspaces):
    a, _ = two_workspaces
    k = client.post(f"/api/workspaces/{a}/keywords", json={"phrase": "#fromfull"}).json()
    _swap_source(FixedSearch(["unrelated title"] * 10))
    client.post(f"/api/workspaces/{a}/keywords/validate", json={"candidate_ids": [k["id"]]})
    audit = client.get(f"/api/workspaces/{a}/keywords/{k['id']}/search-audits").json()[0]
    assert audit["results"][0]["classification"] == "same_topic" and audit["same_topic"] == 1
    assert audit["quota_cost"] == 101


def test_vietnamese_hashtag_matches_title_with_diacritics():
    assert classify_result("hashtag", "vutru", "Bí ẩn Vũ Trụ", "", "vi")[0] == "same_topic"
