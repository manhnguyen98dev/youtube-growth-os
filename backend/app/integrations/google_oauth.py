"""Google OAuth 2.0 for the YouTube publisher.

Device authorization grant ("TVs and Limited Input devices" client): the app shows a short code, the user enters
it at google.com/device on any phone/PC and picks the channel. Works the same in the cloud and in the desktop app,
and nobody ever pastes a token or password anywhere. Refresh tokens go to the OS credential store (secrets.put_token).
"""
from __future__ import annotations

import base64
import json
import secrets as pysecrets
import threading
import time
from dataclasses import dataclass, field

import httpx

from app.errors import AppError, IntegrationNotConfigured
from app.services import secrets

DEVICE_URL = "https://oauth2.googleapis.com/device/code"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
# Device flow only allows the full "youtube" scope (it includes upload); openid gives a stable account id ("sub").
SCOPES = ["openid", "email", "https://www.googleapis.com/auth/youtube"]


class OAuthError(AppError):
    status_code = 502
    code = "google_oauth_error"


def client() -> tuple[str, str]:
    cid, sec = secrets.get("google_oauth_client_id"), secrets.get("google_oauth_client_secret")
    if not cid or not sec:
        raise IntegrationNotConfigured("Chưa có Google OAuth Client ID/Secret. Thêm trong Cài đặt.", code="google_oauth_not_configured")
    return cid, sec


def configured() -> bool:
    return bool(secrets.get("google_oauth_client_id") and secrets.get("google_oauth_client_secret"))


def _jwt_claims(token: str) -> dict:
    # id_token comes straight from Google's token endpoint over TLS; we only read sub/email from it.
    part = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


@dataclass
class DeviceFlow:
    id: str
    device_code: str
    user_code: str
    verification_url: str
    expires_at: float
    interval: int
    status: str = "pending"          # pending | connected | denied | expired | error
    error: str | None = None
    subject: str | None = None
    email: str | None = None
    next_poll: float = 0.0
    extra: dict = field(default_factory=dict)

    def public(self) -> dict:
        return {"flow_id": self.id, "user_code": self.user_code, "verification_url": self.verification_url,
                "expires_in": max(0, int(self.expires_at - time.time())), "interval": self.interval,
                "status": self.status, "error": self.error, "subject": self.subject, "email": self.email}


_flows: dict[str, DeviceFlow] = {}
_lock = threading.Lock()
_access: dict[str, tuple[str, float]] = {}   # subject -> (access_token, expires_at), memory only


def _http() -> httpx.Client:
    return httpx.Client(timeout=30)


def start_device_flow() -> DeviceFlow:
    cid, _ = client()
    with _http() as h:
        r = h.post(DEVICE_URL, data={"client_id": cid, "scope": " ".join(SCOPES)})
    if r.status_code != 200:
        err = (r.json() if r.headers.get("content-type", "").startswith("application/json") else {}).get("error", r.status_code)
        hint = " (Client phải là loại “TVs and Limited Input devices”)" if err in ("invalid_client", "unauthorized_client") else ""
        raise OAuthError(f"Google từ chối tạo mã kết nối: {err}{hint}", code="google_oauth_device_failed")
    d = r.json()
    f = DeviceFlow(id=pysecrets.token_urlsafe(12), device_code=d["device_code"], user_code=d["user_code"],
                   verification_url=d.get("verification_url") or d.get("verification_uri") or "https://www.google.com/device",
                   expires_at=time.time() + int(d.get("expires_in", 1800)), interval=int(d.get("interval", 5)))
    with _lock:
        for k in [k for k, v in _flows.items() if v.expires_at < time.time() - 600]:
            _flows.pop(k)
        _flows[f.id] = f
    return f


def poll(flow_id: str) -> DeviceFlow:
    """Asks Google once (respecting the interval) whether the user finished. Stores the refresh token on success."""
    f = _flows.get(flow_id)
    if f is None:
        raise OAuthError("Phiên kết nối không còn, hãy bấm kết nối lại", code="google_oauth_flow_unknown")
    if f.status != "pending" or time.time() < f.next_poll:
        return f
    if time.time() > f.expires_at:
        f.status = "expired"
        return f
    cid, sec = client()
    with _http() as h:
        r = h.post(TOKEN_URL, data={"client_id": cid, "client_secret": sec, "device_code": f.device_code,
                                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
    d = r.json() if r.content else {}
    f.next_poll = time.time() + f.interval
    if r.status_code == 200:
        claims = _jwt_claims(d["id_token"]) if d.get("id_token") else {}
        sub = claims.get("sub")
        if not sub or not d.get("refresh_token"):
            f.status, f.error = "error", "Google không trả về refresh token / định danh tài khoản"
            return f
        granted = set((d.get("scope") or "").split())
        if "https://www.googleapis.com/auth/youtube" not in granted:
            f.status, f.error = "error", "Bạn chưa cấp quyền quản lý YouTube. Hãy kết nối lại và tích chọn quyền YouTube."
            return f
        secrets.put_token(f"google:{sub}", json.dumps({"refresh_token": d["refresh_token"], "scope": d.get("scope"),
                                                        "email": claims.get("email")}))
        _access[sub] = (d["access_token"], time.time() + int(d.get("expires_in", 3600)) - 60)
        f.status, f.subject, f.email = "connected", sub, claims.get("email")
    elif d.get("error") == "authorization_pending":
        pass
    elif d.get("error") == "slow_down":
        f.interval += 5
    elif d.get("error") == "access_denied":
        f.status, f.error = "denied", "Bạn đã từ chối cấp quyền"
    elif d.get("error") == "expired_token":
        f.status = "expired"
    else:
        f.status, f.error = "error", f"Google lỗi: {d.get('error') or r.status_code}"
    return f


def access_token(subject: str) -> str:
    tok = _access.get(subject)
    if tok and tok[1] > time.time():
        return tok[0]
    raw = secrets.get_token(f"google:{subject}")
    if not raw:
        raise IntegrationNotConfigured("Tài khoản Google này chưa được kết nối trên máy này. Hãy kết nối lại kênh.",
                                       code="google_account_not_connected")
    cid, sec = client()
    with _http() as h:
        r = h.post(TOKEN_URL, data={"client_id": cid, "client_secret": sec, "grant_type": "refresh_token",
                                    "refresh_token": json.loads(raw)["refresh_token"]})
    if r.status_code != 200:
        err = (r.json() if r.content else {}).get("error")
        if err == "invalid_grant":
            raise IntegrationNotConfigured("Quyền truy cập YouTube đã hết hạn hoặc bị thu hồi. Hãy kết nối lại kênh "
                                           "(app ở chế độ Testing của Google thì quyền hết hạn sau 7 ngày).",
                                           code="google_token_expired")
        raise OAuthError(f"Không làm mới được quyền truy cập Google: {err or r.status_code}")
    d = r.json()
    _access[subject] = (d["access_token"], time.time() + int(d.get("expires_in", 3600)) - 60)
    return d["access_token"]


def stored_email(subject: str) -> str | None:
    raw = secrets.get_token(f"google:{subject}")
    return json.loads(raw).get("email") if raw else None


def forget(subject: str) -> None:
    raw = secrets.get_token(f"google:{subject}")
    if raw:
        try:
            with _http() as h:
                h.post(REVOKE_URL, data={"token": json.loads(raw)["refresh_token"]})
        except Exception:  # noqa: BLE001
            pass
    secrets.delete_token(f"google:{subject}")
    _access.pop(subject, None)
