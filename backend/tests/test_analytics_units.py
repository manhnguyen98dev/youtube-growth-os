from datetime import UTC, datetime, timedelta

import pytest

from app.services import analytics as an

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize("raw,expected", [
    ("PT1H2M3S", 3723), ("PT45S", 45), ("PT10M", 600), ("P1DT1S", 86401), ("PT0S", 0), ("P0D", 0),
    ("PT1.5S", 2), ("", None), (None, None), ("garbage", None), ("PT", None), ("P", None),
])
def test_iso8601_duration(raw, expected):
    assert an.parse_iso8601_duration(raw) == expected


def test_channel_age_boundaries_and_unknown():
    assert an.channel_age(NOW - timedelta(days=90), NOW).is_new is True
    assert an.channel_age(NOW - timedelta(days=91), NOW).is_new is False
    unknown = an.channel_age(None, NOW)
    assert unknown.is_new is None and unknown.status == "unknown"
    assert an.channel_age(datetime(2026, 1, 1), NOW).status == "unknown"  # naive -> never silently qualified
    assert an.channel_age(NOW + timedelta(days=1), NOW).status == "unknown"


def test_channel_age_uses_utc_across_timezones():
    from zoneinfo import ZoneInfo
    created = datetime(2026, 9, 1, 23, 30, tzinfo=ZoneInfo("America/Los_Angeles"))  # = 2026-09-02 06:30 UTC
    assert an.channel_age(created, NOW).days == (NOW - created.astimezone(UTC)).days


def test_format_classifier_never_overstates():
    assert an.classify_format(30, "x #shorts", "").candidate == "short_candidate"
    assert an.classify_format(30, "x #shorts", "").confidence == "medium"
    assert an.classify_format(45, "plain", "").confidence == "low"
    assert an.classify_format(150, "plain", "").candidate == "unknown"     # 61–180s overlap, no signal
    assert an.classify_format(150, "#Shorts", "").candidate == "short_candidate"
    assert an.classify_format(181, "#shorts", "").candidate == "long_form_candidate"
    assert an.classify_format(None, "", "").candidate == "unknown"
    assert an.classify_format(600, "", "", "live").candidate == "unknown"
    assert "high" not in {an.classify_format(d, "#shorts", "").confidence for d in range(1, 181)}


def test_growth_requires_two_observations():
    g = an.growth_windows([(NOW, 100)], NOW)
    assert all(v["status"] == "insufficient_history" for v in g.values())
    g = an.growth_windows([(NOW - timedelta(hours=24), 100), (NOW, 340)], NOW)
    assert g["24h"]["status"] == "ok" and g["24h"]["gained"] == 240 and g["24h"]["per_day"] == 240
    assert g["24h"]["pct"] == 240.0
    assert g["7d"]["status"] == "insufficient_history"  # 24h of history can't produce a 7-day rate


def test_growth_ignores_hidden_values_and_zero_denominator():
    g = an.growth_windows([(NOW - timedelta(days=8), None), (NOW - timedelta(days=1), 0), (NOW, 50)], NOW)
    assert g["24h"]["pct"] is None and g["24h"]["gained"] == 50
    assert g["7d"]["status"] == "insufficient_history"


def test_acceleration():
    pts = [(NOW - timedelta(days=2), 0), (NOW - timedelta(days=1), 100), (NOW, 400)]
    a = an.acceleration(pts)
    assert a["previous_per_day"] == 100 and a["recent_per_day"] == 300 and a["ratio"] == 3.0
    assert an.acceleration(pts[:2])["status"] == "insufficient_history"


def _vids(channel, n, views, fmt="long_form_candidate", age_days=10):
    return [an.VideoPerf(f"{channel}{fmt[0]}{i}", channel, fmt, views, NOW - timedelta(days=age_days), 10_000) for i in range(n)]


