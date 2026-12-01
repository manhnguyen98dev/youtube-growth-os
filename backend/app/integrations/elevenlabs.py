"""ElevenLabs text-to-speech (official REST API v1). Uses the app's own API key (Settings or ELEVENLABS_API_KEY).
Every call spends the user's credits, so callers cache by (voice, model, text) and never retry blindly."""
from __future__ import annotations

from pathlib import Path

import httpx

from app.errors import AppError, IntegrationNotConfigured

BASE = "https://api.elevenlabs.io"
DEFAULT_MODEL = "eleven_multilingual_v2"
MODELS = [
    {"id": "eleven_multilingual_v2", "label": "Multilingual v2 (chất lượng cao, có tiếng Việt)"},
    {"id": "eleven_turbo_v2_5", "label": "Turbo v2.5 (nhanh, rẻ hơn)"},
    {"id": "eleven_flash_v2_5", "label": "Flash v2.5 (nhanh nhất)"},
]


class ElevenLabsError(AppError):
    status_code = 502
    code = "elevenlabs_error"


class ElevenLabsClient:
    is_mock = False

    def __init__(self, key: str, timeout: float = 120):
        self.key = key
        self.timeout = timeout

    def _req(self, method: str, path: str, **kw) -> httpx.Response:
        try:
            r = httpx.request(method, BASE + path, headers={"xi-api-key": self.key}, timeout=self.timeout, **kw)
        except httpx.HTTPError as e:
            raise ElevenLabsError(f"Không kết nối được ElevenLabs: {type(e).__name__}") from e
        if r.status_code == 401:
            raise ElevenLabsError("ElevenLabs từ chối key (401). Kiểm tra lại key trong Cài đặt.", code="elevenlabs_unauthorized")
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail")
                msg = detail.get("message") if isinstance(detail, dict) else str(detail)
            except ValueError:
                msg = r.text[:200]
            raise ElevenLabsError(f"ElevenLabs lỗi {r.status_code}: {msg}", details={"status": r.status_code})
        return r

    def subscription(self) -> dict:
        d = self._req("GET", "/v1/user/subscription").json()
        return {"tier": d.get("tier"), "character_count": d.get("character_count"), "character_limit": d.get("character_limit"),
                "next_reset_unix": d.get("next_character_count_reset_unix")}

    def voices(self) -> list[dict]:
        d = self._req("GET", "/v1/voices").json()
        return [{"voice_id": v["voice_id"], "name": v.get("name"), "category": v.get("category"),
                 "labels": v.get("labels") or {}, "preview_url": v.get("preview_url")} for v in d.get("voices", [])]

    def tts(self, voice_id: str, text: str, out: Path, model_id: str = DEFAULT_MODEL, language_code: str | None = None) -> dict:
        body: dict = {"text": text, "model_id": model_id}
        if language_code and model_id != "eleven_multilingual_v2":
            body["language_code"] = language_code
        r = self._req("POST", f"/v1/text-to-speech/{voice_id}", params={"output_format": "mp3_44100_128"}, json=body)
        if not r.content or len(r.content) < 200:
            raise ElevenLabsError("ElevenLabs trả về file âm thanh rỗng")
        out.write_bytes(r.content)
        return {"request_id": r.headers.get("request-id"), "characters": len(text),
                "character_cost": r.headers.get("character-cost")}


_override: ElevenLabsClient | None = None


def set_client(c) -> None:
    global _override
    _override = c


def get_client() -> ElevenLabsClient:
    if _override is not None:
        return _override
    from app.services import secrets
    key = secrets.get("elevenlabs_api_key")
    if not key:
        raise IntegrationNotConfigured("Chưa có ElevenLabs API key. Thêm trong Cài đặt.", code="elevenlabs_not_configured")
    return ElevenLabsClient(key)


def configured() -> bool:
    from app.services import secrets
    return _override is not None or bool(secrets.get("elevenlabs_api_key"))
