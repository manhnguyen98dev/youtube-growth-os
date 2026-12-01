"""YouTube Data API v3 — *public data* access (search, channels, videos, playlists, comments).

Two implementations share one interface and return the raw API item shapes, so parsing is
identical for real and mock data:

- RealYouTubeData: official API with an API key (no OAuth, no scraping, no cookies).
- MockYouTubeData: deterministic fake data for tests and offline demos. Records it creates are
  flagged is_mock=True everywhere they are stored.

Quota is NOT handled here; see app.services.quota (every call goes through QuotaGuard).
"""
from __future__ import annotations

import hashlib
import logging
import random
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import httpx

from app.errors import AppError, IntegrationNotConfigured

log = logging.getLogger("growth_os.youtube_data")
logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx INFO logs full URLs (with the key)

API = "https://www.googleapis.com/youtube/v3"

# Official quota costs (units) for the endpoints we use.
COST = {"search.list": 100, "channels.list": 1, "videos.list": 1, "playlistItems.list": 1, "commentThreads.list": 1}


class ProviderQuotaExceeded(AppError):
    """Google says the project's daily quota is gone. Never retried (spec §15)."""
    status_code = 429
    code = "youtube_provider_quota_exceeded"


class YouTubeApiError(AppError):
    status_code = 502
    code = "youtube_api_error"


class YouTubeData(Protocol):
    is_mock: bool

    def search_videos(self, *, q: str, region_code: str | None, relevance_language: str | None,
                      published_after: datetime | None, order: str, max_results: int) -> list[dict]: ...
    def list_channels(self, ids: list[str]) -> list[dict]: ...
    def channels_by_handle(self, handle: str) -> list[dict]: ...
    def list_videos(self, ids: list[str]) -> list[dict]: ...
    def playlist_video_ids(self, playlist_id: str, max_results: int) -> list[str]: ...
    def comment_threads(self, video_id: str, max_results: int) -> list[dict]: ...


