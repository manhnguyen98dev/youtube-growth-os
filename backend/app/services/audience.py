"""Milestone 7 — Audience comment insights, draft-only reply assistant, own-channel learning (spec §27, §25.3).

Rules kept here:
- Only public comments through the official API (commentThreads.list, 1 quota unit per call, QuotaGuard).
- No personal identifiers stored; insights are aggregate themes. Exact audience wording (short excerpt) is
  always labelled "nguyên văn"; our labels are labelled as paraphrase/template.
- Replies are drafts. The app never posts a comment (the OAuth scope it holds cannot, and spec §27.3 says
  draft-only by default). The user copies an approved draft and replies in YouTube.
- Learnings come only from the channel's own numbers; sample size decides the confidence.
"""
from __future__ import annotations

import csv
import io
import math
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from statistics import median

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.errors import AppError, Conflict, NotFound, ValidationFailed
from app.integrations.youtube_data import YouTubeData
from app.models import PublishingJob, VideoPackage
from app.models_audience import (CommentCluster, CommentRecord, CommentRun, LearningInsight, OwnVideoMetric,
                                 ReplyDraft)
from app.models_keywords import KeywordCandidate
from app.models_launch import ContentIdea
from app.models_production import ProductionProject
from app.models_research import VideoSnapshot, YtChannel, YtVideo
from app.services import analytics as an
from app.services.quota import QuotaBudgetExceeded, QuotaGuard
from app.services.scope import active_authorization, get_scoped, get_workspace
from app.services.system import ensure_not_paused

RETENTION_DAYS = 90
EXCERPT = 300
SHORT, LONG = "short_candidate", "long_form_candidate"


def _now() -> datetime:
    return datetime.now(UTC)


def _vi(lang: str | None) -> bool:
    return (lang or "").split("-")[0].lower() == "vi"


# ------------------------------------------------------------------------------------ classification
CATEGORY_RX = {
    # order matters: the first match wins (a request phrased as a question is a request)
    "request": re.compile(r"(làm (thêm |tiếp |một |1 )?(video|clip|phần|tập)|ra (thêm |tiếp )?(video|phần|tập)|phần (2|hai|tiếp)|"
                          r"mong (ad|anh|chị|kênh|bạn)|ad ơi làm|nói về .* đi|part ?2|please (make|do|cover)|"
                          r"can you (make|do|cover)|next video|make a video|do a video|video (on|about) .* please)", re.I),
    "objection": re.compile(r"(không đúng|sai rồi|sai sự thật|bịa|vô lý|xạo|nhảm|thiếu chính xác|ko đúng|k đúng|"
                            r"\bwrong\b|not true|incorrect|misleading|clickbait|disagree|that's false|fake)", re.I),
    "confusion": re.compile(r"(không hiểu|chưa hiểu|ko hiểu|k hiểu|khó hiểu|rối quá|giải thích (lại|thêm|rõ)|"
                            r"don't understand|didn't understand|confus|lost me|makes no sense|can someone explain)", re.I),
    "question": None,  # analytics.is_audience_question
    "praise": re.compile(r"(hay quá|hay quá|rất hay|hay lắm|cảm ơn|cám ơn|tuyệt vời|dễ hiểu|bổ ích|quá đỉnh|đỉnh quá|"
                         r"great video|love (this|it|your)|thank(s| you)|awesome|amazing|so good|well explained|best channel)", re.I),
}
CATEGORY_LABEL = {
    "vi": {"question": "Câu hỏi", "confusion": "Chưa hiểu", "objection": "Phản bác / nghi ngờ", "request": "Muốn xem thêm",
           "praise": "Khen", "other": "Khác"},
    "en": {"question": "Questions", "confusion": "Confusion", "objection": "Objections", "request": "Requests",
           "praise": "Praise", "other": "Other"},
}
ACTIONABLE = ("request", "question", "confusion", "objection")


def classify(text: str, lang: str | None) -> str:
    t = (text or "").strip()
    if len(t) < 4:
        return "other"
    for cat, rx in CATEGORY_RX.items():
        if cat == "question":
            if an.is_audience_question(t, lang):
                return "question"
        elif rx.search(t):
            return cat
    return "other"


def _vocab(s: Session, ws_id: int) -> list[str]:
    """Known topic phrases of this workspace (keyword library), longest first, so themes reuse the user's terms."""
    rows = s.scalars(select(KeywordCandidate.normalized).where(KeywordCandidate.workspace_id == ws_id,
                                                               KeywordCandidate.kind == "keyword",
                                                               KeywordCandidate.status.in_(("passed", "provisional"))))
    return sorted({r for r in rows if r and len(r) >= 4 and r not in THEME_STOP}, key=len, reverse=True)[:400]


def _has_phrase(norm: str, phrase: str) -> bool:
    return re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", norm) is not None


THEME_STOP = set("""please make made part video videos clip channel watch watching love great thanks thank good nice
first explain explained understand wrong true question know think why how what can could would
because anything something everything nothing someone anyone everyone else still even though although while
high low right left long little lot lots bit kind sort maybe probably actually literally basically guess mean
talking talk said say says saying tell told guy guys man dude bro lol lmao omg wow yeah yes yep nope okay ok
pretty super cool awesome amazing interesting funny crazy weird wild sure well much many more most less
always never ever sometimes again already around away back down off over under up out into onto about
really thing things stuff people person time times year years day days today world life point fact facts
need want wanted going gonna gotta got get gets getting take took look looks looking see seen saw come came
used use using try trying tried work works worked find found give gave keep kept put let lets seem seems
alley content comment comments""".split()) | set("""ai biết đâu nào gì thôi luôn vậy thế nhé nha ạ ơi à ừ ok
cũng mình bạn anh chị em ad admin kênh video clip xem nghe nói bảo thấy rằng là có không được bị
quá lắm rất thật luôn nữa rồi chưa đã đang sẽ vẫn còn mới hơi khá""".split()) | set("""part video videos clip channel watch watching love great thanks thank good nice
first explain explained understand wrong true question know think why how what can could would
làm video clip phần tập kênh xem hay cảm ơn giải thích hiểu sai đúng hỏi biết nghĩ tại sao vì sao thêm tiếp""".split())


