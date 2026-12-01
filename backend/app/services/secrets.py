"""Shared integration credentials (one set for every workspace/channel).

Lookup order: environment variable (cloud/dev, CI) → OS credential store (Windows Credential Manager via
`keyring`) → dev-only fallback file (`data_dir/secrets.local.json`, chmod 600) when no OS store exists.
Values are never returned by the API, never logged and never stored in the database.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import UTC, datetime
from pathlib import Path

from app.config import get_settings
from app.errors import ValidationFailed

SERVICE = "YouTubeGrowthOS"
_lock = threading.Lock()

CATALOG: dict[str, dict] = {
    "youtube_api_key": {"label": "YouTube Data API key", "env": "YOUTUBE_API_KEY",
                        "used_for": "Nghiên cứu thị trường, đối thủ, kiểm tra từ khoá", "get_url": "https://console.cloud.google.com/apis/credentials"},
    "elevenlabs_api_key": {"label": "ElevenLabs API key", "env": "ELEVENLABS_API_KEY",
                           "used_for": "Giọng đọc AI cho video", "get_url": "https://elevenlabs.io/app/settings/api-keys"},
    "pexels_api_key": {"label": "Pexels API key", "env": "PEXELS_API_KEY",
                       "used_for": "Ảnh và video thật miễn phí (Pexels License)", "get_url": "https://www.pexels.com/api/"},
    "gemini_api_key": {"label": "Gemini API key", "env": "GEMINI_API_KEY",
                       "used_for": "AI viết nội dung, tạo ảnh/video (sau này)", "get_url": "https://aistudio.google.com/apikey"},
    "anthropic_api_key": {"label": "Claude API key", "env": "ANTHROPIC_API_KEY",
                          "used_for": "AI viết nội dung (sau này)", "get_url": "https://console.anthropic.com/settings/keys"},
    "google_oauth_client_id": {"label": "Google OAuth Client ID", "env": "GOOGLE_OAUTH_CLIENT_ID",
                               "used_for": "Kết nối kênh YouTube để tải video lên (loại client: TVs and Limited Input devices)",
                               "get_url": "https://console.cloud.google.com/auth/clients"},
    "google_oauth_client_secret": {"label": "Google OAuth Client Secret", "env": "GOOGLE_OAUTH_CLIENT_SECRET",
                                   "used_for": "Đi kèm Client ID ở trên", "get_url": "https://console.cloud.google.com/auth/clients"},
    "telegram_bot_token": {"label": "Telegram bot token", "env": "TELEGRAM_BOT_TOKEN",
                           "used_for": "Báo cáo hằng ngày (Milestone 8)", "get_url": "https://t.me/BotFather"},
}


def _os_keyring():
    try:
        import keyring
        from keyring.backends import fail
        kr = keyring.get_keyring()
        if isinstance(kr, fail.Keyring) or getattr(kr, "priority", 0) <= 0:
            return None
        return kr
    except Exception:  # noqa: BLE001
        return None


def _file() -> Path:
    return get_settings().data_dir / "secrets.local.json"


def _file_read() -> dict:
    try:
        return json.loads(_file().read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _file_write(d: dict) -> None:
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(d), "utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(f)


def store_kind() -> str:
    return "windows_credential_manager" if os.name == "nt" and _os_keyring() else ("os_keyring" if _os_keyring() else "local_file_dev_only")


def _stored(name: str) -> str | None:
    kr = _os_keyring()
    if kr:
        try:
            return kr.get_password(SERVICE, name)
        except Exception:  # noqa: BLE001
            return None
    return _file_read().get(name, {}).get("value")


def source(name: str) -> str | None:
    if os.environ.get(CATALOG[name]["env"]):
        return "environment"
    return "app_settings" if _stored(name) else None


def get(name: str) -> str | None:
    if name not in CATALOG:
        raise KeyError(name)
    return os.environ.get(CATALOG[name]["env"]) or _stored(name) or None


def set_secret(name: str, value: str) -> None:
    if name not in CATALOG:
        raise ValidationFailed("Không có loại key này", code="unknown_secret")
    value = (value or "").strip()
    if len(value) < 8 or len(value) > 500 or any(c.isspace() for c in value):
        raise ValidationFailed("Key không hợp lệ (8–500 ký tự, không có khoảng trắng)", code="invalid_secret")
    with _lock:
        kr = _os_keyring()
        if kr:
            kr.set_password(SERVICE, name, value)
        else:
            d = _file_read()
            d[name] = {"value": value, "updated_at": datetime.now(UTC).isoformat()}
            _file_write(d)
    _on_change(name)


def delete_secret(name: str) -> None:
    if name not in CATALOG:
        raise ValidationFailed("Không có loại key này", code="unknown_secret")
    with _lock:
        kr = _os_keyring()
        if kr:
            try:
                kr.delete_password(SERVICE, name)
            except Exception:  # noqa: BLE001
                pass
        else:
            d = _file_read()
            d.pop(name, None)
            _file_write(d)
    _on_change(name)


# ------------------------------------------------------------------ per-account OAuth tokens
# Refresh tokens live in the same OS store under "token:<key>"; never in the DB, never returned by the API.
def put_token(key: str, value: str) -> None:
    name = f"token:{key}"
    with _lock:
        kr = _os_keyring()
        if kr:
            kr.set_password(SERVICE, name, value)
        else:
            d = _file_read()
            d[name] = {"value": value, "updated_at": datetime.now(UTC).isoformat()}
            _file_write(d)


def get_token(key: str) -> str | None:
    return _stored(f"token:{key}")


def delete_token(key: str) -> None:
    name = f"token:{key}"
    with _lock:
        kr = _os_keyring()
        if kr:
            try:
                kr.delete_password(SERVICE, name)
            except Exception:  # noqa: BLE001
                pass
        else:
            d = _file_read()
            d.pop(name, None)
            _file_write(d)


def _on_change(name: str) -> None:
    if name.startswith("google_oauth"):
        from app.integrations import youtube
        youtube.set_youtube_gateway(None)
    if name == "youtube_api_key":
        from app.integrations import youtube_data
        youtube_data.set_youtube_data(None)       # rebuilt with the new key on next use


def masked(value: str | None) -> str | None:
    return None if not value else f"••••{value[-4:]}"


def status() -> list[dict]:
    out = []
    for name, meta in CATALOG.items():
        v = get(name)
        out.append({"name": name, "label": meta["label"], "used_for": meta["used_for"], "get_url": meta["get_url"],
                    "configured": bool(v), "source": source(name), "hint": masked(v), "env_var": meta["env"]})
    return out