def _rfc3339(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class RealYouTubeData:
    is_mock = False

    def __init__(self, api_key: str, *, timeout: float = 20.0, max_retries: int = 3,
                 transport: httpx.BaseTransport | None = None):
        if not api_key:
            raise IntegrationNotConfigured("YOUTUBE_API_KEY is not set")
        self._key = api_key
        self._max_retries = max_retries
        self._http = httpx.Client(base_url=API, timeout=timeout, transport=transport)

    def _get(self, path: str, params: dict[str, Any]) -> dict:
        params = {k: v for k, v in params.items() if v is not None}
        params["key"] = self._key
        delay = 1.0
        for attempt in range(self._max_retries + 1):
            try:
                r = self._http.get(path, params=params)
            except httpx.TransportError as e:
                if attempt >= self._max_retries:
                    raise YouTubeApiError(f"Network error calling YouTube {path}: {type(e).__name__}") from None
                time.sleep(delay)
                delay *= 2
                continue
            if r.status_code == 200:
                return r.json()
            reason, message = "", r.text[:300]
            try:
                err = r.json().get("error", {})
                message = err.get("message", message)
                reason = (err.get("errors") or [{}])[0].get("reason", "")
            except ValueError:
                pass
            if reason in ("quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded") and r.status_code == 403:
                raise ProviderQuotaExceeded(f"YouTube quota exceeded ({reason}). Not retrying until quota resets.",
                                            details={"reason": reason})
            if reason in ("keyInvalid", "accessNotConfigured", "forbidden") or (r.status_code == 400 and "API key" in message):
                raise IntegrationNotConfigured(f"YouTube API key rejected: {reason or message}")
            if reason == "commentsDisabled":
                return {"items": [], "_comments_disabled": True}
            if r.status_code >= 500 and attempt < self._max_retries:
                time.sleep(delay)
                delay *= 2
                continue
            raise YouTubeApiError(f"YouTube {path} failed: HTTP {r.status_code} {reason}".strip(),
                                  details={"status": r.status_code, "reason": reason})
        raise YouTubeApiError(f"YouTube {path} failed after retries")

    def search_videos(self, *, q, region_code, relevance_language, published_after, order, max_results):
        data = self._get("/search", {
            "part": "snippet", "type": "video", "q": q, "regionCode": region_code,
            "relevanceLanguage": relevance_language, "order": order, "maxResults": min(max_results, 50),
            "publishedAfter": _rfc3339(published_after) if published_after else None, "safeSearch": "none",
        })
        return data.get("items", [])

    def list_channels(self, ids):
        if not ids:
            return []
        data = self._get("/channels", {"part": "snippet,statistics,contentDetails,brandingSettings",
                                       "id": ",".join(ids[:50]), "maxResults": 50})
        return data.get("items", [])

    def channels_by_handle(self, handle):
        data = self._get("/channels", {"part": "snippet,statistics,contentDetails,brandingSettings",
                                       "forHandle": handle})
        return data.get("items", [])

    def list_videos(self, ids):
        if not ids:
            return []
        data = self._get("/videos", {"part": "snippet,statistics,contentDetails", "id": ",".join(ids[:50]),
                                     "maxResults": 50})
        return data.get("items", [])

    def playlist_video_ids(self, playlist_id, max_results):
        data = self._get("/playlistItems", {"part": "contentDetails", "playlistId": playlist_id,
                                            "maxResults": min(max_results, 50)})
        return [i["contentDetails"]["videoId"] for i in data.get("items", []) if i.get("contentDetails", {}).get("videoId")]

    def comment_threads(self, video_id, max_results):
        data = self._get("/commentThreads", {"part": "snippet,replies", "videoId": video_id, "order": "relevance",
                                             "textFormat": "plainText", "maxResults": min(max_results, 100)})
        return data.get("items", [])


# ---------------------------------------------------------------------------------------- mock
_TOPIC_WORDS = ["space", "black hole", "ancient", "history", "science", "ai", "money", "ocean", "planet",
                "brain", "mystery", "empire", "physics", "universe", "war", "robot"]
_TEMPLATES = ["Why {t} is stranger than you think", "Top 10 {t} facts", "How does {t} work?",
              "{t} explained in 5 minutes", "The secret of {t}...", "{t} vs {u}: which wins?",
              "What if {t} disappeared?", "The story of {t}", "{t} #shorts", "Nobody talks about {t}"]


@dataclass
class MockYouTubeData:
    """Deterministic: same query -> same channels/videos. `now` is fixed per instance."""

    is_mock: bool = True
    now: datetime = field(default_factory=lambda: datetime.now(UTC))
    channels_per_query: int = 8
    videos_per_channel: int = 16
    calls: list[tuple[str, dict]] = field(default_factory=list)
    view_multiplier: float = 1.0  # bump between refreshes to simulate growth
    fail_with: Exception | None = None
    _channels: dict[str, dict] = field(default_factory=dict)
    _videos: dict[str, dict] = field(default_factory=dict)
    _uploads: dict[str, list[str]] = field(default_factory=dict)

    def _rng(self, *parts: str) -> random.Random:
        return random.Random(int(hashlib.sha256("|".join(parts).encode()).hexdigest()[:12], 16))

    def _ensure_channel(self, cid: str, topic: str, lang: str | None) -> None:
        if cid in self._channels:
            return
        r = self._rng(cid)
        age_days = r.choice([20, 45, 75, 120, 400, 900, 2000])
        subs = r.choice([800, 5_000, 40_000, 250_000, 1_200_000])
        title = f"[MOCK] {topic.title()} {r.choice(['Lab', 'Daily', 'Explained', 'TV', 'Hub', 'Stories'])}"
        uploads = f"UU{cid[2:]}"
        self._channels[cid] = {
            "id": cid,
            "snippet": {"title": title, "description": f"Mock channel about {topic}.", "customUrl": f"@mock{cid[-6:].lower()}",
                        "publishedAt": _rfc3339(self.now - timedelta(days=age_days)), "country": r.choice(["US", "VN", None]),
                        "defaultLanguage": lang, "thumbnails": {"default": {"url": "https://example.invalid/c.jpg"}}},
            "statistics": {"subscriberCount": str(subs), "hiddenSubscriberCount": False, "viewCount": str(subs * 90),
                           "videoCount": str(self.videos_per_channel)},
            "contentDetails": {"relatedPlaylists": {"uploads": uploads}},
            "brandingSettings": {"channel": {"keywords": f'"{topic}" mock'}},
        }
        vids = []
        for i in range(self.videos_per_channel):
            vid = f"mv{hashlib.md5(f'{cid}{i}'.encode()).hexdigest()[:9]}"
            vr = self._rng(vid)
            other = vr.choice(_TOPIC_WORDS)
            tmpl = vr.choice(_TEMPLATES)
            t = tmpl.format(t=topic.title(), u=other.title())
            is_short = "#shorts" in t or vr.random() < 0.25
            dur = vr.randint(15, 59) if is_short else vr.randint(240, 1500)
            base = subs * vr.uniform(0.02, 0.4)
            if vr.random() < 0.12:
                base *= vr.uniform(5, 15)  # breakout
            pub = self.now - timedelta(days=vr.randint(1, min(age_days, 360)), hours=vr.randint(0, 23))
            self._videos[vid] = {
                "id": vid,
                "snippet": {"title": t, "description": f"About {topic}. #{topic.replace(' ', '')} #{other.replace(' ', '')}",
                            "publishedAt": _rfc3339(pub), "channelId": cid, "categoryId": "27",
                            "defaultAudioLanguage": lang, "liveBroadcastContent": "none",
                            "thumbnails": {"medium": {"url": "https://example.invalid/v.jpg"}},
                            **({"tags": [topic, other]} if vr.random() < 0.5 else {})},
                "contentDetails": {"duration": f"PT{dur // 60}M{dur % 60}S" if dur >= 60 else f"PT{dur}S"},
                "statistics": {"viewCount": str(int(base)), "likeCount": str(int(base * 0.03)),
                               **({"commentCount": str(int(base * 0.002))} if vr.random() < 0.9 else {})},
            }
            vids.append(vid)
        self._uploads[uploads] = vids

    def _maybe_fail(self):
        if self.fail_with:
            raise self.fail_with

    def search_videos(self, *, q, region_code, relevance_language, published_after, order, max_results):
        self.calls.append(("search.list", {"q": q, "region": region_code, "lang": relevance_language}))
        self._maybe_fail()
        r = self._rng("q", q.lower(), region_code or "")
        items = []
        cids = [f"UCmk{hashlib.md5(f'{q.lower()}{i}'.encode()).hexdigest()[:18]}" for i in range(self.channels_per_query)]
        for cid in cids:
            self._ensure_channel(cid, q, relevance_language)
        for cid in cids:
            for vid in r.sample(self._uploads[f"UU{cid[2:]}"], 3):
                v = self._videos[vid]
                items.append({"id": {"kind": "youtube#video", "videoId": vid},
                              "snippet": {"channelId": cid, "title": v["snippet"]["title"],
                                          "description": v["snippet"]["description"][:160],
                                          "channelTitle": self._channels[cid]["snippet"]["title"],
                                          "publishedAt": v["snippet"]["publishedAt"]}})
        return items[:max_results]

    def list_channels(self, ids):
        self.calls.append(("channels.list", {"n": len(ids)}))
        self._maybe_fail()
        out = []
        for i in ids:
            if i in self._channels:
                c = dict(self._channels[i])
                st = dict(c["statistics"])
                st["viewCount"] = str(int(int(st["viewCount"]) * self.view_multiplier))
                c["statistics"] = st
                out.append(c)
        return out

    def channels_by_handle(self, handle):
        self.calls.append(("channels.list", {"handle": handle}))
        self._maybe_fail()
        return [c for c in self._channels.values() if c["snippet"]["customUrl"].lower() == handle.lower()]

    def list_videos(self, ids):
        self.calls.append(("videos.list", {"n": len(ids)}))
        self._maybe_fail()
        out = []
        for i in ids:
            if i in self._videos:
                v = dict(self._videos[i])
                st = dict(v["statistics"])
                st["viewCount"] = str(int(int(st["viewCount"]) * self.view_multiplier))
                v["statistics"] = st
                out.append(v)
        return out

    def playlist_video_ids(self, playlist_id, max_results):
        self.calls.append(("playlistItems.list", {"playlist": playlist_id}))
        self._maybe_fail()
        return self._uploads.get(playlist_id, [])[:max_results]

    def comment_threads(self, video_id, max_results):
        self.calls.append(("commentThreads.list", {"video": video_id}))
        self._maybe_fail()
        v = self._videos.get(video_id)
        if not v:
            return []
        topic = v["snippet"]["title"].split()[0]
        texts = [f"How long did it take to research {topic}?", "Great video!", f"Can you make a part 2 about {topic}?",
                 "Why does nobody explain this in school?", "First", "What software do you use for the animations?"]
        return [{"id": f"c{video_id}{i}", "snippet": {"topLevelComment": {"snippet": {
            "textDisplay": t, "likeCount": 10 * (6 - i), "publishedAt": _rfc3339(self.now)}}, "totalReplyCount": 0}}
            for i, t in enumerate(texts[:max_results])]


_source: YouTubeData | None = None


def get_youtube_data() -> YouTubeData:
    """Real API when YOUTUBE_API_KEY is set (and YOUTUBE_DATA_PROVIDER != mock); otherwise mock."""
    global _source
    if _source is None:
        from app.config import get_settings
        s = get_settings()
        from app.services import secrets
        key = (s.youtube_api_key.get_secret_value() if s.youtube_api_key else "") or secrets.get("youtube_api_key") or ""
        if s.youtube_data_provider == "real" or (s.youtube_data_provider == "auto" and key):
            _source = RealYouTubeData(key)
        else:
            _source = MockYouTubeData()
    return _source


def set_youtube_data(src: YouTubeData | None) -> None:
    global _source
    _source = src
