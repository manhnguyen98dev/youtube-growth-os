"""Integration settings: shared credentials (never returned) + per-workspace voice."""
from __future__ import annotations

import re

from typing import Annotated

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_actor, get_session, require_local_token
from app.errors import IntegrationNotConfigured, ValidationFailed
from app.integrations import elevenlabs, stock_media
from app.models import WorkspaceSetting
from app.services import production, secrets
from app.services.scope import get_workspace

DB = Annotated[Session, Depends(get_session)]
Actor = Annotated[str, Depends(current_actor)]
write = [Depends(require_local_token)]
router = APIRouter(prefix="/api")


class SecretIn(BaseModel):
    value: str = Field(min_length=8, max_length=500)


class VoiceIn(BaseModel):
    voice_id: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9]+$")
    voice_name: str | None = Field(default=None, max_length=120)
    model_id: str | None = None


@router.get("/settings/integrations")
def integrations() -> dict:
    return {"store": secrets.store_kind(), "items": secrets.status()}


@router.put("/settings/integrations/{name}", dependencies=write)
def put_secret(name: str, body: SecretIn) -> dict:
    secrets.set_secret(name, body.value)
    return {"store": secrets.store_kind(), "items": secrets.status()}


@router.delete("/settings/integrations/{name}", dependencies=write)
def del_secret(name: str) -> dict:
    secrets.delete_secret(name)
    return {"store": secrets.store_kind(), "items": secrets.status()}


@router.post("/settings/integrations/{name}/test", dependencies=write)
def test_secret(name: str) -> dict:
    """Cheap, read-only check that the key works. Never spends generation credits."""
    if name not in secrets.CATALOG:
        raise ValidationFailed("Không có loại key này", code="unknown_secret")
    key = secrets.get(name)
    if not key:
        return {"name": name, "ok": False, "message": "Chưa có key"}
    try:
        if name == "elevenlabs_api_key":
            sub = elevenlabs.ElevenLabsClient(key, timeout=20).subscription()
            used, lim = sub.get("character_count"), sub.get("character_limit")
            return {"name": name, "ok": True, "message": f"Gói {sub.get('tier')}: đã dùng {used}/{lim} ký tự trong kỳ", "detail": sub}
        if name == "pexels_api_key":
            n = len(stock_media.Pexels(key).search("earth", page=1))
            return {"name": name, "ok": True, "message": f"Pexels trả về {n} ảnh cho truy vấn thử"}
        if name == "youtube_api_key":
            r = httpx.get("https://www.googleapis.com/youtube/v3/i18nRegions", params={"part": "snippet", "hl": "vi", "key": key}, timeout=20)
            ok = r.status_code == 200
            return {"name": name, "ok": ok, "message": "YouTube Data API trả lời bình thường (1 đơn vị quota)" if ok else f"YouTube lỗi {r.status_code}"}
        if name.startswith("google_oauth"):
            from app.integrations import google_oauth
            if not google_oauth.configured():
                return {"name": name, "ok": None, "message": "Cần nhập cả Client ID và Client Secret."}
            google_oauth.start_device_flow()
            return {"name": name, "ok": True, "message": "Client hợp lệ: Google cấp được mã kết nối. Vào trang kênh để kết nối tài khoản."}
        if name == "telegram_bot_token":
            from app.services import notify
            me = notify._call("getMe")["result"]
            return {"name": name, "ok": True, "message": f"Bot @{me.get('username')} hoạt động. Mở bot, bấm Start, rồi bấm “Tìm chat của tôi”."}
        if name == "gemini_api_key":
            r = httpx.get("https://generativelanguage.googleapis.com/v1beta/models", headers={"x-goog-api-key": key}, timeout=20)
            ok = r.status_code == 200
            return {"name": name, "ok": ok, "message": f"Gemini: {len(r.json().get('models', []))} model khả dụng" if ok else f"Gemini lỗi {r.status_code}"}
    except Exception as e:  # noqa: BLE001 — message only, never the key
        return {"name": name, "ok": False, "message": getattr(e, "message", None) or f"Lỗi kết nối: {type(e).__name__}"}
    return {"name": name, "ok": None, "message": "Chưa có bài kiểm tra cho key này; sẽ kiểm tra khi tính năng dùng nó được làm."}


@router.get("/settings/elevenlabs/voices")
def voices() -> dict:
    if not elevenlabs.configured():
        raise IntegrationNotConfigured("Chưa có ElevenLabs API key. Thêm trong Cài đặt.", code="elevenlabs_not_configured")
    c = elevenlabs.get_client()
    try:
        models = c.models() if hasattr(c, "models") else elevenlabs.MODELS
    except Exception:  # noqa: BLE001
        models = elevenlabs.MODELS
    return {"voices": c.voices(), "models": models}


@router.get("/workspaces/{workspace_id}/voice")
def get_voice(workspace_id: int, db: DB) -> dict:
    get_workspace(db, workspace_id)
    return {"voice": production.ws_voice(db, workspace_id), "elevenlabs_configured": elevenlabs.configured()}


@router.put("/workspaces/{workspace_id}/voice", dependencies=write)
def put_voice(workspace_id: int, body: VoiceIn, db: DB, actor: Actor) -> dict:
    get_workspace(db, workspace_id)
    if body.model_id and not re.fullmatch(r"[a-z0-9_]{3,64}", body.model_id):
        raise ValidationFailed("Model không hợp lệ", code="bad_model")
    row = db.scalar(select(WorkspaceSetting).where(WorkspaceSetting.workspace_id == workspace_id, WorkspaceSetting.key == "voice"))
    value = {"provider": "elevenlabs", "voice_id": body.voice_id, "voice_name": body.voice_name,
             "model_id": body.model_id or None, "set_by": actor} if body.voice_id else {}
    if row is None:
        db.add(WorkspaceSetting(workspace_id=workspace_id, key="voice", value=value))
    else:
        row.value = value
    db.commit()
    n = production.on_voice_changed(db, workspace_id, actor)
    return {"voice": value, "projects_updated": n}