def _terms(text: str, lang: str | None) -> list[str]:
    out = []
    for t in an.title_terms(text, lang):
        words = t.split()
        if any(w in THEME_STOP for w in words) or not an.is_keyword_worthy(t, lang):
            continue
        out.append(t)
    return out


def retheme(s: Session, ws_id: int, lang: str | None, vocab: list[str]) -> None:
    """Theme = the most shared topic term across this workspace's comments (longer phrases preferred), so that
    "Why did the roman army collapse?" and "part 2 about the roman army" land in the same theme."""
    rows = list(s.scalars(select(CommentRecord).where(CommentRecord.workspace_id == ws_id)))
    per = {r.id: set(_terms(r.excerpt, lang)) for r in rows}
    df = Counter(t for ts in per.values() for t in ts)
    vid_sets: dict[str, set] = defaultdict(set)
    for r in rows:
        for t in per[r.id]:
            vid_sets[t].add(r.youtube_video_id)
    vids_of = {t: len(v) for t, v in vid_sets.items()}
    # topic lexicon: a single word only counts as a theme if it is part of the niche's vocabulary
    # (the commented videos' titles or the validated keyword library), so "mostly"/"watched" never become topics
    lex = set(vocab)
    for title in {r.video_title for r in rows}:
        lex.update(_terms(title, lang))
    for r in rows:
        norm = an.normalize_text(r.excerpt)
        hit = next((p for p in vocab if _has_phrase(norm, p)), None)
        if hit:
            r.theme = hit
            continue
        # a shared term must recur across at least 2 different videos' comments or 3 comments to be a theme
        cands = [t for t in per[r.id] if (df[t] >= 3 or (df[t] >= 2 and vids_of[t] >= 2))
                 and (t in lex or (len(t.split()) >= 2 and df[t] >= 3))]
        if cands:
            r.theme = max(cands, key=lambda t: (df[t] * (1 + 0.6 * (len(t.split()) - 1)), len(t)))[:120]
        else:                               # no shared topic: group under the video it was posted on
            r.theme = ("▶ " + (r.video_title or r.youtube_video_id))[:120]
    s.commit()


def theme_of(text: str, lang: str | None, vocab: list[str], video_title: str = "") -> str:
    norm = an.normalize_text(text)
    for phrase in vocab:
        if _has_phrase(norm, phrase):
            return phrase
    terms = sorted(_terms(text, lang), key=lambda t: -len(t.split()))
    if terms:
        return terms[0][:120]
    terms = sorted(_terms(video_title, lang), key=lambda t: -len(t.split()))
    return (terms[0] if terms else "chung")[:120]


# ------------------------------------------------------------------------------------ collection
def _store_threads(s: Session, ws_id: int, run: CommentRun, source: str, video_id: str, title: str, items: list[dict],
                   lang: str | None, vocab: list[str], owner_channel: str | None, is_mock: bool) -> int:
    n = 0
    for it in items:
        top = (it.get("snippet") or {}).get("topLevelComment") or {}
        sn = top.get("snippet") or {}
        text = (sn.get("textOriginal") or sn.get("textDisplay") or "").strip()
        cid = top.get("id") or it.get("id")
        if not text or not cid:
            continue
        # skip the creator's own top-level comments (pinned promos etc.)
        if owner_channel and ((sn.get("authorChannelId") or {}).get("value") == owner_channel):
            continue
        row = s.scalar(select(CommentRecord).where(CommentRecord.workspace_id == ws_id, CommentRecord.youtube_comment_id == cid))
        if row is None:
            row = CommentRecord(workspace_id=ws_id, youtube_comment_id=cid, source=source, youtube_video_id=video_id,
                                excerpt="", category="other", is_mock=is_mock)
            s.add(row)
        replies = ((it.get("replies") or {}).get("comments")) or []
        row.run_id = run.id
        row.video_title = (title or "")[:300]
        row.excerpt = text[:EXCERPT]
        row.like_count = int(sn.get("likeCount") or 0)
        row.reply_count = int((it.get("snippet") or {}).get("totalReplyCount") or 0)
        row.published_at = an.parse_rfc3339(sn.get("publishedAt"))
        row.language = lang
        row.category = classify(text, lang)
        row.theme = theme_of(text, lang, vocab, title)
        row.creator_replied = bool(owner_channel and any(
            ((r.get("snippet") or {}).get("authorChannelId") or {}).get("value") == owner_channel for r in replies))
        row.retrieved_at = _now()
        n += 1
    return n


