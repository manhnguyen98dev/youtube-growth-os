"""YouTube gateway abstraction.

MockYouTubeGateway: deterministic, in-memory, used by tests and the demo. It is NOT a
real YouTube integration and every record it creates is flagged is_mock=True.

GoogleYouTubeGateway: official OAuth 2.0 (device flow, see google_oauth) + YouTube Data API v3.
Resumable private upload, thumbnail, read-back, status update. Every call is recorded in
`self.ledger` so the caller can write it to the persisted quota ledger.
"""
from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

import httpx

from app.errors import AppError, NotFound

UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
READONLY_SCOPE = "https://www.googleapis.com/auth/youtube.readonly"


@dataclass(frozen=True)
class ChannelInfo:
    channel_id: str
    title: str


@dataclass(frozen=True)
class AccountInfo:
    subject: str
    label: str
    channels: tuple[ChannelInfo, ...]
    scopes: tuple[str, ...] = (UPLOAD_SCOPE, READONLY_SCOPE)


@dataclass
class RemoteVideo:
    video_id: str
    channel_id: str
    title: str
    description: str
    tags: list[str]
    privacy_status: str
    publish_at: datetime | None = None
    upload_status: str | None = None
    failure_reason: str | None = None
    rejection_reason: str | None = None
    contains_synthetic_media: bool | None = None


class YouTubeGateway(Protocol):
    is_mock: bool

    def get_account(self, subject: str) -> AccountInfo: ...
    def upload_private(self, *, channel_id: str, title: str, description: str, tags: list[str],
                       video_asset_ref: str | None, **extra) -> str: ...
    def get_video(self, video_id: str, **extra) -> RemoteVideo: ...
    def set_visibility(self, video_id: str, *, privacy_status: str, publish_at: datetime | None, **extra) -> None: ...


MOCK_ACCOUNTS: dict[str, AccountInfo] = {
    "mock-google-sub-001": AccountInfo(
        subject="mock-google-sub-001",
        label="Mock Google account A (2 channels)",
        channels=(
            ChannelInfo("UCmockAAAAAAAAAAAAAAAAAA", "[MOCK] Khoa Học Dễ Hiểu"),
            ChannelInfo("UCmockBRANDACCOUNTAAAAAA", "[MOCK] Brand account phụ của A"),
        ),
    ),
    "mock-google-sub-002": AccountInfo(
        subject="mock-google-sub-002",
        label="Mock Google account B",
        channels=(ChannelInfo("UCmockBBBBBBBBBBBBBBBBBB", "[MOCK] History in 60 Seconds"),),
    ),
}


@dataclass
class MockYouTubeGateway:
    is_mock: bool = True
    videos: dict[str, RemoteVideo] = field(default_factory=dict)
    calls: list[tuple[str, dict]] = field(default_factory=list)
    _seq: itertools.count = field(default_factory=lambda: itertools.count(1))
    # Test hook: force read-back to report a different channel (simulates wrong destination).
    force_readback_channel: str | None = None

    def get_account(self, subject: str) -> AccountInfo:
        self.calls.append(("get_account", {"subject": subject}))
        try:
            return MOCK_ACCOUNTS[subject]
        except KeyError:
            raise NotFound(f"Mock account {subject!r} does not exist") from None

    def upload_private(self, *, channel_id, title, description, tags, video_asset_ref, **extra) -> str:
        self.calls.append(("upload_private", {"channel_id": channel_id, "title": title,
                                              **{k: v for k, v in extra.items() if k != "progress"}}))
        if extra.get("progress"):
            extra["progress"](1, 1)
        vid = f"mockvid{next(self._seq):05d}"
        self.videos[vid] = RemoteVideo(
            video_id=vid,
            channel_id=self.force_readback_channel or channel_id,
            title=title, description=description, tags=list(tags), privacy_status="private",
        )
        return vid

    def set_thumbnail(self, video_id: str, path, **extra) -> None:
        self.calls.append(("set_thumbnail", {"video_id": video_id}))

    def get_video(self, video_id: str, **extra) -> RemoteVideo:
        self.calls.append(("get_video", {"video_id": video_id}))
        if video_id not in self.videos:
            raise NotFound(f"Mock video {video_id} not found")
        return self.videos[video_id]

    def set_visibility(self, video_id, *, privacy_status, publish_at, **extra) -> None:
        self.calls.append(("set_visibility", {"video_id": video_id, "privacy_status": privacy_status,
                                              "publish_at": publish_at.isoformat() if publish_at else None}))
        v = self.get_video(video_id)
        v.privacy_status = privacy_status
        v.publish_at = publish_at

    def visibility_changes(self) -> list[dict]:
        return [c[1] for c in self.calls if c[0] == "set_visibility"]


