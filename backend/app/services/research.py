"""Milestone 2: competitor discovery, snapshots/refresh, outlier corpus and market analysis.

All numbers come from persisted public metadata/snapshots. Nothing here calls an AI model;
AI interpretation is a later, optional layer and is reported as `ai_status`.
"""
from __future__ import annotations

import logging
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.errors import AppError, Conflict, NotFound
from app.integrations.youtube_data import YouTubeData
from app.models import Job, JobStatus, Workspace, WorkspaceSetting
from app.models_research import (
    AudienceInsight,
    ChannelSnapshot,
    Competitor,
    CompetitorWatchlist,
    DiscoveryQuery,
    DiscoveryRun,
    MarketBrief,
    VideoSnapshot,
    YtChannel,
    YtVideo,
)
from app.services import analytics as an
from app.services.quota import QuotaBudgetExceeded, QuotaGuard
from app.services.scope import active_authorization, get_scoped, get_workspace
from app.services.system import ensure_not_paused

log = logging.getLogger("growth_os.research")

CHANNEL_CACHE = timedelta(hours=6)
UPLOADS_CACHE = timedelta(hours=12)
CLASSES = ("direct", "adjacent", "format_reference", "out_of_market")


def _now() -> datetime:
    return datetime.now(UTC)


def _int(v: Any) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def channel_url(c: YtChannel) -> str:
    return f"https://www.youtube.com/channel/{c.youtube_channel_id}"


def video_url(v: YtVideo) -> str:
    return f"https://www.youtube.com/watch?v={v.youtube_video_id}"


