"""YouTube gateway abstraction.

MockYouTubeGateway: deterministic, in-memory, used by tests and the demo. It is NOT a
real YouTube integration and every record it creates is flagged is_mock=True.

GoogleYouTubeGateway: placeholder for the official OAuth 2.0 + YouTube Data API v3
flow (Milestone 6). It refuses to run until it is implemented and verified with the
user's own OAuth client and an authorized channel.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from app.errors import IntegrationNotConfigured, NotFound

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


class YouTubeGateway(Protocol):
    is_mock: bool

    def get_account(self, subject: str) -> AccountInfo: ...
    def upload_private(self, *, channel_id: str, title: str, description: str, tags: list[str],
                       video_asset_ref: str | None) -> str: ...
    def get_video(self, video_id: str) -> RemoteVideo: ...
    def set_visibility(self, video_id: str, *, privacy_status: str, publish_at: datetime | None) -> None: ...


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

    def upload_private(self, *, channel_id, title, description, tags, video_asset_ref) -> str:
        self.calls.append(("upload_private", {"channel_id": channel_id, "title": title}))
        vid = f"mockvid{next(self._seq):05d}"
        self.videos[vid] = RemoteVideo(
            video_id=vid,
            channel_id=self.force_readback_channel or channel_id,
            title=title, description=description, tags=list(tags), privacy_status="private",
        )
        return vid

    def get_video(self, video_id: str) -> RemoteVideo:
        self.calls.append(("get_video", {"video_id": video_id}))
        if video_id not in self.videos:
            raise NotFound(f"Mock video {video_id} not found")
        return self.videos[video_id]

    def set_visibility(self, video_id, *, privacy_status, publish_at) -> None:
        self.calls.append(("set_visibility", {"video_id": video_id, "privacy_status": privacy_status,
                                              "publish_at": publish_at.isoformat() if publish_at else None}))
        v = self.get_video(video_id)
        v.privacy_status = privacy_status
        v.publish_at = publish_at

    def visibility_changes(self) -> list[dict]:
        return [c[1] for c in self.calls if c[0] == "set_visibility"]


class GoogleYouTubeGateway:
    """Not implemented in Milestone 1 — blocked until the user provides an OAuth client."""

    is_mock = False

    def __init__(self, *_, **__):
        raise IntegrationNotConfigured(
            "Real YouTube OAuth/upload is not implemented or verified yet (Milestone 6). "
            "Set YOUTUBE_PROVIDER=mock, or provide GOOGLE_OAUTH_CLIENT_ID/SECRET when Milestone 6 lands.",
        )


_gateway: YouTubeGateway | None = None


def get_youtube_gateway() -> YouTubeGateway:
    global _gateway
    if _gateway is None:
        from app.config import get_settings
        provider = get_settings().youtube_provider
        _gateway = MockYouTubeGateway() if provider == "mock" else GoogleYouTubeGateway()
    return _gateway


def set_youtube_gateway(gw: YouTubeGateway | None) -> None:
    global _gateway
    _gateway = gw