def _competitor_targets(s: Session, ws_id: int, videos: int) -> list[dict]:
    from app.services import research
    rows = research.corpus(s, ws_id)
    if not rows:
        raise AppError("Chưa có video đối thủ. Chạy Competitor Lab trước.", code="empty_corpus")
    best = sorted([r for r in rows if r.get("ratio_vs_channel_median")], key=lambda r: -r["ratio_vs_channel_median"])
    recent = sorted(rows, key=lambda r: r.get("published_at") or "", reverse=True)
    out, seen = [], set()
    for r in best[: max(1, videos * 2 // 3)] + recent:
        if r["video_id"] not in seen:
            seen.add(r["video_id"])
            out.append({"video_id": r["video_id"], "title": r["title"], "channel": r.get("channel_id")})
        if len(out) >= videos:
            break
    return out


def own_channel(s: Session, src: YouTubeData, guard: QuotaGuard, ws_id: int) -> YtChannel:
    from app.services import research
    auth = active_authorization(s, ws_id)
    if auth is None:
        raise AppError("Kênh của workspace chưa được kết nối", code="no_channel")
    if auth.is_mock != src.is_mock:
        raise AppError("Kênh đang gắn tài khoản mock nhưng dữ liệu YouTube là thật (hoặc ngược lại). Kết nối lại kênh.",
                       code="channel_mode_mismatch")
    items = guard.call("channels.list", lambda: src.list_channels([auth.youtube_channel_id]))
    if not items:
        raise NotFound("YouTube không trả về kênh của bạn")
    return research.upsert_channel(s, items[0], is_mock=src.is_mock)


def _own_videos(s: Session, src: YouTubeData, guard: QuotaGuard, ch: YtChannel, limit: int = 50) -> list[YtVideo]:
    from app.services import research
    if not ch.uploads_playlist_id:
        return []
    from app.integrations.youtube_data import YouTubeApiError
    try:
        ids = guard.call("playlistItems.list", lambda: src.playlist_video_ids(ch.uploads_playlist_id, limit))
    except YouTubeApiError as e:
        # YouTube answers 404 playlistNotFound for a channel with no public uploads yet
        if (e.details or {}).get("reason") == "playlistNotFound":
            return []
        raise
    out = []
    for i in range(0, len(ids), 50):
        for item in guard.call("videos.list", lambda b=ids[i:i + 50]: src.list_videos(b)):
            out.append(research.upsert_video(s, item, ch, is_mock=src.is_mock))
    s.commit()
    return out


def collect(s: Session, src: YouTubeData, ws_id: int, *, scope: str = "competitors", videos: int = 8,
            per_video: int = 50, actor: str | None = None) -> CommentRun:
    ensure_not_paused(s)
    ws = get_workspace(s, ws_id)
    if scope not in ("competitors", "own"):
        raise ValidationFailed("scope phải là competitors hoặc own", code="invalid_scope")
    if s.scalar(select(CommentRun).where(CommentRun.workspace_id == ws_id, CommentRun.status == "running",
                                         CommentRun.started_at > _now() - timedelta(minutes=30))):
        raise Conflict("Đang có một lượt lấy bình luận chạy cho kênh này", code="run_in_progress")
    run = CommentRun(workspace_id=ws_id, scope=scope, is_mock=src.is_mock, actor=actor)
    s.add(run)
    s.commit()
    guard = QuotaGuard(s, ws_id, is_mock=src.is_mock)
    vocab = _vocab(s, ws_id)
    try:
        owner = None
        if scope == "competitors":
            targets = _competitor_targets(s, ws_id, videos)
        else:
            ch = own_channel(s, src, guard, ws_id)
            owner = ch.youtube_channel_id
            vids = sorted(_own_videos(s, src, guard, ch), key=lambda v: v.published_at or _now(), reverse=True)[:videos]
            targets = [{"video_id": v.youtube_video_id, "title": v.title} for v in vids]
        for t in targets:
            try:
                items = guard.call("commentThreads.list", lambda t=t: src.comment_threads(t["video_id"], per_video))
            except QuotaBudgetExceeded:
                run.error = "Dừng sớm: hết ngân sách quota hôm nay"
                break
            run.videos += 1
            if not items:
                run.disabled += 1
            run.comments += _store_threads(s, ws_id, run, "competitor" if scope == "competitors" else "own",
                                           t["video_id"], t["title"], items, ws.language, vocab,
                                           owner or t.get("channel"), src.is_mock)
            s.commit()
        run.status = "succeeded" if not run.error else "partial"
    except Exception as e:  # noqa: BLE001
        s.rollback()
        run = s.get(CommentRun, run.id)
        run.status, run.error = "failed", getattr(e, "message", None) or f"{type(e).__name__}: {e}"
        run.quota_units, run.finished_at = guard.units_used, _now()
        s.commit()
        raise
    run.quota_units, run.finished_at = guard.units_used, _now()
    s.commit()
    prune(s, ws_id)
    retheme(s, ws_id, ws.language, vocab)
    rebuild_clusters(s, ws_id)
    return run


def prune(s: Session, ws_id: int) -> int:
    """Retention: raw comments older than RETENTION_DAYS (by retrieval) are deleted; clusters keep aggregates."""
    cutoff = _now() - timedelta(days=RETENTION_DAYS)
    keep = select(ReplyDraft.comment_id).where(ReplyDraft.workspace_id == ws_id, ReplyDraft.status.in_(("draft", "approved")))
    r = s.execute(delete(CommentRecord).where(CommentRecord.workspace_id == ws_id, CommentRecord.retrieved_at < cutoff,
                                              CommentRecord.id.not_in(keep)))
    s.commit()
    return r.rowcount or 0


# ------------------------------------------------------------------------------------ clusters
def _label(cat: str, theme: str, lang: str | None) -> str:
    if theme == "chung":
        if _vi(lang):
            return {"praise": "Người xem khen video nói chung", "other": "Bình luận chung"}.get(cat, "Bình luận chung")
        return {"praise": "Viewers praise the videos in general", "other": "General comments"}.get(cat, "General comments")
    if theme.startswith("▶ "):
        t = theme[2:]
        if _vi(lang):
            return {"question": f"Câu hỏi dưới video “{t}”", "confusion": f"Chỗ chưa hiểu trong video “{t}”",
                    "objection": f"Phản bác dưới video “{t}”", "request": f"Yêu cầu dưới video “{t}”",
                    "praise": f"Lời khen video “{t}”", "other": f"Bình luận video “{t}”"}[cat]
        return {"question": f"Questions under “{t}”", "confusion": f"Confusion in “{t}”", "objection": f"Pushback under “{t}”",
                "request": f"Requests under “{t}”", "praise": f"Praise for “{t}”", "other": f"Comments on “{t}”"}[cat]
    if _vi(lang):
        return {"question": f"Người xem hay hỏi về “{theme}”", "confusion": f"Người xem chưa hiểu rõ “{theme}”",
                "objection": f"Người xem nghi ngờ / phản bác về “{theme}”", "request": f"Người xem muốn có video về “{theme}”",
                "praise": f"Người xem khen phần “{theme}”", "other": f"Bình luận khác về “{theme}”"}[cat]
    return {"question": f"Viewers keep asking about “{theme}”", "confusion": f"Viewers are confused about “{theme}”",
            "objection": f"Viewers doubt or dispute “{theme}”", "request": f"Viewers want a video about “{theme}”",
            "praise": f"Viewers praise “{theme}”", "other": f"Other comments about “{theme}”"}[cat]


def rebuild_clusters(s: Session, ws_id: int) -> int:
    ws = get_workspace(s, ws_id)
    rows = list(s.scalars(select(CommentRecord).where(CommentRecord.workspace_id == ws_id)))
    groups: dict[tuple[str, str, str], list[CommentRecord]] = defaultdict(list)
    for r in rows:
        theme = r.theme if r.category in ACTIONABLE else "chung"
        groups[(r.source, r.category, theme or "chung")].append(r)
    old = {(c.source, c.category, c.theme): c for c in s.scalars(select(CommentCluster).where(CommentCluster.workspace_id == ws_id))}
    seen = set()
    for key, items in groups.items():
        src, cat, theme = key
        if cat in ACTIONABLE and len(items) < 2 and sum(i.like_count for i in items) < 20:
            continue                                   # a lone, unliked comment is not a pattern
        items.sort(key=lambda r: -r.like_count)
        likes = sum(i.like_count for i in items)
        vids = sorted({i.youtube_video_id for i in items})
        c = old.get(key) or CommentCluster(workspace_id=ws_id, source=src, category=cat, theme=theme)
        if c.id is None:
            s.add(c)
        c.label = _label(cat, theme, ws.language)
        c.comments, c.videos, c.likes = len(items), len(vids), likes
        c.score = round(len(items) + 2 * len(vids) + math.log1p(likes) * 2 + (3 if cat in ("request", "confusion") else 0), 2)
        c.samples = [{"excerpt": i.excerpt[:200], "comment_id": i.youtube_comment_id, "video_id": i.youtube_video_id,
                      "video_title": i.video_title, "likes": i.like_count} for i in items[:5]]
        c.video_ids = vids[:20]
        c.run_id = items[0].run_id
        seen.add(key)
    for key, c in old.items():
        if key not in seen and c.status == "new":
            s.delete(c)
    s.commit()
    return len(seen)


def cluster_out(c: CommentCluster, lang: str | None) -> dict:
    return {"id": c.id, "source": c.source, "category": c.category,
            "category_label": CATEGORY_LABEL["vi" if _vi(lang) else "en"][c.category], "theme": c.theme,
            "label": c.label, "label_kind": "paraphrase_template", "comments": c.comments, "videos": c.videos,
            "likes": c.likes, "score": c.score, "status": c.status, "idea_id": c.idea_id,
            "samples": [{**x, "kind": "exact_excerpt",
                         "url": f"https://www.youtube.com/watch?v={x['video_id']}&lc={x['comment_id']}"} for x in c.samples]}


def insights(s: Session, ws_id: int, source: str | None = None) -> dict:
    ws = get_workspace(s, ws_id)
    q = select(CommentCluster).where(CommentCluster.workspace_id == ws_id, CommentCluster.status != "dismissed")
    if source:
        q = q.where(CommentCluster.source == source)
    clusters = sorted(s.scalars(q), key=lambda c: -c.score)
    by_cat: dict[str, list[dict]] = defaultdict(list)
    for c in clusters:
        by_cat[c.category].append(cluster_out(c, ws.language))
    totals = dict(s.execute(select(CommentRecord.category, func.count()).where(CommentRecord.workspace_id == ws_id)
                            .group_by(CommentRecord.category)).all())
    last = s.scalar(select(CommentRun).where(CommentRun.workspace_id == ws_id).order_by(CommentRun.id.desc()).limit(1))
    faq = [{"question_theme": c["theme"], "asked": c["comments"], "likes": c["likes"], "example": c["samples"][0]}
           for c in by_cat.get("question", [])[:10] if c["samples"]]
    return {"categories": {k: by_cat.get(k, []) for k in ("request", "question", "confusion", "objection", "praise", "other")},
            "category_labels": CATEGORY_LABEL["vi" if _vi(ws.language) else "en"],
            "totals": {k: totals.get(k, 0) for k in ("request", "question", "confusion", "objection", "praise", "other")},
            "comments_stored": sum(totals.values()), "faq": faq, "retention_days": RETENTION_DAYS,
            "last_run": run_out(last) if last else None,
            "privacy": ("Không lưu tên, ảnh hay kênh của người bình luận. Chỉ lưu đoạn trích ngắn, số like và đường dẫn "
                        f"tới bình luận gốc; bình luận thô tự xoá sau {RETENTION_DAYS} ngày.") if _vi(ws.language) else
                       (f"No commenter names, avatars or channels are stored. Raw comments are deleted after {RETENTION_DAYS} days.")}


def run_out(r: CommentRun) -> dict:
    return {"id": r.id, "scope": r.scope, "status": r.status, "videos": r.videos, "comments": r.comments,
            "disabled": r.disabled, "quota_units": r.quota_units, "is_mock": r.is_mock, "error": r.error,
            "started_at": r.started_at.isoformat(), "finished_at": r.finished_at.isoformat() if r.finished_at else None}


def set_cluster_status(s: Session, ws_id: int, cid: int, status: str) -> CommentCluster:
    if status not in ("new", "dismissed", "used"):
        raise ValidationFailed("Trạng thái không hợp lệ", code="invalid_status")
    c = get_scoped(s, CommentCluster, cid, ws_id)
    c.status = status
    s.commit()
    return c


def idea_from_cluster(s: Session, ws_id: int, cid: int, fmt: str | None = None) -> ContentIdea:
    """Turns an aggregate theme into an evidence-linked idea. Exact viewer wording stays in evidence, labelled."""
    from app.services import launch
    ws = get_workspace(s, ws_id)
    c = get_scoped(s, CommentCluster, cid, ws_id)
    if c.category not in ACTIONABLE:
        raise ValidationFailed("Chỉ tạo ý tưởng từ nhóm câu hỏi / chưa hiểu / phản bác / muốn xem thêm", code="not_actionable")
    if c.idea_id and s.get(ContentIdea, c.idea_id):
        raise Conflict("Nhóm này đã có ý tưởng", code="idea_exists")
    vi = _vi(ws.language)
    theme = c.theme if c.theme != "chung" else (c.samples[0]["video_title"] if c.samples else "")
    theme = theme[2:] if theme.startswith("▶ ") else theme
    t = {"question": ("{T}: giải đáp câu hỏi người xem hay hỏi", "{T}: answering what viewers keep asking"),
         "confusion": ("{T} giải thích lại thật dễ hiểu", "{T}, explained again (the simple version)"),
         "objection": ("{T}: sự thật là gì? Kiểm chứng từng luận điểm", "{T}: what is actually true? Checking every claim"),
         "request": ("{T}: video theo yêu cầu người xem", "{T}: the video you asked for")}[c.category][0 if vi else 1]
    title = t.replace("{T}", theme[:1].upper() + theme[1:])
    fmt = fmt or (LONG if c.comments >= 6 or c.category in ("confusion", "objection") else SHORT)
    idea = launch.add_manual_idea(s, ws_id, title, fmt, None, c.theme if c.theme != "chung" and not c.theme.startswith("▶") else None,
                                  f"Từ bình luận: {c.label}" if vi else f"From comments: {c.label}", None)
    idea.source = "comments"
    idea.is_experiment = False
    idea.confidence = "medium" if c.comments >= 5 and c.videos >= 2 else "low"
    idea.audience = {"insight": c.label, "kind": "observed_aggregate"}
    idea.evidence = {"kind": "audience_comments", "cluster_id": c.id, "comments": c.comments, "videos": c.videos,
                     "likes": c.likes, "exact_excerpts": c.samples[:3],
                     "note": ("Đoạn trích là nguyên văn bình luận công khai; tiêu đề là gợi ý của app." if vi else
                              "Excerpts are exact public comments; the title is the app's suggestion.")}
    c.idea_id, c.status = idea.id, "used"
    s.commit()
    return idea


def pinned_comment_suggestion(s: Session, ws_id: int, video_id: str) -> dict:
    """For one of your own videos: answer the top question/confusion in a pinned comment (draft, you post it)."""
    ws = get_workspace(s, ws_id)
    rows = list(s.scalars(select(CommentRecord).where(CommentRecord.workspace_id == ws_id, CommentRecord.source == "own",
                                                      CommentRecord.youtube_video_id == video_id,
                                                      CommentRecord.category.in_(("question", "confusion")))
                          .order_by(CommentRecord.like_count.desc())))
    themes = Counter(r.theme for r in rows if r.theme and r.theme != "chung" and not r.theme.startswith("▶"))
    vi = _vi(ws.language)
    if not themes:
        return {"video_id": video_id, "text": None, "reason": "Chưa có câu hỏi nào lặp lại" if vi else "No repeated question yet"}
    top = [t for t, _ in themes.most_common(3)]
    lines = (["📌 Nhiều bạn hỏi về " + ", ".join(f"“{t}”" for t in top) + ":"] if vi else
             ["📌 Many of you asked about " + ", ".join(f"“{t}”" for t in top) + ":"])
    for t in top:
        lines.append(f"• {t}: [{'trả lời ngắn của bạn' if vi else 'your short answer'}]")
    lines.append("Bạn còn thắc mắc gì thì để lại bình luận nhé!" if vi else "Anything else? Leave a comment!")
    return {"video_id": video_id, "text": "\n".join(lines), "themes": top, "kind": "template_draft",
            "based_on_comments": sum(themes[t] for t in top)}


# ------------------------------------------------------------------------------------ reply drafts
REPLY_TPL = {
    "vi": {"question": "Cảm ơn bạn đã hỏi! Về “{theme}”: [câu trả lời ngắn của bạn]. Nếu nhiều bạn quan tâm, mình sẽ làm hẳn một video về chủ đề này.",
           "confusion": "Cảm ơn bạn đã nói thật! Phần “{theme}” mình giải thích gọn lại thế này: [giải thích 1–2 câu]. Mình sẽ ghi chú để video sau rõ hơn.",
           "objection": "Cảm ơn bạn đã góp ý. Mình đã xem lại phần “{theme}”: [nguồn / điều chỉnh của bạn]. Nếu có nguồn khác, bạn gửi giúp mình nhé.",
           "request": "Ý tưởng hay! Mình đã ghi “{theme}” vào danh sách video sắp làm. [hẹn thời gian nếu có]",
           "praise": "Cảm ơn bạn rất nhiều, đọc bình luận này vui ghê! [một câu cá nhân, tuỳ bạn]"},
    "en": {"question": "Thanks for asking! About “{theme}”: [your short answer]. If enough of you want it, I'll make a full video on it.",
           "confusion": "Thanks for saying so! Here's “{theme}” in short: [1–2 sentence explanation]. I'll make it clearer next time.",
           "objection": "Thanks for the pushback. I re-checked “{theme}”: [your source / correction]. If you have another source, please share it.",
           "request": "Great idea! “{theme}” is now on my list of upcoming videos. [timing, if any]",
           "praise": "Thank you so much, this made my day! [a personal line, optional]"},
}
PLACEHOLDER = re.compile(r"\[[^\]]+\]")


def draft_replies(s: Session, ws_id: int, limit: int = 20) -> list[ReplyDraft]:
    ws = get_workspace(s, ws_id)
    lang = "vi" if _vi(ws.language) else "en"
    have = set(s.scalars(select(ReplyDraft.comment_id).where(ReplyDraft.workspace_id == ws_id)))
    rows = list(s.scalars(select(CommentRecord).where(CommentRecord.workspace_id == ws_id, CommentRecord.source == "own",
                                                      CommentRecord.creator_replied.is_(False),
                                                      CommentRecord.category.in_(tuple(REPLY_TPL[lang])))
                          .order_by(CommentRecord.like_count.desc(), CommentRecord.id)))
    out = []
    for r in rows:
        if r.id in have:
            continue
        theme = r.theme if r.theme and r.theme != "chung" and not r.theme.startswith("▶") else (r.video_title[:60] or "video")
        d = ReplyDraft(workspace_id=ws_id, comment_id=r.id, text=REPLY_TPL[lang][r.category].format(theme=theme))
        s.add(d)
        out.append(d)
        if len(out) >= limit:
            break
    s.commit()
    return out


def draft_out(s: Session, d: ReplyDraft) -> dict:
    c = s.get(CommentRecord, d.comment_id)
    return {"id": d.id, "text": d.text, "kind": d.kind, "status": d.status, "decided_by": d.decided_by,
            "has_placeholders": bool(PLACEHOLDER.search(d.text)),
            "comment": {"excerpt": c.excerpt, "kind": "exact_excerpt", "category": c.category, "theme": c.theme,
                        "likes": c.like_count, "video_id": c.youtube_video_id, "video_title": c.video_title,
                        "url": f"https://www.youtube.com/watch?v={c.youtube_video_id}&lc={c.youtube_comment_id}"} if c else None}


def update_draft(s: Session, ws_id: int, did: int, *, text: str | None, status: str | None, actor: str) -> ReplyDraft:
    d = get_scoped(s, ReplyDraft, did, ws_id)
    if text is not None:
        text = text.strip()
        if not text or len(text) > 2000:
            raise ValidationFailed("Nội dung trả lời 1–2000 ký tự", code="invalid_text")
        d.text, d.kind = text, "user" if d.kind == "template" else d.kind
        if d.status == "approved":
            d.status = "draft"                    # an edit after approval needs approval again
    if status is not None:
        if status not in ("draft", "approved", "done", "dismissed"):
            raise ValidationFailed("Trạng thái không hợp lệ", code="invalid_status")
        if status == "approved":
            if actor.strip().lower() in ("system", "scheduler", "ai", "bot", "automation"):
                raise ValidationFailed("Chỉ người dùng mới duyệt được câu trả lời", code="human_required")
            if PLACEHOLDER.search(d.text):
                raise ValidationFailed("Còn chỗ [ ... ] chưa điền. Sửa câu trả lời trước khi duyệt.", code="placeholders_left")
        if status == "done" and d.status != "approved":
            raise ValidationFailed("Duyệt câu trả lời trước khi đánh dấu đã trả lời", code="not_approved")
        d.status, d.decided_by = status, actor
    s.commit()
    return d


# ------------------------------------------------------------------------------------ own channel learning
def refresh_own_stats(s: Session, src: YouTubeData, ws_id: int) -> dict:
    ensure_not_paused(s)
    guard = QuotaGuard(s, ws_id, is_mock=src.is_mock)
    ch = own_channel(s, src, guard, ws_id)
    vids = _own_videos(s, src, guard, ch)
    s.commit()
    res = compute_learnings(s, ws_id)
    note = None if vids else ("Kênh chưa có video công khai nào, nên chưa có số liệu để học. Video riêng tư không đọc được "
                              "qua YouTube Data API; khi có video công khai, app tự cập nhật mỗi ngày.")
    return {"channel": ch.title, "videos": len(vids), "quota_units": guard.units_used, "learnings": res, "note": note}


def _latest_snap(s: Session, vid: int) -> VideoSnapshot | None:
    return s.scalar(select(VideoSnapshot).where(VideoSnapshot.video_id == vid).order_by(VideoSnapshot.captured_at.desc()).limit(1))


def own_video_rows(s: Session, ws_id: int) -> list[dict]:
    auth = active_authorization(s, ws_id)
    if auth is None:
        return []
    ch = s.scalar(select(YtChannel).where(YtChannel.youtube_channel_id == auth.youtube_channel_id))
    if ch is None:
        return []
    # link YouTube videos back to what the app produced (pillar / template / hook)
    links: dict[str, dict] = {}
    for job in s.scalars(select(PublishingJob).where(PublishingJob.workspace_id == ws_id, PublishingJob.youtube_video_id.is_not(None),
                                                     PublishingJob.action == "upload_private")):
        proj = s.scalar(select(ProductionProject).where(ProductionProject.package_id == job.package_id))
        idea = s.get(ContentIdea, proj.idea_id) if proj and proj.idea_id else None
        links[job.youtube_video_id] = {"package_id": job.package_id, "project_id": proj.id if proj else None,
                                       "pillar": idea.pillar if idea else None,
                                       "template_id": proj.template_id if proj else None,
                                       "idea_source": idea.source if idea else None}
    metrics = {m.youtube_video_id: m for m in s.scalars(select(OwnVideoMetric).where(OwnVideoMetric.workspace_id == ws_id)
                                                        .order_by(OwnVideoMetric.imported_at))}
    now = _now()
    rows = []
    for v in s.scalars(select(YtVideo).where(YtVideo.channel_id == ch.id)):
        snap = _latest_snap(s, v.id)
        vpd = an.views_per_day(snap.view_count if snap else None, v.published_at, now)
        m = metrics.get(v.youtube_video_id)
        rows.append({"video_id": v.youtube_video_id, "title": v.title, "published_at": v.published_at.isoformat() if v.published_at else None,
                     "format": v.format_candidate, "title_template": v.title_template,
                     "views": snap.view_count if snap else None, "likes": snap.like_count if snap else None,
                     "comments": snap.comment_count if snap else None, "views_per_day": vpd,
                     "ctr_percent": m.ctr_percent if m else None, "avg_percentage_viewed": m.avg_percentage_viewed if m else None,
                     "avg_view_duration_seconds": m.avg_view_duration_seconds if m else None,
                     "impressions": m.impressions if m else None, **links.get(v.youtube_video_id, {}),
                     "made_with_app": v.youtube_video_id in links, "is_mock": v.is_mock})
    base = median([r["views_per_day"] for r in rows if r["views_per_day"] is not None] or [0]) or None
    for r in rows:
        r["ratio_vs_channel_median"] = round(r["views_per_day"] / base, 2) if base and r["views_per_day"] is not None else None
    rows.sort(key=lambda r: r["published_at"] or "", reverse=True)
    return rows


def _conf(n: int) -> str:
    return "high" if n >= 8 else "medium" if n >= 4 else "low"


def compute_learnings(s: Session, ws_id: int) -> int:
    ws = get_workspace(s, ws_id)
    vi = _vi(ws.language)
    rows = [r for r in own_video_rows(s, ws_id) if r["ratio_vs_channel_median"] is not None]
    s.execute(delete(LearningInsight).where(LearningInsight.workspace_id == ws_id))
    if len(rows) < 3:
        s.commit()
        return 0
    from app.models_production import ProductionTemplate
    tnames = {t.id: t.name for t in s.scalars(select(ProductionTemplate).where(ProductionTemplate.workspace_id == ws_id))}
    dims = {"pillar": lambda r: r.get("pillar"), "format": lambda r: r.get("format"),
            "title_template": lambda r: r.get("title_template"),
            "template": lambda r: tnames.get(r.get("template_id")) if r.get("template_id") else None}
    fmt_label = {SHORT: "Shorts", LONG: "Video dài" if vi else "Long-form", "unknown": "?"}
    n = 0
    for dim, key in dims.items():
        groups: dict[str, list[dict]] = defaultdict(list)
        for r in rows:
            k = key(r)
            if k:
                groups[k].append(r)
        if len(groups) < 2 and dim != "template":
            continue                      # nothing to compare against
        for val, items in groups.items():
            if len(items) < 2:
                continue
            ratio = round(median(i["ratio_vs_channel_median"] for i in items), 2)
            ctrs = [i["ctr_percent"] for i in items if i["ctr_percent"] is not None]
            pcts = [i["avg_percentage_viewed"] for i in items if i["avg_percentage_viewed"] is not None]
            shown = fmt_label.get(val, val) if dim == "format" else val
            dim_vi = {"pillar": "Trụ cột", "format": "Định dạng", "title_template": "Kiểu tiêu đề", "template": "Mẫu sản xuất"}[dim]
            verdict = ("tốt hơn" if ratio >= 1.2 else "kém hơn" if ratio <= 0.8 else "ngang") if vi else \
                      ("above" if ratio >= 1.2 else "below" if ratio <= 0.8 else "in line with")
            stmt = (f"{dim_vi} “{shown}”: {len(items)} video, lượt xem/ngày trung vị {ratio}x mức chung của kênh ({verdict})."
                    if vi else f"{dim} “{shown}”: {len(items)} videos, median views/day {ratio}x the channel ({verdict}).")
            if ctrs:
                stmt += f" CTR trung vị {round(median(ctrs), 1)}%." if vi else f" Median CTR {round(median(ctrs), 1)}%."
            s.add(LearningInsight(workspace_id=ws_id, dimension=dim, value=str(val)[:200], videos=len(items), median_ratio=ratio,
                                  median_ctr=round(median(ctrs), 2) if ctrs else None,
                                  median_avg_pct=round(median(pcts), 2) if pcts else None, confidence=_conf(len(items)),
                                  statement=stmt, evidence=[{"video_id": i["video_id"], "title": i["title"],
                                                             "ratio": i["ratio_vs_channel_median"]} for i in items[:10]]))
            n += 1
    s.commit()
    return n


def learning_signals(s: Session, ws_id: int) -> dict[str, dict[str, float]]:
    """{dimension: {value: median_ratio}} for medium/high-confidence learnings only — used to rank ideas/templates."""
    out: dict[str, dict[str, float]] = defaultdict(dict)
    for li in s.scalars(select(LearningInsight).where(LearningInsight.workspace_id == ws_id,
                                                      LearningInsight.confidence.in_(("medium", "high")))):
        if li.median_ratio is not None:
            out[li.dimension][li.value] = li.median_ratio
    return dict(out)


def learning_out(s: Session, ws_id: int) -> dict:
    ws = get_workspace(s, ws_id)
    rows = own_video_rows(s, ws_id)
    ls = list(s.scalars(select(LearningInsight).where(LearningInsight.workspace_id == ws_id)
                        .order_by(LearningInsight.dimension, LearningInsight.median_ratio.desc())))
    auth = active_authorization(s, ws_id)
    vi = _vi(ws.language)
    return {"channel": {"id": auth.youtube_channel_id, "title": auth.channel_title, "is_mock": auth.is_mock} if auth else None,
            "videos": rows, "learnings": [{"dimension": l.dimension, "value": l.value, "videos": l.videos,
                                           "median_ratio": l.median_ratio, "median_ctr": l.median_ctr,
                                           "median_avg_pct": l.median_avg_pct, "confidence": l.confidence,
                                           "statement": l.statement, "evidence": l.evidence,
                                           "computed_at": l.computed_at.isoformat()} for l in ls],
            "min_videos_note": ("Cần ít nhất 3 video có số liệu để so sánh; mỗi nhóm cần ≥2 video. Độ tin cậy: <4 video = thấp, "
                                "4–7 = vừa, ≥8 = cao. Chỉ kết luận vừa/cao mới được dùng để xếp ưu tiên ý tưởng.") if vi else
                               "Needs ≥3 videos with data; each group ≥2. Only medium/high confidence learnings affect ranking.",
            "metrics_note": ("Lượt xem/like/bình luận lấy từ YouTube Data API. CTR, thời gian xem và tỉ lệ xem hết chỉ có trong "
                             "YouTube Studio: xuất file CSV ở Studio → Analytics → Advanced mode → Export rồi nhập vào đây.") if vi else
                            "CTR / watch time / retention come from a YouTube Studio CSV export (Analytics → Advanced mode → Export)."}


# ------------------------------------------------------------------------------------ Studio CSV import
CSV_COLS = {
    "video_id": ("content", "nội dung", "video", "video id"),
    "views": ("views", "lượt xem"),
    "impressions": ("impressions", "số lần hiển thị"),
    "ctr_percent": ("impressions click-through rate (%)", "tỷ lệ nhấp của số lần hiển thị (%)", "tỷ lệ nhấp (%)"),
    "watch_time_hours": ("watch time (hours)", "thời gian xem (giờ)"),
    "avg_view_duration_seconds": ("average view duration", "thời lượng xem trung bình"),
    "avg_percentage_viewed": ("average percentage viewed (%)", "tỷ lệ phần trăm đã xem trung bình (%)"),
    "subscribers_gained": ("subscribers gained", "subscribers", "người đăng ký", "số người đăng ký"),
}
_VID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def _num(v: str | None) -> float | None:
    if v is None:
        return None
    v = v.strip().replace(",", "").replace("%", "")
    if not v:
        return None
    if re.fullmatch(r"\d+:\d{2}(:\d{2})?", v):           # 0:01:23 or 1:23
        parts = [int(x) for x in v.split(":")]
        return float(sum(p * 60 ** i for i, p in enumerate(reversed(parts))))
    try:
        return float(v)
    except ValueError:
        return None


def import_studio_csv(s: Session, ws_id: int, data: bytes, period: str, actor: str) -> dict:
    get_workspace(s, ws_id)
    if len(data) > 5_000_000:
        raise ValidationFailed("File quá lớn (tối đa 5 MB)", code="file_too_large")
    text = data.decode("utf-8-sig", errors="replace")
    reader = csv.reader(io.StringIO(text))
    rows = list(reader)
    if not rows:
        raise ValidationFailed("File trống", code="empty_csv")
    head = [an.normalize_text(h).strip() for h in rows[0]]
    idx = {}
    for key, names in CSV_COLS.items():
        for i, h in enumerate(head):
            if h in names:
                idx[key] = i
                break
    if "video_id" not in idx:
        raise ValidationFailed("Không thấy cột 'Content' (mã video). Hãy xuất file theo từng video trong YouTube Studio.",
                               code="csv_missing_content")
    period = (period or "studio export").strip()[:60]
    n, skipped = 0, 0
    for r in rows[1:]:
        vid = (r[idx["video_id"]] if idx["video_id"] < len(r) else "").strip()
        if not _VID.match(vid):
            skipped += 1                                   # "Total" row etc.
            continue
        m = s.scalar(select(OwnVideoMetric).where(OwnVideoMetric.workspace_id == ws_id, OwnVideoMetric.youtube_video_id == vid,
                                                  OwnVideoMetric.period == period))
        if m is None:
            m = OwnVideoMetric(workspace_id=ws_id, youtube_video_id=vid, period=period)
            s.add(m)
        get = lambda k: _num(r[idx[k]]) if k in idx and idx[k] < len(r) else None  # noqa: E731
        m.views = int(get("views")) if get("views") is not None else None
        m.impressions = int(get("impressions")) if get("impressions") is not None else None
        m.ctr_percent = get("ctr_percent")
        m.watch_time_hours = get("watch_time_hours")
        m.avg_view_duration_seconds = int(get("avg_view_duration_seconds")) if get("avg_view_duration_seconds") is not None else None
        m.avg_percentage_viewed = get("avg_percentage_viewed")
        m.subscribers_gained = int(get("subscribers_gained")) if get("subscribers_gained") is not None else None
        m.imported_by, m.imported_at = actor, _now()
        n += 1
    s.commit()
    compute_learnings(s, ws_id)
    return {"imported": n, "skipped_rows": skipped, "columns_found": sorted(idx)}
