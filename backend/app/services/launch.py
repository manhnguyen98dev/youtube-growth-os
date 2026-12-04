"""Milestone 4 — Channel Launch Studio (spec §24, §25.1).

Builds a channel launch plan *only* from evidence already collected in M2/M3:
latest market brief (pillars, opportunities, outliers, title templates), keyword validation results
and observed audience questions. No AI is configured, so every text is a deterministic template filled
with evidence (method = deterministic_v1, ai_status = not_configured) and is marked as a draft the user
edits. Nothing here creates a channel, registers a name or changes YouTube settings.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.errors import AppError, ValidationFailed
from app.models import WorkspaceSetting, WorkspaceStatus
from app.models_keywords import KeywordCandidate
from app.models_launch import ChannelPlan, ContentIdea, LaunchChecklistItem
from app.models_research import AudienceInsight, Competitor, MarketBrief
from app.services import analytics as an
from app.services import keywords as kw
from app.services import research
from app.services.scope import get_scoped, get_workspace

IDEA_TOTAL = 30
SHORT, LONG = "short_candidate", "long_form_candidate"
DESC_LIMIT = 1000          # YouTube channel description limit (characters)
KEYWORDS_LIMIT = 500       # YouTube channel keywords field limit (characters)

DISCLAIMER_VI = ("Bản nháp dựng theo quy tắc từ dữ liệu đã thu thập (chưa dùng AI). Từ khoá kênh KHÔNG tự quyết định "
                 "cách YouTube phân loại hay đề xuất kênh; định vị kênh được củng cố bởi chủ đề video nhất quán, tiêu đề, "
                 "mô tả, mức độ hài lòng và hành vi của người xem. Bạn giữ toàn quyền tạo kênh, đặt tên, thương hiệu và cài đặt.")
DISCLAIMER_EN = ("Rule-based draft built from collected evidence (no AI yet). Channel keywords do NOT by themselves decide how "
                 "YouTube classifies or recommends a channel; positioning is reinforced by consistent topics, titles, "
                 "descriptions, viewer satisfaction and audience behaviour. You keep full control of channel creation, "
                 "naming, branding and settings.")


def _now() -> datetime:
    return datetime.now(UTC)


def _is_vi(lang: str | None) -> bool:
    return (lang or "").split("-")[0].lower() == "vi"


def _cap(s: str) -> str:
    return " ".join(w[:1].upper() + w[1:] for w in s.split())


_MUSIC_WORDS = ("nhạc", "music", "lofi", "lo-fi", "chill", "ballad", "bolero", "playlist", "piano", "acoustic", "beat",
                "remix", "bài hát", "song", "jazz", "edm", "rap", "indie", "ambient", "sleep music", "nhạc không lời")


def is_music(seeds: list[str]) -> bool:
    """Music/playlist niches need different names and copy than explainer channels."""
    text = " ".join(seeds).lower()
    return any(w in text for w in _MUSIC_WORDS)


def _core(seed: str) -> str:
    """'nhạc ballad buồn' -> 'Ballad Buồn'; keeps the seed when stripping would leave nothing."""
    t = re.sub(r"^(nhạc|music|playlist)\s+", "", seed.strip(), flags=re.I).strip()
    return _cap(t or seed.strip())


def _first_cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def _tokens(s: str) -> set[str]:
    return {kw.fold(t) for t in an.normalize_text(s).replace("#", " ").split() if len(t) > 1}


def _setting(s: Session, ws_id: int, key: str, default=None):
    row = s.scalar(select(WorkspaceSetting).where(WorkspaceSetting.workspace_id == ws_id, WorkspaceSetting.key == key))
    return row.value if row else default


# --------------------------------------------------------------------------------------- title templates
_TITLES = {
    "vi": {
        "how_to": {SHORT: "Hiểu {t} trong 60 giây", LONG: "Cách hiểu {t} thật đơn giản"},
        "how_it_works": {SHORT: "{T} hoạt động thế nào?", LONG: "{T} hoạt động như thế nào? Giải thích từ đầu"},
        "question": {SHORT: "{T} là gì?", LONG: "{T} là gì và vì sao nó quan trọng?"},
        "list": {SHORT: "3 sự thật về {t} ít ai biết", LONG: "7 điều về {t} khiến bạn bất ngờ"},
        "comparison": {SHORT: "{T} và {u}: khác gì nhau?", LONG: "{T} và {u}: so sánh chi tiết"},
        "curiosity_gap": {SHORT: "Bí ẩn phía sau {t}", LONG: "Điều gì thật sự ẩn sau {t}?"},
        "case_study": {SHORT: "Chuyện thật về {t}", LONG: "Câu chuyện đầy đủ về {t}"},
        "promise": {SHORT: "Xem xong là hiểu {t}", LONG: "Sau video này bạn sẽ hiểu {t}"},
        "statement": {SHORT: "{T}: điều bạn chưa biết", LONG: "{T}: những điều bạn chưa từng được kể"},
        "audience_question": {SHORT: "Trả lời câu hỏi: {q}", LONG: "Giải đáp câu hỏi của bạn: {q}"},
    },
    "en": {
        "how_to": {SHORT: "Understand {t} in 60 seconds", LONG: "How to understand {t}, simply explained"},
        "how_it_works": {SHORT: "How does {t} work?", LONG: "How {t} actually works, from scratch"},
        "question": {SHORT: "What is {t}?", LONG: "What is {t}, and why does it matter?"},
        "list": {SHORT: "3 facts about {t} nobody tells you", LONG: "7 things about {t} that will surprise you"},
        "comparison": {SHORT: "{T} vs {u}: what's the difference?", LONG: "{T} vs {u}: a detailed comparison"},
        "curiosity_gap": {SHORT: "The mystery behind {t}", LONG: "What's really behind {t}?"},
        "case_study": {SHORT: "The true story of {t}", LONG: "The full story of {t}"},
        "promise": {SHORT: "Get {t} in one minute", LONG: "After this video you'll finally get {t}"},
        "statement": {SHORT: "{T}: what you didn't know", LONG: "{T}: the part nobody tells you"},
        "audience_question": {SHORT: "Your question: {q}", LONG: "Answering your question: {q}"},
    },
}


def _title(lang: str, template: str, fmt: str, term: str, other: str | None = None, question: str | None = None) -> str:
    table = _TITLES["vi" if _is_vi(lang) else "en"]
    if template == "comparison" and not other:
        template = "question"
    pat = (table.get(template) or table["statement"])[fmt]
    q = (question or "").strip()
    m = re.search(r"[^.!?\n]*\?", q)
    q = (m.group(0) if m else q).strip().rstrip("?.! ")
    if len(q) > 70:
        q = q[:67].rsplit(" ", 1)[0] + "…"
    return pat.format(t=term, T=_first_cap(term), u=other or "", q=q + "?" if q else "")[:300]


# --------------------------------------------------------------------------------------- evidence gathering
def _gather(s: Session, ws_id: int) -> dict[str, Any]:
    ws = get_workspace(s, ws_id)
    brief = s.scalar(select(MarketBrief).where(MarketBrief.workspace_id == ws_id).order_by(MarketBrief.id.desc()).limit(1))
    if brief is None:
        raise AppError("Chưa có báo cáo thị trường. Hãy chạy Phân tích thị trường (M2) trước.", code="no_brief")
    cands = list(s.scalars(select(KeywordCandidate).where(KeywordCandidate.workspace_id == ws_id,
                                                          KeywordCandidate.status != "archived")))
    kws = [kw.candidate_out(s, c) for c in cands]
    questions = list(s.scalars(select(AudienceInsight).where(AudienceInsight.workspace_id == ws_id,
                                                             AudienceInsight.brief_id == brief.id,
                                                             AudienceInsight.insight_type == "audience_question")))
    comps = list(s.scalars(select(Competitor).where(Competitor.workspace_id == ws_id, Competitor.status != "dismissed")))
    rows = research.corpus(s, ws_id)
    return {"ws": ws, "brief": brief, "p": brief.payload or {}, "kws": kws, "questions": questions,
            "competitor_titles": [c.channel.title for c in comps if c.channel and c.channel.title],
            "rows": rows, "seeds": [str(x) for x in (_setting(s, ws_id, "seed_topics", []) or [])]}


def _inputs_fingerprint(ev: dict) -> tuple[dict, str]:
    kw_state = sorted((k["id"], k["status"], (k["youtube_relevance"] or {}).get("audit_id")) for k in ev["kws"])
    inputs = {"brief_id": ev["brief"].id, "brief_generated_at": ev["brief"].generated_at.isoformat(),
              "keywords_total": len(ev["kws"]),
              "keywords_passed": sum(1 for k in ev["kws"] if k["status"] == "passed"),
              "keywords_failed": sum(1 for k in ev["kws"] if k["status"] == "failed"),
              "audience_questions": len(ev["questions"]), "corpus_videos": len(ev["rows"]),
              "competitors": len(ev["competitor_titles"]), "seed_topics": ev["seeds"],
              "strategy": ev["ws"].content_strategy, "language": ev["ws"].language}
    h = hashlib.sha256(json.dumps([inputs, kw_state], sort_keys=True, default=str).encode()).hexdigest()[:16]
    inputs["fingerprint"] = h
    return inputs, h


def _kw_brief(k: dict) -> dict:
    yr = k.get("youtube_relevance") or {}
    return {"id": k["id"], "phrase": k["phrase"], "kind": k["kind"], "status": k["status"],
            "relevance_score": yr.get("score"), "provisional": yr.get("provisional"),
            "rank_total": k["ranking"]["total"]}


def _related_keywords(term: str, kws: list[dict], kinds=("keyword",), statuses=("passed", "provisional", "candidate")) -> list[dict]:
    tt = _tokens(term)
    ft = kw.fold(term.replace(" ", ""))
    out = []
    for k in kws:
        if k["kind"] not in kinds or k["status"] not in statuses:
            continue
        if k["kind"] == "hashtag":
            hit = ft and (ft in k["normalized"] or k["normalized"] in ft) and len(k["normalized"]) >= 4
        else:
            hit = bool(tt & _tokens(k["normalized"])) and len(tt & _tokens(k["normalized"])) >= min(len(tt), 2)
        if hit:
            out.append(k)
    order = {"passed": 0, "provisional": 1, "candidate": 2}
    return sorted(out, key=lambda k: (order.get(k["status"], 3), -k["ranking"]["total"]))


# --------------------------------------------------------------------------------------- plan sections
def _pillars(ev: dict, lang: str, failed_terms: set[str]) -> list[dict]:
    p = ev["p"]
    out: list[dict] = []

    def overlaps(term):
        return any(_tokens(term) & _tokens(x["term"]) == _tokens(term) or _tokens(x["term"]) <= _tokens(term) for x in out)

    for pl in p.get("content_pillars", []):
        t = pl["term"]
        if not an.is_keyword_worthy(t, lang) or kw.fold(t) in failed_terms or overlaps(t):
            continue
        rel = _related_keywords(t, ev["kws"])
        out.append({"name": _cap(t), "term": t, "source": "market_brief_pillar", "kind": "computed_candidate",
                    "evidence": {k: pl.get(k) for k in ("videos", "channels", "median_ratio", "outliers", "format_mix")},
                    "examples": pl.get("examples", [])[:3],
                    "keywords": [_kw_brief(k) for k in rel[:4]],
                    "confidence": "medium" if (pl.get("outliers") or 0) >= 2 and (pl.get("channels") or 0) >= 2 else "low"})
        if len(out) >= 5:
            break
    # validated keywords that are not covered yet become pillars (evidence: passed relevance test)
    for k in ev["kws"]:
        if len(out) >= 5:
            break
        if (k["kind"] == "keyword" and k["status"] == "passed" and an.is_keyword_worthy(k["normalized"], lang)
                and not overlaps(k["normalized"])):
            out.append({"name": _cap(k["phrase"]), "term": k["normalized"], "source": "validated_keyword",
                        "kind": "computed_candidate", "evidence": {"relevance": k["youtube_relevance"]},
                        "examples": [], "keywords": [_kw_brief(k)], "confidence": "medium"})
    # seed topics only as a last resort (no performance evidence -> experiment)
    for sd in ev["seeds"]:
        if len(out) >= 3:
            break
        if not overlaps(sd):
            out.append({"name": _cap(sd), "term": an.normalize_text(sd), "source": "seed_topic", "kind": "user_seed",
                        "evidence": {}, "examples": [], "keywords": [], "confidence": "low",
                        "note": "Chủ đề hạt giống của bạn, chưa có bằng chứng hiệu suất" if _is_vi(lang)
                        else "Your seed topic; no performance evidence yet"})
    return out


def _pillar_for(term: str, pillars: list[dict]) -> dict | None:
    tt = _tokens(term)
    for p in pillars:
        pt = _tokens(p["term"])
        if pt and (pt <= tt or tt <= pt):
            return p
    return None


def _cadence(ws, p: dict) -> dict:
    strat = ws.content_strategy or "mixed"
    long_w, short_w = {"long_form": (2, 2), "shorts": (0.5, 5), "mixed": (1, 3)}.get(strat, (1, 3))
    split = {"long_form": (24, 6), "shorts": (6, 24), "mixed": (15, 15)}.get(strat, (15, 15))
    sat = p.get("saturation", {})
    return {"strategy": strat, "long_form_per_week": long_w, "shorts_per_week": short_w,
            "backlog_split": {LONG: split[0], SHORT: split[1]},
            "weeks_of_backlog": round(max(split[0] / long_w if long_w else 0, split[1] / short_w if short_w else 0), 1),
            "competitor_median_uploads_per_week": sat.get("median_uploads_per_week"),
            "format_share_pct_in_market": (p.get("format_mix") or {}).get("share_pct"),
            "kind": "rule_based",
            "rule": ("Nhịp đăng khởi đầu theo chiến lược của workspace (long_form: 2 dài + 2 Shorts/tuần; shorts: 5 Shorts + "
                     "0,5 dài/tuần; mixed: 1 dài + 3 Shorts/tuần). Bắt đầu bền vững rồi tăng dần; số liệu đối thủ chỉ để tham khảo.")}


def _name_candidates(ws, pillars: list[dict], seeds: list[str], competitor_titles: list[str], lang: str) -> list[dict]:
    vi = _is_vi(lang)
    music = is_music(seeds)
    if music and seeds:
        core = _core(seeds[0])
        second = _core(seeds[1]) if len(seeds) > 1 else core
    else:
        core = pillars[0]["name"] if pillars else _cap(seeds[0]) if seeds else ws.name
        second = pillars[1]["name"] if len(pillars) > 1 else core
    pats = ([("{a}", "Đúng tên chủ đề người nghe hay tìm"),
             ("Góc {a}", "Ngắn, dễ nhớ, như một góc nghe nhạc riêng"),
             ("{a} Radio", "Gợi kênh phát nhạc dài, nghe liên tục"),
             ("Playlist {a}", "Nói rõ định dạng playlist ngay từ tên"),
             ("{a} Mỗi Đêm", "Gợi thói quen nghe đều đặn mỗi tối"),
             ("{a} & {b}", "Bao trùm hai chủ đề bạn chọn")]
            if vi else
            [("{a}", "Exactly the topic listeners search for"),
             ("{a} Radio", "Suggests long, continuous listening"),
             ("{a} Playlist", "Says the format in the name"),
             ("The {a} Room", "Short and memorable, a place to listen"),
             ("{a} Every Night", "Suggests a nightly listening habit"),
             ("{a} & {b}", "Covers both topics you picked")]) if music else ([("{a} Dễ Hiểu", "Hứa hẹn rõ ràng: chủ đề chính + lợi ích 'dễ hiểu'"),
             ("Góc {a}", "Ngắn, dễ nhớ, gợi một 'góc nhìn' riêng"),
             ("{a} Mỗi Ngày", "Gợi nhịp đăng đều đặn (hợp với Shorts)"),
             ("Hỏi Đáp {a}", "Định vị là kênh trả lời câu hỏi của khán giả"),
             ("{a} & {b}", "Bao trùm hai trụ cột nội dung mạnh nhất")]
            if vi else
            [("{a} Explained", "Clear promise: main topic + 'explained'"),
             ("The {a} Corner", "Short and memorable, suggests a distinct angle"),
             ("Daily {a}", "Signals a steady cadence (fits Shorts)"),
             ("{a} Q&A", "Positions the channel as answering audience questions"),
             ("{a} & {b}", "Covers the two strongest content pillars")])
    names = [] if getattr(ws, "status", None) == WorkspaceStatus.draft else [(ws.name, "Tên workspace hiện tại" if vi else "Current workspace name")]
    names += [(pt.format(a=core, b=second), why) for pt, why in pats if not ("{b}" in pt and second == core)]
    comp_tokens = [_tokens(c) for c in competitor_titles]
    out, seen = [], set()
    for n, why in names:
        key = kw.fold(an.normalize_text(n)).replace(" ", "")
        if key in seen:
            continue
        seen.add(key)
        nt = _tokens(n) - {"&", "the", "q&a"}
        clash, near = [], []
        for title, ct in zip(competitor_titles, comp_tokens):
            if not ct or not nt or not (ct <= nt or nt <= ct):
                continue
            clash.append(title)
            if len(nt & ct) / len(nt | ct) >= 0.6:
                near.append(title)
        out.append({"name": n, "rationale": why, "similar_competitors": clash,
                    "status": "too_similar" if near else ("contains_competitor_name" if clash else "needs_check"),
                    "note": ("Hãy tự kiểm tra trùng tên/handle/thương hiệu trên YouTube trước khi dùng. App không đăng ký tên."
                             if vi else "Check name/handle/trademark availability yourself. The app never registers names.")})
    return out


def _channel_keywords(kws: list[dict], lang: str, seeds: list[str] | None = None) -> dict:
    order = {"passed": 0, "provisional": 1}
    picks = sorted([k for k in kws if k["status"] in order and (k["kind"] == "hashtag" or an.is_keyword_worthy(k["normalized"], lang))],
                   key=lambda k: (order[k["status"]], -k["ranking"]["total"]))
    items, text = [], ""
    for k in picks:
        phrase = k["normalized"] if k["kind"] == "keyword" else k["normalized"].lstrip("#")
        token = f'"{phrase}"' if " " in phrase else phrase
        if len(text) + len(token) + 1 > KEYWORDS_LIMIT:
            break
        if any(i["phrase"] == phrase for i in items):
            continue
        text = (text + " " + token).strip()
        items.append({"phrase": phrase, "from": k["kind"], "status": k["status"], "keyword_id": k["id"],
                      "relevance_score": (k["youtube_relevance"] or {}).get("score"), "rank_total": k["ranking"]["total"]})
        if len(items) >= 15:
            break
    if not items:                         # nothing validated yet: start from the topics the user typed (marked as such)
        for phrase in [x.strip().lower() for x in (seeds or []) if x.strip()][:10]:
            token = f'"{phrase}"' if " " in phrase else phrase
            if len(text) + len(token) + 1 > KEYWORDS_LIMIT:
                break
            text = (text + " " + token).strip()
            items.append({"phrase": phrase, "from": "seed_topic", "status": "unvalidated", "keyword_id": None,
                          "relevance_score": None, "rank_total": 0})
    return {"items": items, "field_text": text, "char_count": len(text), "limit": KEYWORDS_LIMIT,
            "rule": "Chỉ lấy từ khoá/hashtag ĐẠT (hoặc tạm tính) trong bài kiểm tra 10 kết quả; xếp theo điểm tổng hợp M3."}


def _exclusions(kws: list[dict], lang: str) -> list[dict]:
    vi = _is_vi(lang)
    out = []
    for k in kws:
        if k["status"] == "failed":
            yr = k["youtube_relevance"] or {}
            out.append({"kind": "failed_keyword", "keyword_id": k["id"], "phrase": k["phrase"],
                        "reason": (f"Không nhắm '{k['phrase']}': chỉ {yr.get('same_topic', 0)}/10 kết quả cùng chủ đề "
                                   f"(điểm {yr.get('score')}/10)" if vi else
                                   f"Don't target '{k['phrase']}': only {yr.get('same_topic', 0)}/10 same-topic results "
                                   f"(score {yr.get('score')}/10)")})
    rules = ([("Không re-up hoặc ghép lại video của kênh khác", "policy"),
              ("Không sao chép kịch bản, hình thumbnail hay tiêu đề nguyên văn của đối thủ", "policy"),
              ("Không giật tít sai sự thật hoặc hứa hẹn nội dung không có trong video", "policy"),
              ("Không lan man sang chủ đề ngoài các trụ cột nội dung đã chọn", "focus")]
             if vi else
             [("No re-uploads or compilations of other channels' videos", "policy"),
              ("Never copy competitors' scripts, thumbnails or exact titles", "policy"),
              ("No misleading titles or promises the video doesn't deliver", "policy"),
              ("Don't drift outside the chosen content pillars", "focus")])
    out += [{"kind": kind, "phrase": None, "reason": r} for r, kind in rules]
    return out


def _visual_brief(p: dict, pillars: list[dict], lang: str) -> dict:
    vi = _is_vi(lang)
    refs = []
    for fmt in (LONG, SHORT):
        for ex in (p.get("outliers") or {}).get(fmt, [])[:4]:
            refs.append({**ex, "thumbnail_url": f"https://i.ytimg.com/vi/{ex['video_id']}/hqdefault.jpg"})
    return {
        "kind": "checklist_for_user",
        "references": refs,
        "thumbnail_system": ([
            "Mỗi trụ cột một màu nhấn cố định để người xem nhận ra series",
            "Chữ trên thumbnail tối đa 3–4 từ, không lặp lại nguyên tiêu đề",
            "Một chủ thể chính, tương phản cao, đọc được ở kích thước nhỏ trên điện thoại",
            "Giữ cùng vị trí logo/khung cho mọi video dài; Shorts dùng khung hình đầu làm 'thumbnail'",
            "Xem các thumbnail video vượt trội bên dưới và ghi lại điểm chung, KHÔNG sao chép",
        ] if vi else [
            "One fixed accent colour per pillar so viewers recognise each series",
            "Max 3–4 words of thumbnail text, never repeat the full title",
            "One clear subject, high contrast, readable at phone size",
            "Same logo/frame position on every long video; for Shorts the first frame acts as the thumbnail",
            "Study the outlier thumbnails below and note what they share. Do NOT copy them",
        ]),
        "pillar_colors": [{"pillar": pl["name"], "color": c} for pl, c in
                          zip(pillars, ["#2563EB", "#F59E0B", "#10B981", "#EF4444", "#8B5CF6"])],
        "assets_needed": (["Ảnh đại diện 800×800", "Ảnh bìa 2560×1440 (vùng an toàn 1546×423)", "Watermark 150×150",
                           "Mẫu thumbnail 1280×720 cho từng trụ cột"] if vi else
                          ["Profile picture 800×800", "Banner 2560×1440 (safe area 1546×423)", "Watermark 150×150",
                           "1280×720 thumbnail template per pillar"]),
        "note": "Gợi ý thiết kế để bạn/nhà thiết kế quyết định; app không tự đổi thương hiệu kênh." if vi
        else "Design suggestions for you/your designer; the app never changes channel branding.",
    }


def _positioning(ws, pillars: list[dict], p: dict, questions: list, name: str, cadence: dict, lang: str) -> dict:
    vi = _is_vi(lang)
    seeds = [str(x) for x in (p.get("_seeds") or [])]
    music = is_music(seeds)
    names = ([_core(x).lower() for x in seeds[:3]] if music else [pl["name"].lower() for pl in pillars[:3]]) or [ws.name]
    topics = (", ".join(names[:-1]) + (" và " if vi else " and ") + names[-1]) if len(names) > 1 else names[0]
    intent = p.get("intent_mix", {})
    s_med = (intent.get("search_led_candidates") or {}).get("median_ratio") or 0
    r_med = (intent.get("recommendation_led_candidates") or {}).get("median_ratio") or 0
    search_led = s_med >= r_med and s_med > 0
    sat = p.get("saturation", {})
    nq = len(questions)
    if vi:
        lang_name = "tiếng Việt" if _is_vi(ws.language) else ws.language
        diff = ("trả lời thẳng những câu hỏi người xem đang tìm kiếm" if search_led else
                "kể chuyện gây tò mò nhưng giải thích đúng bản chất")
        statement = (f"{name} là kênh {lang_name} dành cho người xem tại {ws.market_country} muốn hiểu {topics}. "
                     f"Trong {sat.get('channels_active_90d', 0)} kênh cùng chủ đề hoạt động 90 ngày qua, kênh khác biệt bằng cách "
                     f"{diff}" + (f", bắt đầu từ {nq} câu hỏi thật trong bình luận." if nq else "."))
        long_w, short_w = cadence["long_form_per_week"], cadence["shorts_per_week"]
        promise = (f"Mỗi tuần {long_w:g} video dài và {short_w:g} Shorts, mỗi video trả lời trọn vẹn một câu hỏi về {topics}, "
                   "rõ ràng, có nguồn, không giật tít sai sự thật.")
        segment = f"Người xem {ws.market_country} quan tâm {topics}"
        if music:
            statement = (f"{name} là kênh nhạc {lang_name} dành cho người nghe tại {ws.market_country} thích {topics}. "
                         f"Trong {sat.get('channels_active_90d', 0)} kênh cùng chủ đề hoạt động 90 ngày qua, kênh khác biệt bằng "
                         "playlist dài liền mạch, hình ảnh điện ảnh và bài hát gốc, không cover.")
            promise = (f"Mỗi tuần {long_w:g} playlist dài và {short_w:g} Shorts, có danh sách bài và mốc thời gian, "
                       "hợp để thư giãn, làm việc hay đi ngủ.")
            segment = f"Người nghe {ws.market_country} thích {topics}"
    else:
        diff = ("answering the exact questions viewers search for" if search_led else
                "telling curiosity-driven stories that still explain the real mechanism")
        lang_name = {"en": "English", "vi": "Vietnamese", "es": "Spanish", "pt": "Portuguese"}.get((ws.language or "").split("-")[0], ws.language)
        statement = (f"{name} is {'an' if lang_name[:1] in 'AEIOU' else 'a'} {lang_name} channel for viewers in {ws.market_country} who want to understand {topics}. "
                     f"Among {sat.get('channels_active_90d', 0)} channels active in the last 90 days, it stands out by {diff}"
                     + (f", starting from {nq} real questions found in comments." if nq else "."))
        promise = (f"Every week, {cadence['long_form_per_week']:g} long video(s) and {cadence['shorts_per_week']:g} Shorts, each "
                   f"fully answering one question about {topics}. Clear, sourced, never misleading.")
        segment = f"Viewers in {ws.market_country} interested in {topics}"
        if music:
            statement = (f"{name} is a music channel for listeners in {ws.market_country} who love {topics}. "
                         f"Among {sat.get('channels_active_90d', 0)} channels active in the last 90 days, it stands out with long, "
                         "seamless playlists, cinematic visuals and original songs, never covers.")
            promise = (f"Every week, {cadence['long_form_per_week']:g} long playlist(s) and {cadence['shorts_per_week']:g} Shorts, "
                       "with a tracklist and timestamps, for relaxing, working or sleeping.")
            segment = f"Listeners in {ws.market_country} who love {topics}"
    return {"statement": statement, "audience_promise": promise, "audience_segment": segment,
            "differentiator": {"kind": "heuristic", "search_led": search_led,
                               "search_led_median_ratio": s_med or None, "recommendation_led_median_ratio": r_med or None},
            "evidence": {"brief_id": None, "audience_questions": nq,
                         "channels_active_90d": sat.get("channels_active_90d"), "concentration": sat.get("concentration")}}


def _description(name: str, pos: dict, pillars: list[dict], ckw: dict, cadence: dict, lang: str, seeds: list[str] | None = None) -> dict:
    vi = _is_vi(lang)
    if seeds and is_music(seeds):
        pillars = [{"name": ("Playlist " if vi else "") + _core(x) + ("" if vi else " playlists")} for x in seeds[:5]]
    hashtags = [i["phrase"] for i in ckw["items"] if i["from"] == "hashtag"][:3]
    keywords = [i["phrase"] for i in ckw["items"] if i["from"] == "keyword"][:5]
    lines = [pos["statement"], "", pos["audience_promise"], ""]
    lines.append("Bạn sẽ tìm thấy ở đây:" if vi else "What you'll find here:")
    for pl in pillars[:5]:
        lines.append(f"• {pl['name']}")
    if not keywords and seeds:
        keywords = [x.strip().lower() for x in seeds[:5]]
    if keywords:
        lines += ["", ("Chủ đề: " if vi else "Topics: ") + ", ".join(keywords)]
    lines += ["", ("Đăng ký để không bỏ lỡ video mới." if vi else "Subscribe so you don't miss new videos.")]
    if hashtags:
        lines += ["", " ".join("#" + h.replace(" ", "") for h in hashtags)]
    text = "\n".join(lines)
    if len(text) > DESC_LIMIT:
        text = text[: DESC_LIMIT - 1].rsplit("\n", 1)[0]
    return {"text": text, "char_count": len(text), "limit": DESC_LIMIT, "keywords_used": keywords, "hashtags_used": hashtags,
            "kind": "template_from_evidence"}


def _playlists(pillars: list[dict], lang: str) -> list[dict]:
    vi = _is_vi(lang)
    out = [{"title": "Bắt đầu từ đây" if vi else "Start here", "pillar": None, "format": "mixed",
            "description": ("Những video giới thiệu kênh và nền tảng cần biết trước." if vi else
                            "The best first videos to understand what this channel is about.")}]
    for pl in pillars:
        out.append({"title": pl["name"] + (" – giải thích dễ hiểu" if vi else " – explained"), "pillar": pl["name"],
                    "format": "long_form_candidate",
                    "description": (f"Tất cả video về {pl['name'].lower()}, xếp theo thứ tự nên xem." if vi else
                                    f"Every video about {pl['name'].lower()}, in watch order.")})
    return out


CHECKLIST = {
    "vi": [
        ("gmail", "Tài khoản", "Tạo Gmail riêng cho kênh", "Mỗi kênh một Gmail để dễ quản lý và không ảnh hưởng nhau. Tạo tay (Google yêu cầu xác minh số điện thoại), rồi ghi email vào Hồ sơ tài khoản của kênh trong app. Không ghi mật khẩu vào app.", "https://accounts.google.com/signup"),
        ("account", "Tạo kênh", "Tạo kênh hoặc chọn Tài khoản thương hiệu", "Đăng nhập Google, tạo kênh mới (nên dùng Tài khoản thương hiệu để có thể thêm người quản lý).", "https://www.youtube.com/account"),
        ("verify", "Tạo kênh", "Xác minh số điện thoại", "Mở khoá thumbnail tuỳ chỉnh, video dài hơn 15 phút và livestream.", "https://www.youtube.com/verify"),
        ("name", "Thương hiệu", "Chọn tên kênh và handle", "Chọn từ danh sách gợi ý hoặc tự đặt. Tự kiểm tra trùng tên/thương hiệu; app không đăng ký tên.", "https://studio.youtube.com"),
        ("branding", "Thương hiệu", "Tải ảnh đại diện, ảnh bìa và watermark", "YouTube Studio → Tuỳ chỉnh → Xây dựng thương hiệu. Dùng bản tóm tắt nhận diện bên trên.", "https://studio.youtube.com"),
        ("description", "Thông tin kênh", "Dán mô tả kênh", "YouTube Studio → Tuỳ chỉnh → Thông tin cơ bản → Mô tả. Sửa lại giọng văn của bạn trước khi dán.", "https://studio.youtube.com"),
        ("keywords", "Thông tin kênh", "Thêm từ khoá kênh", "YouTube Studio → Cài đặt → Kênh → Thông tin cơ bản → Từ khoá. Từ khoá kênh chỉ là tín hiệu phụ.", "https://studio.youtube.com"),
        ("country", "Thông tin kênh", "Đặt quốc gia cư trú và ngôn ngữ", "YouTube Studio → Cài đặt → Kênh → Thông tin cơ bản.", "https://studio.youtube.com"),
        ("audience", "Cài đặt", "Khai báo đối tượng người xem (dành cho trẻ em hay không)", "YouTube Studio → Cài đặt → Kênh → Cài đặt nâng cao. Bắt buộc theo luật COPPA.", "https://studio.youtube.com"),
        ("upload_defaults", "Cài đặt", "Đặt mặc định tải lên", "Cài đặt → Mặc định tải lên: ngôn ngữ video, danh mục, mẫu mô tả, chế độ hiển thị mặc định = Riêng tư.", "https://studio.youtube.com"),
        ("playlists", "Nội dung", "Tạo danh sách phát theo trụ cột", "Tạo các playlist trong kế hoạch (có thể để trống, thêm video sau).", "https://studio.youtube.com"),
        ("links", "Thông tin kênh", "Thêm liên kết và email liên hệ", "Tuỳ chỉnh → Thông tin cơ bản → Đường liên kết / Thông tin liên hệ.", "https://studio.youtube.com"),
        ("backup_manager", "Tài khoản", "Thêm người quản lý dự phòng", "YouTube Studio → Cài đặt → Quyền → Mời: thêm một Gmail dự phòng làm Người quản lý, để không mất kênh nếu Gmail chính gặp sự cố. Ghi lại vào Hồ sơ tài khoản.", "https://studio.youtube.com/channel/UC/settings/permissions"),
        ("recovery", "Tài khoản", "Bật xác minh 2 bước và thêm email/SĐT khôi phục", "Bảo mật Gmail của kênh: myaccount.google.com → Bảo mật.", "https://myaccount.google.com/security"),
        ("connect_app", "Kết nối", "Kết nối kênh với app (đăng nhập Google)", "Trong app: mở trang của kênh → Kết nối tài khoản Google → đăng nhập Gmail của kênh → chọn đúng kênh.", None),
        ("first_videos", "Nội dung", "Chọn 3 video đầu tiên từ backlog", "Đánh dấu 'Chọn' ở 3 ý tưởng trong danh sách 30 ý tưởng để đưa sang sản xuất (M5).", None),
    ],
    "en": [
        ("gmail", "Account", "Create a dedicated Gmail for the channel", "One Gmail per channel keeps channels independent. Create it by hand (Google requires phone verification), then record the address in the channel's Account profile. Never store passwords in the app.", "https://accounts.google.com/signup"),
        ("account", "Create channel", "Create the channel or pick a Brand Account", "Sign in to Google and create a channel (a Brand Account lets you add managers).", "https://www.youtube.com/account"),
        ("verify", "Create channel", "Verify your phone number", "Unlocks custom thumbnails, videos over 15 minutes and live streaming.", "https://www.youtube.com/verify"),
        ("name", "Branding", "Choose the channel name and handle", "Pick from the suggestions or your own. Check name/trademark availability yourself; the app never registers names.", "https://studio.youtube.com"),
        ("branding", "Branding", "Upload profile picture, banner and watermark", "YouTube Studio → Customization → Branding. Use the visual brief above.", "https://studio.youtube.com"),
        ("description", "Channel info", "Paste the channel description", "YouTube Studio → Customization → Basic info → Description. Rewrite it in your own voice first.", "https://studio.youtube.com"),
        ("keywords", "Channel info", "Add channel keywords", "YouTube Studio → Settings → Channel → Basic info → Keywords. Channel keywords are only a minor signal.", "https://studio.youtube.com"),
        ("country", "Channel info", "Set country of residence and language", "YouTube Studio → Settings → Channel → Basic info.", "https://studio.youtube.com"),
        ("audience", "Settings", "Declare audience (made for kids or not)", "YouTube Studio → Settings → Channel → Advanced settings. Required under COPPA.", "https://studio.youtube.com"),
        ("upload_defaults", "Settings", "Set upload defaults", "Settings → Upload defaults: video language, category, description template, default visibility = Private.", "https://studio.youtube.com"),
        ("playlists", "Content", "Create pillar playlists", "Create the playlists from the plan (they can start empty).", "https://studio.youtube.com"),
        ("links", "Channel info", "Add links and contact email", "Customization → Basic info → Links / Contact info.", "https://studio.youtube.com"),
        ("backup_manager", "Account", "Add a backup manager", "YouTube Studio → Settings → Permissions → Invite: add a backup Gmail as Manager so the channel survives a lost account. Record it in the Account profile.", "https://studio.youtube.com/channel/UC/settings/permissions"),
        ("recovery", "Account", "Turn on 2-step verification and recovery email/phone", "Secure the channel's Gmail: myaccount.google.com → Security.", "https://myaccount.google.com/security"),
        ("connect_app", "Connect", "Connect the channel to the app (Google sign-in)", "In the app: open the channel page → Connect Google account → sign in with the channel's Gmail → pick the right channel.", None),
        ("first_videos", "Content", "Pick the first 3 videos from the backlog", "Mark 3 ideas as 'Selected' in the 30-idea backlog to move them into production (M5).", None),
    ],
}


# --------------------------------------------------------------------------------------- ideas
def _median(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2


def _best_templates(p: dict, fmt: str) -> list[dict]:
    ts = [t for t in (p.get("title_templates") or {}).get(fmt, []) if t.get("videos", 0) >= 2]
    ts.sort(key=lambda t: (-(t.get("median_ratio") or 0), -t["videos"]))
    return ts or [{"template": "question", "videos": 0, "median_ratio": None, "example": None}]


def _duration(fmt: str, examples: list[dict], rows_by_id: dict[str, dict], p: dict) -> int:
    ds = [rows_by_id.get(e["video_id"], {}).get("duration_seconds") for e in examples]
    med = _median(ds)
    if fmt == SHORT:
        return int(min(max(med or 45, 15), 60))
    base = med or ((p.get("format_mix") or {}).get(LONG) or {}).get("median_duration_seconds") or 600
    return int(min(max(base, 300), 1800))


def _assets(fmt: str, lang: str) -> list[str]:
    if _is_vi(lang):
        return (["Kịch bản 120–150 chữ", "Giọng đọc", "Hình minh hoạ/B-roll dọc 9:16", "Phụ đề"] if fmt == SHORT else
                ["Dàn ý + kịch bản", "Giọng đọc", "Hình minh hoạ/B-roll 16:9", "Đồ hoạ giải thích", "Thumbnail", "Phụ đề", "Nguồn tham khảo"])
    return (["120–150 word script", "Voice-over", "Vertical 9:16 visuals/B-roll", "Captions"] if fmt == SHORT else
            ["Outline + script", "Voice-over", "16:9 visuals/B-roll", "Explainer graphics", "Thumbnail", "Captions", "Sources"])


TEMPLATE_VI = {"how_to": "hướng dẫn", "how_it_works": "giải thích cơ chế", "question": "câu hỏi", "list": "danh sách",
               "comparison": "so sánh", "curiosity_gap": "gây tò mò", "case_study": "câu chuyện", "promise": "lời hứa",
               "statement": "khẳng định", "audience_question": "trả lời câu hỏi khán giả"}


def _adaptation(pattern_tpl: str, refs: list[dict], lang: str) -> str:
    if _is_vi(lang):
        pattern_tpl = TEMPLATE_VI.get(pattern_tpl, pattern_tpl)
        return (f"Giữ lại mô thức đã chứng minh (kiểu tiêu đề '{pattern_tpl}', chủ đề, độ dài) từ {len(refs)} video tham khảo, "
                "nhưng tự viết kịch bản, tự làm hình ảnh và thumbnail, thêm góc nhìn/ví dụ riêng cho khán giả của bạn. "
                "Không dùng lại câu chữ, cảnh quay hay tiêu đề nguyên văn.")
    return (f"Keep the proven pattern (title style '{pattern_tpl}', topic, length) from {len(refs)} reference videos, but write "
            "your own script, make your own visuals and thumbnail, and add your own angle/examples. Never reuse wording, "
            "footage or exact titles.")


def _find_question(term: str, questions: list, used: set[int]) -> AudienceInsight | None:
    tt = _tokens(term)
    for q in questions:
        if q.id in used:
            continue
        if tt and tt <= _tokens(q.statement):
            return q
    return None


def _refs_for(term: str, fmt: str, rows: list[dict]) -> list[dict]:
    tt = _tokens(term)
    hits = [r for r in rows if r["format"] == fmt and tt and tt <= _tokens(r["title"])]
    hits.sort(key=lambda r: -(r.get("ratio_vs_channel_median") or 0))
    return [research._ex(r) for r in hits[:3]]


def _make_ideas(ev: dict, pillars: list[dict], cadence: dict, failed_terms: set[str], lang: str) -> list[dict]:
    p, rows, kws = ev["p"], ev["rows"], ev["kws"]
    rows_by_id = {r["video_id"]: r for r in rows}
    hashtags_passed = [k for k in kws if k["kind"] == "hashtag" and k["status"] == "passed"]
    ideas: list[dict] = []
    used_titles: set[str] = set()
    used_q: set[int] = set()

    def add(fmt, term, template, source, refs, evidence, confidence, proven, question=None, other=None):
        title = _title(lang, template, fmt, term, other=other, question=question.statement if question else None)
        key = kw.fold(an.normalize_text(title))
        if key in used_titles:
            return False
        used_titles.add(key)
        pl = _pillar_for(term, pillars)
        rel = _related_keywords(term, kws)
        primary = _kw_brief(rel[0]) if rel else {"id": None, "phrase": term, "kind": "keyword", "status": "not_validated",
                                                  "relevance_score": None, "provisional": None, "rank_total": None}
        secondary = [_kw_brief(k) for k in rel[1:3]]
        tags = _related_keywords(term, kws, kinds=("hashtag",), statuses=("passed",)) or hashtags_passed[:2]
        secondary += [_kw_brief(k) for k in tags[:2]]
        if question is not None:
            used_q.add(question.id)
            audience = {"segment": pl["name"] if pl else None, "insight": question.statement[:400],
                        "insight_id": question.id, "kind": "observed", "source": "youtube_public_comments",
                        "evidence": question.evidence}
        else:
            fm = ((p.get("format_mix") or {}).get(fmt) or {})
            audience = {"segment": pl["name"] if pl else None, "kind": "computed", "source": "youtube_public_metadata",
                        "insight": (f"Người xem {fmt == SHORT and 'Shorts' or 'video dài'} chủ đề này: trung vị "
                                    f"{fm.get('median_views_per_day')} view/ngày trên {fm.get('videos', 0)} video đối thủ"
                                    if _is_vi(lang) else
                                    f"{'Shorts' if fmt == SHORT else 'Long-form'} viewers of this topic: median "
                                    f"{fm.get('median_views_per_day')} views/day across {fm.get('videos', 0)} competitor videos")}
        tpl_stats = next((t for t in (p.get("title_templates") or {}).get(fmt, []) if t["template"] == template), None)
        dur = _duration(fmt, refs, rows_by_id, p)
        ideas.append({
            "title": title, "format": fmt, "target_duration_seconds": dur, "language": ev["ws"].language,
            "pillar": pl["name"] if pl else None, "audience": audience,
            "primary_keyword": primary, "secondary_keywords": secondary, "competitor_refs": refs,
            "pattern": {"title_template": template, "template_videos": tpl_stats and tpl_stats.get("videos"),
                        "template_median_ratio": tpl_stats and tpl_stats.get("median_ratio"), "topic_term": term,
                        "source": source},
            "evidence": {**evidence, "brief_id": ev["brief"].id}, "confidence": confidence if proven else "low",
            "is_experiment": not proven, "adaptation_plan": _adaptation(template, refs, lang),
            "effort": "low" if fmt == SHORT else ("medium" if dur <= 600 else "high"),
            "required_assets": _assets(fmt, lang),
        })
        return True

    for fmt in (LONG, SHORT):
        quota = cadence["backlog_split"][fmt]
        start = len(ideas)
        templates = _best_templates(p, fmt)
        # 1) proven opportunities (term wins repeatedly, across channels) — highest priority
        opps = [o for o in (p.get("opportunities") or {}).get(fmt, [])
                if an.is_keyword_worthy(o["term"], lang) and kw.fold(o["term"]) not in failed_terms]
        for i, o in enumerate(opps):
            if len(ideas) - start >= quota:
                break
            e = o["evidence"]
            proven = (e.get("outlier_videos") or 0) >= 2 and (e.get("channels") or 0) >= 2 and o["confidence"] != "low"
            tpl = templates[i % len(templates)]["template"]
            other = opps[i + 1]["term"] if tpl == "comparison" and i + 1 < len(opps) else None
            add(fmt, o["term"], tpl, "market_opportunity", o.get("examples", [])[:3],
                {"opportunity_score": o["score"], "components": o["components"], **e}, o["confidence"], proven, other=other)
        # 2) pillars × title templates. Proven only when the pillar has repeat outliers AND the template itself
        #    beats the channel baseline in this format; untested templates are labelled experiments.
        extra = [{"template": t, "videos": 0, "median_ratio": None} for t in ("question", "list", "how_it_works", "statement", "curiosity_gap")
                 if t not in {x["template"] for x in templates}]
        for tpl in templates[1:] + templates[:1] + extra:
            for pl in pillars:
                if len(ideas) - start >= quota:
                    break
                refs = _refs_for(pl["term"], fmt, rows) or pl.get("examples", [])[:2]
                ev_ = pl.get("evidence") or {}
                tpl_ok = (tpl.get("median_ratio") or 0) >= 1.2 and (tpl.get("videos") or 0) >= 3
                proven = (pl["source"] == "market_brief_pillar" and (ev_.get("outliers") or 0) >= 2 and bool(refs) and tpl_ok)
                add(fmt, pl["term"].lower(), tpl["template"], "pillar_x_template", refs,
                    {"pillar_evidence": ev_, "template_median_ratio": tpl.get("median_ratio"),
                     "template_videos": tpl.get("videos")}, pl["confidence"] if proven else "low", proven)
        # 3) real audience questions (always experiments: demand signal, not proven performance)
        for q in ev["questions"]:
            if len(ideas) - start >= quota:
                break
            if q.id in used_q or len(q.statement) < 15:
                continue
            pl = next((x for x in pillars if _tokens(x["term"]) <= _tokens(q.statement)), None)
            if pl is None:
                continue
            add(fmt, pl["term"].lower(), "audience_question", "audience_question",
                [{"video_id": e.get("video_id"), "title": e.get("video_title"), "url": e.get("video_url")} for e in q.evidence][:1],
                {"question_likes": (q.evidence[0] if q.evidence else {}).get("likes")}, "low", False, question=q)
        # 4) validated / candidate keywords not yet used (experiments)
        for k in sorted([k for k in kws if k["kind"] == "keyword" and k["status"] in ("passed", "provisional", "candidate")
                         and an.is_keyword_worthy(k["normalized"], lang)],
                        key=lambda k: ({"passed": 0, "provisional": 1}.get(k["status"], 2), -k["ranking"]["total"])):
            if len(ideas) - start >= quota:
                break
            for tpl in templates:
                if add(fmt, k["normalized"], tpl["template"], "keyword_candidate", _refs_for(k["normalized"], fmt, rows),
                       {"keyword_status": k["status"], "keyword_rank_total": k["ranking"]["total"]}, "low", False):
                    break
    _fill_remaining(ideas, add, pillars, ev, cadence, rows)
    return ideas


def _fill_remaining(ideas: list[dict], add, pillars: list[dict], ev: dict, cadence: dict, rows: list[dict]) -> None:
    """Top up to IDEA_TOTAL with clearly-labelled experiments (pillar/seed topic × untested title style)."""
    if len(ideas) >= IDEA_TOTAL:
        return
    styles = [t for t in _TITLES["en"] if t not in ("audience_question", "comparison")]
    terms = list(dict.fromkeys([pl["term"].lower() for pl in pillars] + [an.normalize_text(x) for x in ev["seeds"]]))
    for fmt in sorted((LONG, SHORT), key=lambda f: -cadence["backlog_split"][f]):
        for tpl in styles:
            for t in terms:
                if len(ideas) >= IDEA_TOTAL:
                    return
                add(fmt, t, tpl, "untested_style", _refs_for(t, fmt, rows), {}, "low", False)


# --------------------------------------------------------------------------------------- public API
def generate_plan(s: Session, ws_id: int, *, actor: str | None = None, force: bool = False) -> tuple[ChannelPlan, bool]:
    """Returns (plan, created). Same evidence + no force -> the latest plan is returned (idempotent)."""
    ev = _gather(s, ws_id)
    ws = ev["ws"]
    lang = ws.language or "en"
    inputs, fp = _inputs_fingerprint(ev)
    latest = latest_plan(s, ws_id)
    if latest is not None and not force and (latest.inputs or {}).get("fingerprint") == fp:
        return latest, False

    failed_terms = {kw.fold(k["normalized"]) for k in ev["kws"] if k["status"] == "failed" and k["kind"] == "keyword"}
    pillars = _pillars(ev, lang, failed_terms)
    cadence = _cadence(ws, ev["p"])
    names = _name_candidates(ws, pillars, ev["seeds"], ev["competitor_titles"], lang)
    pos = _positioning(ws, pillars, {**ev["p"], "_seeds": ev["seeds"]}, ev["questions"], names[0]["name"], cadence, lang)
    pos["evidence"]["brief_id"] = ev["brief"].id
    ckw = _channel_keywords(ev["kws"], lang, ev["seeds"])
    payload = {
        "disclaimer": DISCLAIMER_VI if _is_vi(lang) else DISCLAIMER_EN,
        "positioning": pos,
        "name_candidates": names,
        "description": _description(names[0]["name"], pos, pillars, ckw, cadence, lang, ev["seeds"]),
        "channel_keywords": ckw,
        "pillars": pillars,
        "exclusions": _exclusions(ev["kws"], lang),
        "visual_brief": _visual_brief(ev["p"], pillars, lang),
        "playlists": _playlists(pillars, lang),
        "cadence": cadence,
        "ai": {"status": "not_configured",
               "note": "Thêm khoá Gemini/Claude để AI viết lại văn bản (vẫn giữ nguyên bằng chứng)." if _is_vi(lang)
               else "Add a Gemini/Claude key to let AI rewrite the copy (evidence stays the same)."},
    }
    version = (s.scalar(select(func.max(ChannelPlan.version)).where(ChannelPlan.workspace_id == ws_id)) or 0) + 1
    plan = ChannelPlan(workspace_id=ws_id, version=version, brief_id=ev["brief"].id, inputs=inputs, payload=payload,
                       created_by=actor)
    s.add(plan)
    s.flush()
    ideas = _make_ideas(ev, pillars, cadence, failed_terms, lang)[:IDEA_TOTAL]
    # priority: proven patterns first, then ideas whose keyword passed validation (spec §25.1)
    ideas = [d for _, d in sorted(enumerate(ideas), key=lambda x: (x[1]["is_experiment"],
                                                                    x[1]["primary_keyword"]["status"] != "passed", x[0]))]
    # interleave formats in the ranked list so both are visible, but they stay separately labelled
    for i, d in enumerate(ideas[:IDEA_TOTAL]):
        s.add(ContentIdea(workspace_id=ws_id, plan_id=plan.id, rank=i + 1, source="plan_generator", **d))
    for i, (key, section, title, instr, link) in enumerate(CHECKLIST["vi" if _is_vi(lang) else "en"]):
        s.add(LaunchChecklistItem(workspace_id=ws_id, plan_id=plan.id, position=i, key=key, section=section,
                                  title=title, instructions=instr, link=link))
    plan.payload = {**payload, "backlog_summary": _backlog_summary(ideas[:IDEA_TOTAL])}
    s.commit()
    return plan, True


def _backlog_summary(ideas: list[dict]) -> dict:
    by_fmt = Counter(i["format"] for i in ideas)
    return {"total": len(ideas), "by_format": dict(by_fmt), "experiments": sum(1 for i in ideas if i["is_experiment"]),
            "proven_patterns": sum(1 for i in ideas if not i["is_experiment"]),
            "by_pillar": dict(Counter(i["pillar"] or "-" for i in ideas)),
            "by_source": dict(Counter(i["pattern"]["source"] for i in ideas))}


def latest_plan(s: Session, ws_id: int) -> ChannelPlan | None:
    return s.scalar(select(ChannelPlan).where(ChannelPlan.workspace_id == ws_id).order_by(ChannelPlan.version.desc()).limit(1))


EDITABLE = {"chosen_name", "positioning_statement", "audience_promise", "description", "channel_keywords", "exclusions_extra"}


def update_plan(s: Session, ws_id: int, plan_id: int, edits: dict | None, status: str | None) -> ChannelPlan:
    plan = get_scoped(s, ChannelPlan, plan_id, ws_id)
    if edits:
        bad = set(edits) - EDITABLE
        if bad:
            raise ValidationFailed(f"Không sửa được trường: {', '.join(sorted(bad))}", code="invalid_field")
        if "description" in edits and len(edits["description"] or "") > DESC_LIMIT:
            raise ValidationFailed(f"Mô tả vượt {DESC_LIMIT} ký tự", code="too_long")
        if "channel_keywords" in edits:
            txt = " ".join(f'"{k}"' if " " in k else k for k in edits["channel_keywords"] or [])
            if len(txt) > KEYWORDS_LIMIT:
                raise ValidationFailed(f"Từ khoá kênh vượt {KEYWORDS_LIMIT} ký tự", code="too_long")
        plan.user_edits = {**(plan.user_edits or {}), **edits}
    if status:
        if status not in ("draft", "accepted", "archived"):
            raise ValidationFailed("Trạng thái không hợp lệ", code="invalid_status")
        if status == "accepted":
            for other in s.scalars(select(ChannelPlan).where(ChannelPlan.workspace_id == ws_id, ChannelPlan.id != plan.id,
                                                             ChannelPlan.status == "accepted")):
                other.status = "archived"
            plan.accepted_at = _now()
        plan.status = status
    s.commit()
    return plan


def plan_out(s: Session, plan: ChannelPlan) -> dict:
    items = list(s.scalars(select(LaunchChecklistItem).where(LaunchChecklistItem.plan_id == plan.id)
                           .order_by(LaunchChecklistItem.position)))
    p = plan.payload or {}
    ue = plan.user_edits or {}
    effective = {
        "name": ue.get("chosen_name") or (p.get("name_candidates") or [{}])[0].get("name"),
        "positioning_statement": ue.get("positioning_statement") or (p.get("positioning") or {}).get("statement"),
        "audience_promise": ue.get("audience_promise") or (p.get("positioning") or {}).get("audience_promise"),
        "description": ue.get("description") or (p.get("description") or {}).get("text"),
        "channel_keywords": ue.get("channel_keywords") or [i["phrase"] for i in (p.get("channel_keywords") or {}).get("items", [])],
        "exclusions_extra": ue.get("exclusions_extra") or [],
    }
    return {"id": plan.id, "workspace_id": plan.workspace_id, "version": plan.version, "status": plan.status,
            "method": plan.method, "ai_status": plan.ai_status, "brief_id": plan.brief_id, "inputs": plan.inputs,
            "payload": p, "user_edits": ue, "effective": effective, "created_by": plan.created_by,
            "generated_at": plan.generated_at.isoformat(), "accepted_at": plan.accepted_at.isoformat() if plan.accepted_at else None,
            "checklist": [checklist_out(i) for i in items],
            "checklist_progress": {"done": sum(1 for i in items if i.done), "total": len(items)}}


def checklist_out(i: LaunchChecklistItem) -> dict:
    return {"id": i.id, "key": i.key, "section": i.section, "title": i.title, "instructions": i.instructions,
            "link": i.link, "user_controlled": i.user_controlled, "done": i.done,
            "done_at": i.done_at.isoformat() if i.done_at else None, "done_by": i.done_by}


def set_checklist(s: Session, ws_id: int, item_id: int, done: bool, actor: str | None) -> LaunchChecklistItem:
    it = get_scoped(s, LaunchChecklistItem, item_id, ws_id)
    it.done = done
    it.done_at = _now() if done else None
    it.done_by = actor if done else None
    s.commit()
    return it


def idea_out(i: ContentIdea) -> dict:
    return {"id": i.id, "workspace_id": i.workspace_id, "plan_id": i.plan_id, "rank": i.rank, "source": i.source,
            "title": i.title, "format": i.format, "target_duration_seconds": i.target_duration_seconds,
            "language": i.language, "pillar": i.pillar, "audience": i.audience, "primary_keyword": i.primary_keyword,
            "secondary_keywords": i.secondary_keywords, "competitor_refs": i.competitor_refs, "pattern": i.pattern,
            "evidence": i.evidence, "confidence": i.confidence, "is_experiment": i.is_experiment,
            "label": "experiment" if i.is_experiment else "proven_pattern",
            "adaptation_plan": i.adaptation_plan, "effort": i.effort, "required_assets": i.required_assets,
            "status": i.status, "notes": i.notes, "planned_for": i.planned_for.isoformat() if i.planned_for else None,
            "created_at": i.created_at.isoformat()}


def list_ideas(s: Session, ws_id: int, plan_id: int | None = None, fmt: str | None = None, status: str | None = None,
               pillar: str | None = None) -> list[ContentIdea]:
    get_workspace(s, ws_id)
    if plan_id is None:
        lp = latest_plan(s, ws_id)
        plan_id = lp.id if lp else None
    q = select(ContentIdea).where(ContentIdea.workspace_id == ws_id)
    if plan_id is not None:
        get_scoped(s, ChannelPlan, plan_id, ws_id)
        q = q.where((ContentIdea.plan_id == plan_id) | (ContentIdea.source == "manual"))
    if fmt:
        q = q.where(ContentIdea.format == fmt)
    if status:
        q = q.where(ContentIdea.status == status)
    if pillar:
        q = q.where(ContentIdea.pillar == pillar)
    return list(s.scalars(q.order_by(ContentIdea.rank.is_(None), ContentIdea.rank, ContentIdea.id)))


def add_manual_idea(s: Session, ws_id: int, title: str, fmt: str, pillar: str | None, keyword: str | None,
                    notes: str | None, target_duration_seconds: int | None) -> ContentIdea:
    ws = get_workspace(s, ws_id)
    if fmt not in (SHORT, LONG):
        raise ValidationFailed("format phải là short_candidate hoặc long_form_candidate", code="invalid_format")
    title = re.sub(r"\s+", " ", title).strip()
    if not title:
        raise ValidationFailed("Tiêu đề trống", code="empty_title")
    primary = None
    if keyword:
        k = kw.add_manual(s, ws_id, keyword)
        primary = {"id": k.id, "phrase": k.phrase, "kind": k.kind, "status": k.status, "relevance_score": None,
                   "provisional": None, "rank_total": None}
    lp = latest_plan(s, ws_id)
    idea = ContentIdea(workspace_id=ws_id, plan_id=lp.id if lp else None, rank=None, source="manual", title=title[:300],
                       format=fmt, target_duration_seconds=target_duration_seconds or (45 if fmt == SHORT else 600),
                       language=ws.language, pillar=pillar, audience={}, primary_keyword=primary,
                       evidence={"note": "Ý tưởng bạn tự thêm, chưa có bằng chứng" if _is_vi(ws.language) else "Manual idea, no evidence yet"},
                       confidence="low", is_experiment=True, effort="low" if fmt == SHORT else "medium",
                       required_assets=_assets(fmt, ws.language), notes=notes)
    s.add(idea)
    s.commit()
    return idea


def update_idea(s: Session, ws_id: int, idea_id: int, status: str | None, notes: str | None, title: str | None,
                planned_for=None, clear_planned: bool = False) -> ContentIdea:
    i = get_scoped(s, ContentIdea, idea_id, ws_id)
    if planned_for is not None:
        i.planned_for = planned_for
    elif clear_planned:
        i.planned_for = None
    if status:
        if status not in ("proposed", "selected", "rejected"):
            raise ValidationFailed("Trạng thái không hợp lệ", code="invalid_status")
        i.status = status
    if notes is not None:
        i.notes = notes
    if title:
        i.title = title.strip()[:300]
    s.commit()
    return i