API = "https://www.googleapis.com/youtube/v3"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3"
# Units per call (YouTube Data API v3 quota table).
COST = {"channels.list": 1, "videos.list": 1, "videos.insert": 1600, "videos.update": 50, "thumbnails.set": 50}
CHUNK = 8 * 1024 * 1024


class YouTubeUploadError(AppError):
    status_code = 502
    code = "youtube_upload_error"


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _parse(ts: str | None) -> datetime | None:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")) if ts else None


class GoogleYouTubeGateway:
    """Real YouTube Data API v3 with the user's own OAuth grant (one grant per Google account / brand channel)."""

    is_mock = False

    def __init__(self, transport: httpx.BaseTransport | None = None, token_fn=None):
        from app.integrations import google_oauth
        if token_fn is None:
            google_oauth.client()                      # raises IntegrationNotConfigured when missing
            token_fn = google_oauth.access_token
        self._token = token_fn
        self._transport = transport
        self.ledger: list[tuple[str, int, str]] = []   # (endpoint, units, outcome)

    def _h(self, timeout: float = 60) -> httpx.Client:
        return httpx.Client(timeout=timeout, transport=self._transport)

    def _call(self, endpoint: str, account: str, method: str, url: str, **kw) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self._token(account)}", **kw.pop("headers", {})}
        with self._h(kw.pop("timeout", 60)) as h:
            r = h.request(method, url, headers=headers, **kw)
        outcome = "ok" if r.status_code < 400 else ("quota_exceeded" if b"quotaExceeded" in r.content else "error")
        self.ledger.append((endpoint, COST.get(endpoint, 1), outcome))
        if r.status_code >= 400 and endpoint != "videos.insert.chunk":
            raise YouTubeUploadError(self._err(endpoint, r), details={"status": r.status_code})
        return r

    @staticmethod
    def _err(endpoint: str, r: httpx.Response) -> str:
        try:
            e = r.json().get("error", {})
            reason = (e.get("errors") or [{}])[0].get("reason") or e.get("status")
            msg = e.get("message") or ""
        except ValueError:
            reason, msg = r.status_code, r.text[:200]
        hints = {"quotaExceeded": "Hết quota YouTube API hôm nay (reset lúc 0h giờ Thái Bình Dương).",
                 "uploadLimitExceeded": "Kênh đã chạm giới hạn số video tải lên trong ngày.",
                 "youtubeSignupRequired": "Tài khoản Google này chưa tạo kênh YouTube.",
                 "forbidden": "YouTube từ chối thao tác này với kênh hiện tại."}
        return f"YouTube {endpoint} lỗi {r.status_code} ({reason}): {hints.get(reason, msg)}"

    # ---------------------------------------------------------------- reads
    def get_account(self, subject: str) -> AccountInfo:
        from app.integrations import google_oauth
        r = self._call("channels.list", subject, "GET", f"{API}/channels", params={"part": "snippet", "mine": "true"})
        chans = tuple(ChannelInfo(i["id"], i["snippet"]["title"]) for i in r.json().get("items", []))
        return AccountInfo(subject=subject, label=google_oauth.stored_email(subject) or "Tài khoản Google",
                           channels=chans, scopes=("https://www.googleapis.com/auth/youtube",))

    def get_video(self, video_id: str, *, account: str | None = None, **_) -> RemoteVideo:
        r = self._call("videos.list", account, "GET", f"{API}/videos", params={"part": "snippet,status", "id": video_id})
        items = r.json().get("items", [])
        if not items:
            raise NotFound(f"YouTube không tìm thấy video {video_id} (có thể đã bị xoá hoặc không thuộc tài khoản này)")
        v = items[0]
        sn, st = v.get("snippet", {}), v.get("status", {})
        return RemoteVideo(video_id=v["id"], channel_id=sn.get("channelId", ""), title=sn.get("title", ""),
                           description=sn.get("description", ""), tags=sn.get("tags", []),
                           privacy_status=st.get("privacyStatus", ""), publish_at=_parse(st.get("publishAt")),
                           upload_status=st.get("uploadStatus"), failure_reason=st.get("failureReason"),
                           rejection_reason=st.get("rejectionReason"),
                           contains_synthetic_media=st.get("containsSyntheticMedia"))

    # ---------------------------------------------------------------- writes
    def upload_private(self, *, channel_id: str, title: str, description: str, tags: list[str],
                       video_asset_ref: str | None, account: str | None = None, video_path: Path | None = None,
                       category_id: str | None = None, language: str | None = None, synthetic: bool = False,
                       progress=None, **_) -> str:
        if not video_path or not Path(video_path).exists():
            raise YouTubeUploadError("Không tìm thấy file video của gói này trên máy", code="video_file_missing")
        path = Path(video_path)
        size = path.stat().st_size
        lang = (language or "").split("-")[0] or None
        body = {"snippet": {"title": title, "description": description, "tags": tags,
                            "categoryId": category_id or "27",
                            **({"defaultLanguage": lang, "defaultAudioLanguage": lang} if lang else {})},
                "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False,
                           "containsSyntheticMedia": bool(synthetic), "embeddable": True, "license": "youtube"}}
        r = self._call("videos.insert", account, "POST", f"{UPLOAD}/videos",
                       params={"uploadType": "resumable", "part": "snippet,status"}, json=body,
                       headers={"X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"})
        session_url = r.headers.get("location")
        if not session_url:
            raise YouTubeUploadError("YouTube không trả về địa chỉ phiên tải lên")
        sent, attempts = 0, 0
        with open(path, "rb") as fh:
            while True:
                fh.seek(sent)
                chunk = fh.read(CHUNK)
                end = sent + len(chunk) - 1
                try:
                    with self._h(300) as h:
                        rr = h.put(session_url, content=chunk,
                                   headers={"Authorization": f"Bearer {self._token(account)}",
                                            "Content-Range": f"bytes {sent}-{end}/{size}" if chunk else f"bytes */{size}"})
                except httpx.TransportError:
                    rr = None
                if rr is not None and rr.status_code in (200, 201):
                    if progress:
                        progress(size, size)
                    return rr.json()["id"]
                if rr is not None and rr.status_code == 308:
                    rng = rr.headers.get("range")             # "bytes=0-N" = what YouTube already has
                    sent = int(rng.split("-")[1]) + 1 if rng else 0
                    attempts = 0
                    if progress:
                        progress(sent, size)
                    continue
                attempts += 1
                if rr is not None and rr.status_code < 500 and rr.status_code != 429:
                    raise YouTubeUploadError(self._err("videos.insert", rr))
                if attempts > 5:
                    raise YouTubeUploadError("Mất kết nối khi tải video lên YouTube (đã thử lại 5 lần)")
                time.sleep(min(2 ** attempts, 30))
                with self._h() as h:                      # ask YouTube how much it received, then resume
                    q = h.put(session_url, headers={"Authorization": f"Bearer {self._token(account)}",
                                                    "Content-Range": f"bytes */{size}"})
                if q.status_code in (200, 201):
                    return q.json()["id"]
                rng = q.headers.get("range") if q.status_code == 308 else None
                sent = int(rng.split("-")[1]) + 1 if rng else 0

    def set_thumbnail(self, video_id: str, path: Path, *, account: str | None = None, **_) -> None:
        path = Path(path)
        ctype = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
        self._call("thumbnails.set", account, "POST", f"{UPLOAD}/thumbnails/set",
                   params={"videoId": video_id, "uploadType": "media"}, content=path.read_bytes(),
                   headers={"Content-Type": ctype})

    def set_visibility(self, video_id: str, *, privacy_status: str, publish_at: datetime | None,
                       account: str | None = None, **_) -> None:
        r = self._call("videos.list", account, "GET", f"{API}/videos", params={"part": "status", "id": video_id})
        items = r.json().get("items", [])
        if not items:
            raise NotFound(f"YouTube không tìm thấy video {video_id}")
        cur = items[0]["status"]
        # videos.update replaces the whole status part: carry over every mutable field we are not changing.
        status = {k: cur[k] for k in ("embeddable", "license", "publicStatsViewable", "selfDeclaredMadeForKids",
                                      "containsSyntheticMedia") if k in cur}
        status["privacyStatus"] = privacy_status
        if publish_at is not None:
            status["publishAt"] = _iso(publish_at)
        self._call("videos.update", account, "PUT", f"{API}/videos", params={"part": "status"},
                   json={"id": video_id, "status": status})


_gateway: YouTubeGateway | None = None


def get_youtube_gateway() -> YouTubeGateway:
    global _gateway
    if _gateway is None:
        from app.config import get_settings
        from app.integrations import google_oauth
        provider = get_settings().youtube_provider
        if provider == "auto":
            provider = "google" if google_oauth.configured() else "mock"
        _gateway = MockYouTubeGateway() if provider == "mock" else GoogleYouTubeGateway()
    return _gateway


def set_youtube_gateway(gw: YouTubeGateway | None) -> None:
    global _gateway
    _gateway = gw
