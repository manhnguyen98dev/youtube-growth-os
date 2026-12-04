"""Gemini image generation (official REST API, generateContent with image output).

Uses the app's own Gemini API key (Settings or GEMINI_API_KEY). Images made through the API carry no visible logo;
Google adds an invisible SynthID mark. Every call costs money on the user's Google account, so callers ask for a
small number of images and never retry blindly.
"""
from __future__ import annotations

import base64
import os

import httpx

from app.errors import AppError, IntegrationNotConfigured
from app.services import secrets

BASE = "https://generativelanguage.googleapis.com/v1beta"
# newest first; the first one the key can use wins (override with GEMINI_IMAGE_MODEL)
MODELS = ["gemini-2.5-flash-image", "gemini-2.5-flash-image-preview"]


class GeminiImageError(AppError):
    status_code = 502
    code = "gemini_image_error"


def configured() -> bool:
    return bool(secrets.get("gemini_api_key"))


def _explain(r: httpx.Response) -> str:
    try:
        msg = r.json().get("error", {}).get("message", "")
    except ValueError:
        msg = ""
    low = msg.lower()
    if r.status_code == 429 or "quota" in low:
        return "Gemini báo hết hạn mức tạo ảnh. Kiểm tra gói và thanh toán trong Google AI Studio, rồi thử lại sau."
    if "billing" in low or "free tier" in low:
        return "Mô hình tạo ảnh của Gemini cần bật thanh toán (billing) cho key này trong Google AI Studio."
    if r.status_code in (401, 403) or "api key" in low:
        return "Gemini từ chối key. Kiểm tra lại Gemini API key trong Cài đặt."
    if "safety" in low or "blocked" in low:
        return "Gemini không tạo ảnh cho nội dung này. Thử sửa prompt nhẹ nhàng hơn."
    return f"Gemini lỗi {r.status_code}" + (f": {msg[:200]}" if msg else "")


def generate(prompt: str, *, aspect: str = "16:9", timeout: float = 120) -> tuple[bytes, str, str]:
    """One image. Returns (bytes, mime type, model used)."""
    key = secrets.get("gemini_api_key")
    if not key:
        raise IntegrationNotConfigured("Chưa có Gemini API key. Thêm trong Cài đặt.", code="gemini_not_configured")
    models = [os.environ["GEMINI_IMAGE_MODEL"]] if os.environ.get("GEMINI_IMAGE_MODEL") else MODELS
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": aspect}}}
    last = None
    for m in models:
        r = httpx.post(f"{BASE}/models/{m}:generateContent", headers={"x-goog-api-key": key}, json=body, timeout=timeout)
        if r.status_code == 404:                          # model name not available to this key: try the next one
            last = r
            continue
        if r.status_code != 200:
            raise GeminiImageError(_explain(r))
        data = r.json()
        for cand in data.get("candidates") or []:
            for part in (cand.get("content") or {}).get("parts") or []:
                inline = part.get("inlineData") or part.get("inline_data")
                if inline and inline.get("data"):
                    return base64.b64decode(inline["data"]), inline.get("mimeType") or inline.get("mime_type") or "image/png", m
        reason = ((data.get("candidates") or [{}])[0].get("finishReason")) or (data.get("promptFeedback") or {}).get("blockReason")
        raise GeminiImageError("Gemini không trả về ảnh" + (f" ({reason})" if reason else "") + ". Thử sửa prompt.")
    raise GeminiImageError(_explain(last) if last is not None else "Không có mô hình ảnh Gemini nào dùng được.")