def test_outliers_use_same_format_channel_baseline():
    vids = _vids("A", 6, 1000) + [an.VideoPerf("A-hit", "A", "long_form_candidate", 10_000, NOW - timedelta(days=10), 10_000)]
    vids += _vids("A", 6, 50_000, fmt="short_candidate")  # shorts must not pollute the long-form baseline
    m = an.outlier_metrics(vids, NOW)
    assert m["A-hit"]["ratio_vs_channel_median"] == 10.0 and m["A-hit"]["is_outlier"]
    assert m["A-hit"]["baseline_n"] == 6
    assert m["A-hit"]["views_per_subscriber"] == 1.0
    assert not m["Al0"]["is_outlier"]


def test_outliers_need_baseline():
    m = an.outlier_metrics(_vids("B", 3, 1000), NOW)
    assert all(v["confidence"] == "insufficient_baseline" and v["ratio_vs_channel_median"] is None for v in m.values())


def test_title_templates():
    assert an.classify_title("Why is the sky blue?") == "how_it_works"
    assert an.classify_title("Top 10 facts about Mars") == "list"
    assert an.classify_title("iPhone vs Android") == "comparison"
    assert an.classify_title("Cách học tiếng Anh nhanh") == "how_to"
    assert an.classify_title("Is Pluto a planet?") == "question"
    assert an.classify_title("The secret of the pyramids...") == "curiosity_gap"
    assert an.classify_title("A day in Hanoi") == "statement"


def test_hashtags():
    assert an.extract_hashtags("Hello #Shorts #KhoaHọc", "more #shorts #123 a#b") == ["shorts", "khoahọc"]


def test_rank_terms_prefers_outliers_over_frequency():
    items = []
    # "common" appears 20 times on weak videos in 4 channels
    for i in range(20):
        items.append((f"w{i}", f"c{i % 4}", ["common"], 0.8))
    # "black hole" appears only 4 times but on outliers across 3 channels
    for i in range(4):
        items.append((f"o{i}", f"c{i % 3}", ["black hole"], 6.0))
    # single-channel term is filtered out (not a repeatable cross-channel pattern)
    items.append(("x", "c9", ["solo"], 50.0))
    ranked = an.rank_terms(items)
    terms = [t.term for t in ranked]
    assert terms[0] == "black hole" and "common" in terms and "solo" not in terms
    top = ranked[0]
    assert top.channels == 3 and top.outlier_videos == 4 and top.median_ratio == 6.0


def test_title_terms_bigrams_and_stopwords():
    t = an.title_terms("The Mystery of Black Holes #shorts")
    assert "mystery" in t and "black holes" in t and "the" not in t and "shorts" not in t


def test_concentration():
    assert an.concentration_label(an.herfindahl([100, 0, 0])) == "concentrated"
    assert an.concentration_label(an.herfindahl([1] * 20)) == "fragmented"
    assert an.herfindahl([]) is None


def test_language_guess_and_questions():
    assert an.guess_language(["Tại sao bầu trời có màu xanh? Khám phá vũ trụ cùng chúng tôi"]) == "vi"
    assert an.guess_language(["Why the sky is blue and other questions"]) == "en"
    assert an.is_audience_question("Can you make a video about Mars next?")
    assert an.is_audience_question("Tại sao lỗ đen lại hút ánh sáng vậy ạ")
    assert not an.is_audience_question("First")


def test_vietnamese_terms_use_syllable_ngrams():
    t = an.title_terms("Điều Gì Xảy Ra Nếu Mặt Trời Biến Mất?", "vi")
    assert "mặt trời" in t and "biến mất" in t
    assert "mặt" not in t and "trời" not in t  # single syllables are meaningless in Vietnamese
    assert not any(x.split()[0] in an.VI_STOP_SYLLABLES for x in t)


def test_rank_terms_min_videos():
    items = [("a", "c1", ["x"], 9.0), ("b", "c2", ["x"], 9.0)]
    assert an.rank_terms(items, min_videos=3) == []


def test_keyword_worthiness_filters_generic_terms():
    assert not an.is_keyword_worthy("over", "en") and not an.is_keyword_worthy("hours", "en")
    assert an.is_keyword_worthy("black hole", "en") and an.is_keyword_worthy("pyramids", "en")
    assert an.is_keyword_worthy("hố đen", "vi") and not an.is_keyword_worthy("mãi mãi", "vi")
    assert not an.is_keyword_worthy("vũ trụ hoàn", "vi")  # Vietnamese trigrams are often fragments
