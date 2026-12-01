"""ElevenLabs text-to-speech (official REST API v1). Uses the app's own API key (Settings or ELEVENLABS_API_KEY).
Every call spends the user's credits, so callers cache by (voice, model, text) and never retry blindly."""
from __future__ import annotations

from pathlib import Path

import httpx

from app.errors import AppError, IntegrationNotConfigured

BASE = "https://api.elevenlabs.io"
DEFAULT_MODEL = "eleven_v4"
# preference when the channel did not pick a model; only models that support the channel language are used
MODEL_PREFERENCE = ["eleven_v4", "eleven_v3", "eleven_multilingual_v2", "eleven_turbo_v2_5", "eleven_flash_v2_5"]
MODELS = [  # fallback list when /v1/models cannot be read
    {"id": "eleven_v4", "label": "Eleven v4", "languages": [], "max_characters": 100000},
    {"id": "eleven_v3", "label": "Eleven v3", "languages": [], "max_characters": 5000},
    {"id": "eleven_multilingual_v2", "label": "Multilingual v2", "languages": [], "max_characters": 10000},
]


def pick_model(models: list[dict], lang: str | None, wanted: str | None = None) -> dict | None:
    """The wanted model if it supports `lang`, else the best supporting model by MODEL_PREFERENCE."""
    lang = (lang or "en").split("-")[0].lower()
    ok = {m["id"]: m for m in models if not m.get("languages") or lang in m["languages"]}
    if wanted and wanted in ok:
        return ok[wanted]
    for mid in MODEL_PREFERENCE:
        if mid in ok:
            return ok[mid]
    return next(iter(ok.values()), None)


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

    def models(self) -> list[dict]:
        out = []
        for m in self._req("GET", "/v1/models").json():
            if not m.get("can_do_text_to_speech"):
                continue
            out.append({"id": m["model_id"], "label": m.get("name") or m["model_id"],
                        "languages": [l["language_id"] for l in m.get("languages", [])],
                        "max_characters": m.get("max_characters_request_subscribed_user") or 5000})
        return out

    def tts_timed(self, voice_id: str, text: str, out: Path, model_id: str, language_code: str | None = None) -> dict:
        """Whole text in one request (natural intonation) + per-character timing for exact section boundaries."""
        import base64
        body: dict = {"text": text, "model_id": model_id}
        if language_code:
            body["language_code"] = language_code
        r = self._req("POST", f"/v1/text-to-speech/{voice_id}/with-timestamps", params={"output_format": "mp3_44100_128"}, json=body)
        d = r.json()
        audio = base64.b64decode(d.get("audio_base64") or "")
        if len(audio) < 200:
            raise ElevenLabsError("ElevenLabs trả về file âm thanh rỗng")
        out.write_bytes(audio)
        al = d.get("alignment") or {}
        return {"request_id": r.headers.get("request-id"), "characters": len(text),
                "character_cost": r.headers.get("character-cost"),
                "starts": al.get("character_start_times_seconds") or [], "ends": al.get("character_end_times_seconds") or []}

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