# ------------------------------------------------------------------------------- upserts
def upsert_channel(s: Session, item: dict, *, is_mock: bool, now: datetime | None = None) -> YtChannel:
    now = now or _now()
    sn, st = item.get("snippet", {}), item.get("statistics", {})
    c = s.scalar(select(YtChannel).where(YtChannel.youtube_channel_id == item["id"]))
    if c is None:
        c = YtChannel(youtube_channel_id=item["id"], first_seen_at=now, is_mock=is_mock, title="")
        s.add(c)
    c.title = (sn.get("title") or "")[:300]
    c.description = sn.get("description") or ""
    c.custom_url = sn.get("customUrl")
    c.country = sn.get("country")
    c.default_language = sn.get("defaultLanguage")
    c.published_at = an.parse_rfc3339(sn.get("publishedAt"))
    c.thumbnail_url = ((sn.get("thumbnails") or {}).get("default") or {}).get("url")
    c.uploads_playlist_id = ((item.get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads")
    c.hidden_subscriber_count = bool(st.get("hiddenSubscriberCount"))
    c.keywords = ((item.get("brandingSettings") or {}).get("channel") or {}).get("keywords")
    c.last_fetched_at = now
    s.flush()
    s.add(ChannelSnapshot(channel_id=c.id, captured_at=now,
                          subscriber_count=None if c.hidden_subscriber_count else _int(st.get("subscriberCount")),
                          total_views=_int(st.get("viewCount")), video_count=_int(st.get("videoCount")),
                          source="mock" if is_mock else "youtube_data_api_v3"))
    return c


def upsert_video(s: Session, item: dict, channel: YtChannel, *, is_mock: bool, now: datetime | None = None) -> YtVideo:
    now = now or _now()
    sn, st, cd = item.get("snippet", {}), item.get("statistics", {}), item.get("contentDetails", {})
    v = s.scalar(select(YtVideo).where(YtVideo.youtube_video_id == item["id"]))
    if v is None:
        v = YtVideo(youtube_video_id=item["id"], channel_id=channel.id, first_seen_at=now, is_mock=is_mock, title="")
        s.add(v)
    v.title = (sn.get("title") or "")[:300]
    v.description = sn.get("description") or ""
    v.published_at = an.parse_rfc3339(sn.get("publishedAt"))
    v.duration_iso = cd.get("duration")
    v.duration_seconds = an.parse_iso8601_duration(cd.get("duration"))
    v.live_broadcast_content = sn.get("liveBroadcastContent")
    fg = an.classify_format(v.duration_seconds, v.title, v.description, v.live_broadcast_content)
    v.format_candidate, v.format_confidence, v.format_reason = fg.candidate, fg.confidence, fg.reason[:300]
    v.tags = sn.get("tags")  # stays None when the API does not expose tags
    v.hashtags = an.extract_hashtags(v.title, v.description)[:30]
    v.title_template = an.classify_title(v.title)
    v.category_id = sn.get("categoryId")
    v.default_language = sn.get("defaultLanguage")
    v.default_audio_language = sn.get("defaultAudioLanguage")
    thumbs = sn.get("thumbnails") or {}
    v.thumbnail_url = (thumbs.get("medium") or thumbs.get("default") or {}).get("url")
    v.last_fetched_at = now
    s.flush()
    s.add(VideoSnapshot(video_id=v.id, captured_at=now, view_count=_int(st.get("viewCount")),
                        like_count=_int(st.get("likeCount")), comment_count=_int(st.get("commentCount")),
                        source="mock" if is_mock else "youtube_data_api_v3"))
    return v


def _batches(ids: list[str], n: int = 50):
    for i in range(0, len(ids), n):
        yield ids[i:i + n]


def _fetch_channels(s, src, guard, ids: list[str], *, force=False) -> dict[str, YtChannel]:
    now = _now()
    have = {c.youtube_channel_id: c for c in s.scalars(select(YtChannel).where(YtChannel.youtube_channel_id.in_(ids)))} if ids else {}
    need = [i for i in ids if force or i not in have or now - have[i].last_fetched_at > CHANNEL_CACHE]
    for b in _batches(need):
        for item in guard.call("channels.list", lambda b=b: src.list_channels(b)):
            have[item["id"]] = upsert_channel(s, item, is_mock=src.is_mock, now=now)
    s.commit()
    return have


def _fetch_videos(s, src, guard, ids: list[str], channels: dict[str, YtChannel]) -> list[YtVideo]:
    out = []
    now = _now()
    for b in _batches(list(dict.fromkeys(ids))):
        for item in guard.call("videos.list", lambda b=b: src.list_videos(b)):
            ch = channels.get(item["snippet"]["channelId"])
            if ch is None:
                continue
            out.append(upsert_video(s, item, ch, is_mock=src.is_mock, now=now))
    s.commit()
    return out


def _fetch_uploads(s, src, guard, ch: YtChannel, max_videos: int, *, force=False) -> list[str]:
    if not ch.uploads_playlist_id:
        return []
    if not force and ch.videos_fetched_at and _now() - ch.videos_fetched_at < UPLOADS_CACHE:
        return []
    ids = guard.call("playlistItems.list", lambda: src.playlist_video_ids(ch.uploads_playlist_id, max_videos))
    ch.videos_fetched_at = _now()
    return ids


# ------------------------------------------------------------------------------- classification
def seed_tokens(queries: list[str]) -> set[str]:
    toks: set[str] = set()
    for q in queries:
        toks.update(an.match_tokens(q))
    return toks


def classify_competitor(ws: Workspace, ch: YtChannel, videos: list[YtVideo], queries: list[str],
                        search_hits: int) -> tuple[str, float, dict]:
    toks = seed_tokens(queries)
    titles = [v.title for v in videos]
    matched = [t for t in titles if toks & an.match_tokens(t)]
    ratio = len(matched) / len(titles) if titles else 0.0
    langs = Counter((v.default_audio_language or v.default_language or "").split("-")[0].lower() for v in videos)
    langs.pop("", None)
    lang = langs.most_common(1)[0][0] if langs else (ch.default_language or "").split("-")[0].lower() or None
    lang_source = "video_language_fields" if langs else ("channel_default_language" if lang else None)
    if not lang:
        lang = an.guess_language(titles + [ch.description or ""])
        lang_source = "heuristic_text" if lang else None
    ws_lang = ws.language.split("-")[0].lower()
    fmt = Counter(v.format_candidate for v in videos)
    if lang and lang != ws_lang:
        cls = "out_of_market"
    elif ratio >= 0.4:
        cls = "direct"
    elif ratio >= 0.15:
        cls = "adjacent"
    else:
        cls = "format_reference"
    score = round(min(ratio, 1.0) * 0.7 + min(search_hits / 5, 1.0) * 0.3, 3)
    rationale = {
        "rule": "rules_v1: language mismatch -> out_of_market; topic-match >= 40% -> direct; >= 15% -> adjacent; else format_reference",
        "topic_match_ratio": round(ratio, 3), "videos_checked": len(titles), "seed_tokens": sorted(toks)[:30],
        "matched_title_examples": matched[:5], "channel_language": lang, "language_source": lang_source,
        "workspace_language": ws_lang, "channel_country_self_declared": ch.country,
        "workspace_market": ws.market_country, "search_hits": search_hits, "format_mix": dict(fmt),
        "note": "Region filter on search is not proof of the channel's audience geography.",
    }
    return cls, score, rationale


# ------------------------------------------------------------------------------- runs
def _start_run(s: Session, ws_id: int, run_type: str, params: dict, trigger: str, is_mock: bool) -> tuple[DiscoveryRun, Job]:
    if s.scalar(select(DiscoveryRun).where(DiscoveryRun.workspace_id == ws_id, DiscoveryRun.status == "running",
                                           DiscoveryRun.started_at > _now() - timedelta(hours=1))):
        raise Conflict("Another research run is already running for this workspace", code="run_in_progress")
    run = DiscoveryRun(workspace_id=ws_id, run_type=run_type, params=params, trigger=trigger, is_mock=is_mock)
    job = Job(workspace_id=ws_id, job_type=run_type, status=JobStatus.running, attempts=1, started_at=_now(),
              payload={"trigger": trigger})
    s.add_all([run, job])
    s.commit()
    job.payload = {"trigger": trigger, "run_id": run.id}
    s.commit()
    return run, job


def _finish_run(s: Session, run: DiscoveryRun, job: Job, guard: QuotaGuard, status: str, error: str | None = None) -> None:
    s.rollback()  # discard any half-written rows from a failure; ledger rows are already committed
    run = s.get(DiscoveryRun, run.id)
    job = s.get(Job, job.id)
    run.status = status
    run.error = error
    run.quota_units_used = guard.units_used
    run.finished_at = _now()
    job.status = JobStatus.succeeded if status in ("succeeded", "partial") else JobStatus.failed
    job.last_error = error
    job.finished_at = run.finished_at
    s.commit()


def _seed_topics(s: Session, ws_id: int) -> list[str]:
    row = s.scalar(select(WorkspaceSetting).where(WorkspaceSetting.workspace_id == ws_id, WorkspaceSetting.key == "seed_topics"))
    vals = row.value if row and isinstance(row.value, list) else []
    return [str(v).strip() for v in vals if str(v).strip()]


@dataclass
class DiscoverParams:
    queries: list[str] | None = None
    max_queries: int = 3
    channels_per_run: int = 12
    videos_per_channel: int = 30
    published_within_days: int = 365
    order: str = "relevance"


def discover_competitors(s: Session, src: YouTubeData, ws_id: int, p: DiscoverParams, trigger: str = "manual") -> DiscoveryRun:
    ensure_not_paused(s)
    ws = get_workspace(s, ws_id)
    queries = [q.strip() for q in (p.queries or _seed_topics(s, ws_id)) if q.strip()][: p.max_queries]
    if not queries:
        raise AppError("Workspace has no seed topics. Add seed topics (or pass queries) first.", code="no_seed_topics")
    run, job = _start_run(s, ws_id, "competitor_discovery", {**p.__dict__, "queries": queries}, trigger, src.is_mock)
    guard = QuotaGuard(s, ws_id, is_mock=src.is_mock)
    own = active_authorization(s, ws_id)
    own_id = own.youtube_channel_id if own else None
    hits: Counter[str] = Counter()
    matched: dict[str, list[str]] = defaultdict(list)
    search_video_ids: list[str] = []
    status, error = "succeeded", None
    try:
        published_after = _now() - timedelta(days=p.published_within_days) if p.published_within_days else None
        for q in queries:
            items = guard.call("search.list", lambda q=q: src.search_videos(
                q=q, region_code=ws.market_country, relevance_language=ws.language.split("-")[0],
                published_after=published_after, order=p.order, max_results=50))
            vids = [i["id"]["videoId"] for i in items if i.get("id", {}).get("videoId")]
            cids = [i["snippet"]["channelId"] for i in items if i.get("snippet", {}).get("channelId")]
            s.add(DiscoveryQuery(workspace_id=ws_id, run_id=run.id, query=q, region_code=ws.market_country,
                                 relevance_language=ws.language.split("-")[0], order=p.order,
                                 published_after=published_after, result_video_ids=vids,
                                 result_channel_ids=list(dict.fromkeys(cids)), quota_cost=100))
            s.commit()
            search_video_ids += vids
            for c in cids:
                if c != own_id:
                    hits[c] += 1
                    if q not in matched[c]:
                        matched[c].append(q)
        top = [c for c, _ in hits.most_common(p.channels_per_run)]
        channels = _fetch_channels(s, src, guard, top)
        upload_ids: list[str] = []
        for cid in top:
            ch = channels.get(cid)
            if ch:
                upload_ids += _fetch_uploads(s, src, guard, ch, p.videos_per_channel)
        s.commit()
        search_in_top = [v for v in search_video_ids]  # videos from search results of top channels get fetched too
        _fetch_videos(s, src, guard, upload_ids + search_in_top, channels)
    except QuotaBudgetExceeded as e:
        status, error = "partial", e.message
    except Exception as e:  # noqa: BLE001 — recorded on the run, then re-raised
        _finish_run(s, run, job, guard, "failed", f"{type(e).__name__}: {e}")
        raise
    created = updated = 0
    for cid in [c for c, _ in hits.most_common(p.channels_per_run)]:
        ch = s.scalar(select(YtChannel).where(YtChannel.youtube_channel_id == cid))
        if ch is None:
            continue
        vids = list(s.scalars(select(YtVideo).where(YtVideo.channel_id == ch.id).order_by(YtVideo.published_at.desc()).limit(50)))
        cls, score, rationale = classify_competitor(ws, ch, vids, queries, hits[cid])
        comp = s.scalar(select(Competitor).where(Competitor.workspace_id == ws_id, Competitor.channel_id == ch.id))
        if comp is None:
            comp = Competitor(workspace_id=ws_id, channel_id=ch.id, source="search", discovered_by_run_id=run.id)
            s.add(comp)
            created += 1
        else:
            updated += 1
        if comp.classification_source != "user":
            comp.classification = cls
        comp.rationale = rationale
        comp.relevance_score = score
        comp.search_hits = max(comp.search_hits or 0, hits[cid])
        comp.matched_queries = list(dict.fromkeys((comp.matched_queries or []) + matched[cid]))
    s.commit()
    run = s.get(DiscoveryRun, run.id)
    run.stats = {"queries": len(queries), "channels_found": len(hits), "competitors_created": created,
                 "competitors_updated": updated, "search_videos": len(search_video_ids)}
    s.commit()
    _finish_run(s, run, job, guard, status, error)
    return s.get(DiscoveryRun, run.id)


def add_manual_competitor(s: Session, src: YouTubeData, ws_id: int, ref: str, classification: str | None) -> Competitor:
    ws = get_workspace(s, ws_id)
    guard = QuotaGuard(s, ws_id, is_mock=src.is_mock)
    ref = ref.strip()
    if "youtube.com/" in ref:
        ref = ref.rstrip("/").split("/")[-1]
    if ref.startswith("@"):
        items = guard.call("channels.list", lambda: src.channels_by_handle(ref))
    else:
        items = guard.call("channels.list", lambda: src.list_channels([ref]))
    if not items:
        raise NotFound(f"YouTube channel {ref!r} not found")
    ch = upsert_channel(s, items[0], is_mock=src.is_mock)
    own = active_authorization(s, ws_id)
    if own and own.youtube_channel_id == ch.youtube_channel_id:
        raise Conflict("This is the workspace's own channel, not a competitor", code="own_channel")
    ids = _fetch_uploads(s, src, guard, ch, 30, force=True)
    _fetch_videos(s, src, guard, ids, {ch.youtube_channel_id: ch})
    vids = list(s.scalars(select(YtVideo).where(YtVideo.channel_id == ch.id)))
    cls, score, rationale = classify_competitor(ws, ch, vids, _seed_topics(s, ws_id), 0)
    comp = s.scalar(select(Competitor).where(Competitor.workspace_id == ws_id, Competitor.channel_id == ch.id))
    if comp is None:
        comp = Competitor(workspace_id=ws_id, channel_id=ch.id, source="manual")
        s.add(comp)
    comp.status = "watching"
    comp.rationale = rationale
    comp.relevance_score = score
    if classification:
        comp.classification, comp.classification_source = classification, "user"
    else:
        comp.classification = cls
    s.commit()
    return comp


def refresh_competitors(s: Session, src: YouTubeData, ws_id: int, *, only_watching: bool = False,
                        trigger: str = "manual") -> DiscoveryRun:
    """New snapshots for competitor channels + their known videos, and pick up new uploads."""
    ensure_not_paused(s)
    get_workspace(s, ws_id)
    q = select(Competitor).where(Competitor.workspace_id == ws_id, Competitor.status != "dismissed")
    if only_watching:
        q = q.where(Competitor.status == "watching")
    comps = list(s.scalars(q))
    run, job = _start_run(s, ws_id, "competitor_refresh", {"only_watching": only_watching, "competitors": len(comps)},
                          trigger, src.is_mock)
    guard = QuotaGuard(s, ws_id, is_mock=src.is_mock)
    status, error = "succeeded", None
    n_videos = 0
    try:
        ids = [c.channel.youtube_channel_id for c in comps]
        channels = _fetch_channels(s, src, guard, ids, force=True)
        vid_ids: list[str] = []
        for c in comps:
            ch = channels.get(c.channel.youtube_channel_id)
            if not ch:
                continue
            vid_ids += _fetch_uploads(s, src, guard, ch, 30, force=True)
            vid_ids += list(s.scalars(select(YtVideo.youtube_video_id).where(YtVideo.channel_id == ch.id)
                                      .order_by(YtVideo.published_at.desc()).limit(50)))
        n_videos = len(_fetch_videos(s, src, guard, vid_ids, channels))
        for wl in s.scalars(select(CompetitorWatchlist).where(CompetitorWatchlist.workspace_id == ws_id)):
            wl.last_refreshed_at = _now()
        s.commit()
    except QuotaBudgetExceeded as e:
        status, error = "partial", e.message
    except Exception as e:  # noqa: BLE001
        _finish_run(s, run, job, guard, "failed", f"{type(e).__name__}: {e}")
        raise
    run = s.get(DiscoveryRun, run.id)
    run.stats = {"channels_refreshed": len(comps), "videos_refreshed": n_videos}
    s.commit()
    _finish_run(s, run, job, guard, status, error)
    return s.get(DiscoveryRun, run.id)


# ------------------------------------------------------------------------------- corpus
def _latest_video_snaps(s: Session, video_ids: list[int]) -> dict[int, VideoSnapshot]:
    if not video_ids:
        return {}
    sub = (select(VideoSnapshot.video_id, func.max(VideoSnapshot.id).label("mid"))
           .where(VideoSnapshot.video_id.in_(video_ids)).group_by(VideoSnapshot.video_id).subquery())
    rows = s.scalars(select(VideoSnapshot).join(sub, VideoSnapshot.id == sub.c.mid))
    return {r.video_id: r for r in rows}


def _latest_channel_snaps(s: Session, channel_ids: list[int]) -> dict[int, ChannelSnapshot]:
    if not channel_ids:
        return {}
    sub = (select(ChannelSnapshot.channel_id, func.max(ChannelSnapshot.id).label("mid"))
           .where(ChannelSnapshot.channel_id.in_(channel_ids)).group_by(ChannelSnapshot.channel_id).subquery())
    return {r.channel_id: r for r in s.scalars(select(ChannelSnapshot).join(sub, ChannelSnapshot.id == sub.c.mid))}


def corpus(s: Session, ws_id: int, classes: tuple[str, ...] = ("direct", "adjacent"),
           now: datetime | None = None) -> list[dict]:
    """Every video of this workspace's (non-dismissed) competitors with normalized performance."""
    now = now or _now()
    comps = list(s.scalars(select(Competitor).where(Competitor.workspace_id == ws_id, Competitor.status != "dismissed",
                                                    Competitor.classification.in_(classes))))
    by_ch = {c.channel_id: c for c in comps}
    vids = list(s.scalars(select(YtVideo).where(YtVideo.channel_id.in_(list(by_ch)))))
    vs = _latest_video_snaps(s, [v.id for v in vids])
    cs = _latest_channel_snaps(s, list(by_ch))
    perf = [an.VideoPerf(key=v.youtube_video_id, channel_key=str(v.channel_id), format=v.format_candidate,
                         views=vs[v.id].view_count if v.id in vs else None, published_at=v.published_at,
                         subscribers=cs[v.channel_id].subscriber_count if v.channel_id in cs else None) for v in vids]
    metrics = an.outlier_metrics(perf, now)
    rows = []
    for v in vids:
        snap = vs.get(v.id)
        ch = by_ch[v.channel_id].channel
        m = metrics[v.youtube_video_id]
        like_ratio = (round(snap.like_count / snap.view_count, 4)
                      if snap and snap.like_count is not None and snap.view_count else None)
        rows.append({
            "video_id": v.youtube_video_id, "url": video_url(v), "title": v.title, "channel_id": ch.youtube_channel_id,
            "channel_title": ch.title, "competitor_id": by_ch[v.channel_id].id,
            "classification": by_ch[v.channel_id].classification,
            "published_at": v.published_at.isoformat() if v.published_at else None,
            "age_days": (now - v.published_at).days if v.published_at else None,
            "duration_seconds": v.duration_seconds, "format": v.format_candidate, "format_confidence": v.format_confidence,
            "format_reason": v.format_reason, "title_template": v.title_template, "hashtags": v.hashtags,
            "tags_available": v.tags is not None, "tags": v.tags,
            "views": snap.view_count if snap else None, "likes": snap.like_count if snap else None,
            "comments": snap.comment_count if snap else None,
            "approx_like_view_ratio": like_ratio, "snapshot_at": snap.captured_at.isoformat() if snap else None,
            "thumbnail_url": v.thumbnail_url, "is_mock": v.is_mock, **m,
        })
    return rows


# ------------------------------------------------------------------------------- market analysis
def _pct(n: int, d: int) -> float | None:
    return round(n / d * 100, 1) if d else None


def _median(xs: list[float]) -> float | None:
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 2) if xs else None


def _p(xs: list[float], q: float) -> float | None:
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    return round(xs[min(len(xs) - 1, int(q * (len(xs) - 1) + 0.5))], 2)


def _format_block(rows: list[dict]) -> dict:
    vpd = [r["views_per_day"] for r in rows]
    return {"videos": len(rows), "median_views_per_day": _median(vpd), "p75_views_per_day": _p(vpd, 0.75),
            "median_duration_seconds": _median([r["duration_seconds"] for r in rows]),
            "outliers": sum(1 for r in rows if r["is_outlier"]),
            "channels": len({r["channel_id"] for r in rows})}


def _ex(r: dict) -> dict:
    return {"video_id": r["video_id"], "title": r["title"], "url": r["url"], "channel": r["channel_title"],
            "views": r["views"], "views_per_day": r["views_per_day"], "ratio": r["ratio_vs_channel_median"],
            "format": r["format"], "published_at": r["published_at"]}


def _pillars(rows: list[dict], ranked: list[an.TermStat], lang: str | None, max_pillars: int = 7) -> list[dict]:
    """Greedy grouping: highest-ranked terms become candidate pillars if they cover >= 3 not-yet-covered
    videos from >= 2 channels. Naming/interpretation is left to AI or the user."""
    term_rows: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        for t in an.title_terms(r["title"], lang):
            term_rows[t].append(r)
    covered: set[str] = set()
    out = []
    for ts in ranked:
        rs = [r for r in term_rows.get(ts.term, []) if r["video_id"] not in covered]
        if len(rs) < 3 or len({r["channel_id"] for r in rs}) < 2:
            continue
        if any(ts.term in p["term"] or p["term"] in ts.term for p in out):
            continue
        covered.update(r["video_id"] for r in rs)
        rs.sort(key=lambda r: -(r["ratio_vs_channel_median"] or 0))
        fm = Counter(r["format"] for r in rs)
        out.append({"term": ts.term, "videos": len(rs), "channels": len({r["channel_id"] for r in rs}),
                    "median_ratio": _median([r["ratio_vs_channel_median"] for r in rs]),
                    "outliers": sum(1 for r in rs if r["is_outlier"]), "format_mix": dict(fm),
                    "examples": [_ex(r) for r in rs[:4]], "kind": "computed_candidate"})
        if len(out) >= max_pillars:
            break
    return out


def _opportunities(rows: list[dict], fmt: str, now: datetime, lang: str | None) -> list[dict]:
    sub = [r for r in rows if r["format"] == fmt]
    items = [(r["video_id"], r["channel_id"], an.title_terms(r["title"], lang), r["ratio_vs_channel_median"]) for r in sub]
    ranked = an.rank_terms(items, min_channels=2, limit=25, min_videos=3)
    by_term: dict[str, list[dict]] = defaultdict(list)
    for r in sub:
        for t in an.title_terms(r["title"], lang):
            by_term[t].append(r)
    out = []
    for ts in ranked:
        rs = by_term[ts.term]
        recent = sum(1 for r in rs if r["age_days"] is not None and r["age_days"] <= 90)
        med = ts.median_ratio
        perf = min(max((med or 0) - 1, 0) / 4, 1.0) * 40           # ratio 1x -> 0, 5x+ -> 40
        breadth = min(ts.channels / 5, 1.0) * 20                     # proven across channels
        outl = min(ts.outlier_videos / 3, 1.0) * 20                  # repeat outliers, not one-off
        supply = (1 - min(recent / 15, 1.0)) * 20                    # fewer recent uploads = less saturated
        conf = "medium" if ts.videos >= 6 and med is not None else "low"
        out.append({
            "term": ts.term, "format": fmt, "score": round(perf + breadth + outl + supply, 1),
            "components": {"performance_lift": round(perf, 1), "breadth_channels": round(breadth, 1),
                           "repeat_outliers": round(outl, 1), "low_recent_supply": round(supply, 1)},
            "evidence": {"videos": ts.videos, "channels": ts.channels, "outlier_videos": ts.outlier_videos,
                         "median_ratio": med, "uploads_last_90d": recent},
            "examples": [_ex(r) for r in sorted(rs, key=lambda r: -(r["ratio_vs_channel_median"] or 0))[:3]],
            "confidence": conf,
        })
    out.sort(key=lambda o: -o["score"])
    return out[:12]


def analyze_market(s: Session, src: YouTubeData, ws_id: int, *, include_comments: bool = True,
                   comment_videos: int = 5, trigger: str = "manual") -> MarketBrief:
    ensure_not_paused(s)
    ws = get_workspace(s, ws_id)
    now = _now()
    rows = corpus(s, ws_id, now=now)
    if not rows:
        raise AppError("No competitor videos yet. Run competitor discovery first.", code="empty_corpus")
    run, job = _start_run(s, ws_id, "market_analysis", {"include_comments": include_comments}, trigger, src.is_mock)
    guard = QuotaGuard(s, ws_id, is_mock=src.is_mock)
    try:
        payload, insights = _build_brief(s, src, guard, ws, rows, now, include_comments, comment_videos)
    except Exception as e:  # noqa: BLE001
        _finish_run(s, run, job, guard, "failed", f"{type(e).__name__}: {e}")
        raise
    brief = MarketBrief(workspace_id=ws_id, run_id=run.id, region_code=ws.market_country, language=ws.language,
                        corpus={"videos": len(rows), "channels": len({r["channel_id"] for r in rows}),
                                "oldest_video": min((r["published_at"] for r in rows if r["published_at"]), default=None),
                                "newest_video": max((r["published_at"] for r in rows if r["published_at"]), default=None),
                                "is_mock": any(r["is_mock"] for r in rows)},
                        payload=payload, ai_status="not_configured", generated_at=now)
    s.add(brief)
    s.flush()
    for ins in insights:
        s.add(AudienceInsight(workspace_id=ws_id, brief_id=brief.id, region_code=ws.market_country,
                              language=ws.language, retrieved_at=now, **ins))
    s.commit()
    run = s.get(DiscoveryRun, run.id)
    run.stats = {"brief_id": brief.id, "videos": len(rows), "insights": len(insights)}
    s.commit()
    _finish_run(s, run, job, guard, "succeeded")
    return s.get(MarketBrief, brief.id)


def _build_brief(s, src, guard, ws, rows, now, include_comments, comment_videos):
    lang = ws.language
    shorts = [r for r in rows if r["format"] == "short_candidate"]
    longs = [r for r in rows if r["format"] == "long_form_candidate"]
    unknown = [r for r in rows if r["format"] == "unknown"]
    comps = list(s.scalars(select(Competitor).where(Competitor.workspace_id == ws.id, Competitor.status != "dismissed")))
    cs = _latest_channel_snaps(s, [c.channel_id for c in comps])

    # market structure (last 90 days of uploads, views/day share by channel)
    recent = [r for r in rows if r["age_days"] is not None and r["age_days"] <= 90]
    share: Counter[str] = Counter()
    for r in recent:
        share[r["channel_title"]] += r["views_per_day"] or 0
    hhi = an.herfindahl(list(share.values()))
    tot = sum(share.values()) or 1
    leaders = [{"channel": k, "share_pct": round(v / tot * 100, 1)} for k, v in share.most_common(5)]

    # channel ages / cadence
    comp_rows = []
    for c in comps:
        age = an.channel_age(c.channel.published_at, now)
        pubs = [datetime.fromisoformat(r["published_at"]) for r in rows if r["channel_id"] == c.channel.youtube_channel_id and r["published_at"]]
        cad = an.upload_cadence(pubs, now)
        snap = cs.get(c.channel_id)
        comp_rows.append({"competitor_id": c.id, "channel": c.channel.title, "url": channel_url(c.channel),
                          "classification": c.classification, "age_days": age.days, "is_new_channel": age.is_new,
                          "subscribers": snap.subscriber_count if snap else None,
                          "uploads_per_week": cad["per_week"], "relevance": c.relevance_score,
                          "median_views_per_day": _median([r["views_per_day"] for r in rows if r["channel_id"] == c.channel.youtube_channel_id]),
                          "topic_match_ratio": (c.rationale or {}).get("topic_match_ratio")})
    direct = [c for c in comp_rows if c["classification"] == "direct"]
    shortlist = sorted(direct or comp_rows, key=lambda c: (-(c["relevance"] or 0), -(c["median_views_per_day"] or 0)))[:8]

    # title templates per format
    def templates(sub):
        g: dict[str, list[dict]] = defaultdict(list)
        for r in sub:
            g[r["title_template"] or "statement"].append(r)
        return sorted([{"template": k, "videos": len(v), "median_ratio": _median([r["ratio_vs_channel_median"] for r in v]),
                        "outliers": sum(1 for r in v if r["is_outlier"]), "example": _ex(max(v, key=lambda r: r["ratio_vs_channel_median"] or 0))}
                       for k, v in g.items()], key=lambda t: (-(t["median_ratio"] or 0), -t["videos"]))

    term_items = [(r["video_id"], r["channel_id"], an.title_terms(r["title"], lang), r["ratio_vs_channel_median"]) for r in rows]
    ranked_terms = an.rank_terms(term_items, min_channels=2, limit=40)
    tag_items = [(r["video_id"], r["channel_id"], r["hashtags"], r["ratio_vs_channel_median"]) for r in rows]
    ranked_tags = an.rank_terms(tag_items, min_channels=2, limit=20)

    # evergreen vs trend-sensitive (heuristic on where outliers sit in time)
    outl = [r for r in rows if r["is_outlier"]]
    old_out = sum(1 for r in outl if (r["age_days"] or 0) > 180)
    new_out = sum(1 for r in outl if r["age_days"] is not None and r["age_days"] <= 60)
    if len(outl) < 4:
        mix_label = "insufficient_data"
    elif old_out / len(outl) >= 0.5:
        mix_label = "evergreen_leaning"
    elif new_out / len(outl) >= 0.5:
        mix_label = "trend_leaning"
    else:
        mix_label = "mixed"

    # search-led vs recommendation-led (heuristic on title templates)
    search_t = {"how_to", "question", "how_it_works"}
    rec_t = {"curiosity_gap", "list", "case_study", "statement", "comparison", "promise"}
    s_rows = [r for r in rows if r["title_template"] in search_t]
    r_rows = [r for r in rows if r["title_template"] in rec_t]

    payload: dict[str, Any] = {
        "disclaimer": ("Tính từ dữ liệu công khai của YouTube về các kênh đối thủ bên dưới. Quốc gia/ngôn ngữ là bộ lọc tìm kiếm, "
                       "không phải vị trí thật của khán giả. Lượt xem là số công khai tại thời điểm chụp. Chưa dùng AI; "
                       "mục gắn nhãn 'heuristic' là suy luận theo quy tắc."),
        "market": {"region_code": ws.market_country, "language": ws.language, "strategy": ws.content_strategy},
        "format_mix": {"short_candidate": _format_block(shorts), "long_form_candidate": _format_block(longs),
                       "unknown": {"videos": len(unknown)},
                       "share_pct": {"short_candidate": _pct(len(shorts), len(rows)),
                                     "long_form_candidate": _pct(len(longs), len(rows))},
                       "note": "Format is a candidate label from duration + #shorts signal; benchmarks are kept separate."},
        "saturation": {"recent_uploads_90d": len(recent), "channels_active_90d": len(share), "hhi": hhi,
                       "concentration": an.concentration_label(hhi), "leaders_by_views_per_day": leaders,
                       "new_channels_le_90d": sum(1 for c in comp_rows if c["is_new_channel"]),
                       "median_uploads_per_week": _median([c["uploads_per_week"] for c in comp_rows])},
        "topic_mix": {"label": mix_label, "kind": "heuristic", "outliers": len(outl),
                      "outliers_older_than_180d": old_out, "outliers_last_60d": new_out},
        "intent_mix": {"kind": "heuristic",
                       "search_led_candidates": {"videos": len(s_rows), "median_ratio": _median([r["ratio_vs_channel_median"] for r in s_rows])},
                       "recommendation_led_candidates": {"videos": len(r_rows), "median_ratio": _median([r["ratio_vs_channel_median"] for r in r_rows])},
                       "note": "Chỉ suy ra từ kiểu tiêu đề; YouTube không công bố nguồn traffic của kênh khác."},
        "title_templates": {"short_candidate": templates(shorts), "long_form_candidate": templates(longs)},
        "top_terms": [t.__dict__ for t in ranked_terms[:25]],
        "top_hashtags": [t.__dict__ for t in ranked_tags[:15]],
        "content_pillars": _pillars(rows, ranked_terms, lang),
        "opportunities": {"short_candidate": _opportunities(rows, "short_candidate", now, lang),
                          "long_form_candidate": _opportunities(rows, "long_form_candidate", now, lang),
                          "formula": "Điểm = hiệu suất vượt trội (40) + nhiều kênh cùng thắng (20) + outlier lặp lại (20) + ít cạnh tranh gần đây (20); cần ≥ 3 video từ ≥ 2 kênh"},
        "outliers": {"short_candidate": [_ex(r) for r in sorted([r for r in shorts if r["is_outlier"]], key=lambda r: -r["ratio_vs_channel_median"])[:10]],
                     "long_form_candidate": [_ex(r) for r in sorted([r for r in longs if r["is_outlier"]], key=lambda r: -r["ratio_vs_channel_median"])[:10]],
                     "formula": an.OUTLIER_FORMULA},
        "competitor_shortlist": shortlist,
        "competitors": comp_rows,
        "ai": {"status": "not_configured", "note": "Thêm ANTHROPIC_API_KEY hoặc GEMINI_API_KEY để có thêm giả thuyết AI (được gắn nhãn riêng)."},
    }

    insights: list[dict] = []
    # computed insights (clearly labelled as computed, with evidence)
    for fmt, blk in (("short_candidate", payload["format_mix"]["short_candidate"]),
                     ("long_form_candidate", payload["format_mix"]["long_form_candidate"])):
        if blk["videos"]:
            insights.append({"insight_type": "format_benchmark", "kind": "computed", "source": "youtube_public_metadata",
                             "confidence": "medium" if blk["videos"] >= 30 else "low",
                             "statement": f"{fmt}: {blk['videos']} videos from {blk['channels']} channels, median "
                                          f"{blk['median_views_per_day']} views/day, {blk['outliers']} outliers.",
                             "evidence": [blk]})
    for t in payload["title_templates"]["long_form_candidate"][:2] + payload["title_templates"]["short_candidate"][:2]:
        if t["median_ratio"] and t["videos"] >= 3:
            insights.append({"insight_type": "format_preference", "kind": "computed", "source": "youtube_public_metadata",
                             "confidence": "low", "evidence": [t["example"]],
                             "statement": f"Title template '{t['template']}' ({t['videos']} videos) has median "
                                          f"{t['median_ratio']}x the channel baseline."})
    # observed audience questions from public comments on top outliers
    comment_meta = {"fetched_videos": 0, "comments": 0, "disabled": 0, "questions_detected": 0}
    questions: list[dict] = []
    if include_comments:
        top = sorted([r for r in rows if r["ratio_vs_channel_median"]], key=lambda r: -r["ratio_vs_channel_median"])[:comment_videos]
        for r in top:
            try:
                items = guard.call("commentThreads.list", lambda r=r: src.comment_threads(r["video_id"], 50))
            except QuotaBudgetExceeded:
                break
            comment_meta["fetched_videos"] += 1
            if not items:
                comment_meta["disabled"] += 1
            for it in items:
                sn = it["snippet"]["topLevelComment"]["snippet"]
                text = (sn.get("textDisplay") or sn.get("textOriginal") or "").strip()
                comment_meta["comments"] += 1
                if an.is_audience_question(text, lang):
                    questions.append({"insight_type": "audience_question", "kind": "observed",
                                     "source": "youtube_public_comments", "confidence": "low",
                                     "statement": text[:400],
                                     "evidence": [{"video_id": r["video_id"], "video_url": r["url"], "video_title": r["title"],
                                                   "likes": sn.get("likeCount"), "comment_published_at": sn.get("publishedAt")}]})
    comment_meta["questions_detected"] = len(questions)
    questions.sort(key=lambda q: -(q["evidence"][0]["likes"] or 0))
    insights += questions[:20]
    payload["comments"] = {**comment_meta, "retention": "Chỉ lưu 20 bình luận dạng câu hỏi nhiều like nhất (nội dung + số like) làm lời khán giả quan sát được."}
    return payload, insights


# ------------------------------------------------------------------------------- reads
def competitor_detail(s: Session, ws_id: int, comp_id: int) -> dict:
    c = get_scoped(s, Competitor, comp_id, ws_id)
    now = _now()
    snaps = list(s.scalars(select(ChannelSnapshot).where(ChannelSnapshot.channel_id == c.channel_id).order_by(ChannelSnapshot.captured_at)))
    rows = [r for r in corpus(s, ws_id, classes=CLASSES, now=now) if r["competitor_id"] == c.id]
    rows.sort(key=lambda r: r["published_at"] or "", reverse=True)
    age = an.channel_age(c.channel.published_at, now)
    pubs = [datetime.fromisoformat(r["published_at"]) for r in rows if r["published_at"]]
    return {
        "competitor": competitor_row(s, c),
        "channel": {"youtube_channel_id": c.channel.youtube_channel_id, "title": c.channel.title, "url": channel_url(c.channel),
                    "description": c.channel.description, "country_self_declared": c.channel.country,
                    "created_at": c.channel.published_at.isoformat() if c.channel.published_at else None,
                    "age_days": age.days, "age_status": age.status, "is_new_channel": age.is_new,
                    "keywords": c.channel.keywords, "is_mock": c.channel.is_mock},
        "snapshots": [{"captured_at": x.captured_at.isoformat(), "subscribers": x.subscriber_count,
                       "total_views": x.total_views, "video_count": x.video_count} for x in snaps],
        "growth": {"subscribers": an.growth_windows([(x.captured_at, x.subscriber_count) for x in snaps], now),
                   "total_views": an.growth_windows([(x.captured_at, x.total_views) for x in snaps], now),
                   "acceleration_views": an.acceleration([(x.captured_at, x.total_views) for x in snaps])},
        "cadence": an.upload_cadence(pubs, now),
        "format_benchmarks": {"short_candidate": _format_block([r for r in rows if r["format"] == "short_candidate"]),
                              "long_form_candidate": _format_block([r for r in rows if r["format"] == "long_form_candidate"])},
        "videos": rows,
        "outlier_formula": an.OUTLIER_FORMULA,
    }


def competitor_row(s: Session, c: Competitor) -> dict:
    snap = _latest_channel_snaps(s, [c.channel_id]).get(c.channel_id)
    age = an.channel_age(c.channel.published_at)
    n_videos = s.scalar(select(func.count()).select_from(YtVideo).where(YtVideo.channel_id == c.channel_id))
    return {"id": c.id, "workspace_id": c.workspace_id, "classification": c.classification,
            "classification_source": c.classification_source, "status": c.status, "source": c.source,
            "watchlist_id": c.watchlist_id, "relevance_score": c.relevance_score, "search_hits": c.search_hits,
            "matched_queries": c.matched_queries, "rationale": c.rationale,
            "channel": {"youtube_channel_id": c.channel.youtube_channel_id, "title": c.channel.title,
                        "url": channel_url(c.channel), "thumbnail_url": c.channel.thumbnail_url,
                        "created_at": c.channel.published_at.isoformat() if c.channel.published_at else None,
                        "age_days": age.days, "is_new_channel": age.is_new, "is_mock": c.channel.is_mock,
                        "subscribers": snap.subscriber_count if snap else None,
                        "subscribers_hidden": c.channel.hidden_subscriber_count,
                        "total_views": snap.total_views if snap else None,
                        "video_count": snap.video_count if snap else None,
                        "videos_collected": n_videos,
                        "snapshot_at": snap.captured_at.isoformat() if snap else None},
            "added_at": c.added_at.isoformat()}


def delete_workspace_research(s: Session, ws_id: int) -> None:  # retention helper (used by tests/admin)
    for m in (AudienceInsight, MarketBrief, Competitor, CompetitorWatchlist, DiscoveryQuery, DiscoveryRun):
        s.execute(delete(m).where(m.workspace_id == ws_id))
    s.commit()
