from __future__ import annotations

import hmac

from fastapi import Header, HTTPException

from app.config import get_settings
from app.db import get_session  # noqa: F401  (re-export)
from app.integrations.youtube import get_youtube_gateway  # noqa: F401


def require_local_token(x_local_token: str | None = Header(default=None)) -> None:
    expected = get_settings().local_api_token.get_secret_value()
    if not x_local_token or not hmac.compare_digest(x_local_token, expected):
        raise HTTPException(status_code=401, detail={"code": "unauthorized", "message": "Missing or invalid X-Local-Token"})


def current_actor(x_actor: str | None = Header(default=None)) -> str:
    # Local single-user install: the desktop app identifies the human operator.
    return (x_actor or "local-desktop-user").strip()[:100]
