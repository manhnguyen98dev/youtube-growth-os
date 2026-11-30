"""Structured logging with rotating files and secret redaction."""
from __future__ import annotations

import json
import logging
import logging.handlers
import re
from datetime import UTC, datetime

from app.config import Settings

_TOKEN_PATTERNS = [
    re.compile(r"(?i)(access_token|refresh_token|api[_-]?key|client_secret|x-local-token|authorization)([\"'=:\s]+)([^\s\"'&,]+)"),
    re.compile(r"\bya29\.[A-Za-z0-9_\-]+"),        # Google OAuth access tokens
    re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}"),       # Google API keys
    re.compile(r"\bsk-ant-[A-Za-z0-9_\-]+"),        # Anthropic keys
    re.compile(r"\b\d{8,10}:[A-Za-z0-9_\-]{30,}"),  # Telegram bot tokens
]


def redact(text: str, secrets: list[str] | None = None) -> str:
    for s in secrets or []:
        if s and len(s) >= 4:
            text = text.replace(s, "***REDACTED***")
    for pat in _TOKEN_PATTERNS:
        if pat.groups >= 3:
            text = pat.sub(lambda m: f"{m.group(1)}{m.group(2)}***REDACTED***", text)
        else:
            text = pat.sub("***REDACTED***", text)
    return text


class SecretRedactingFilter(logging.Filter):
    def __init__(self, secrets: list[str]):
        super().__init__()
        self._secrets = secrets

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        record.msg = redact(msg, self._secrets)
        record.args = ()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(settings: Settings) -> None:
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(settings.log_level)
    for h in list(root.handlers):
        if getattr(h, "_growth_os", False):
            root.removeHandler(h)
    redactor = SecretRedactingFilter(settings.secret_values())
    file_handler = logging.handlers.RotatingFileHandler(
        settings.log_dir / "growth_os.log", maxBytes=5_000_000, backupCount=10, encoding="utf-8"
    )
    file_handler.setFormatter(JsonFormatter())
    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    for h in (file_handler, console):
        h.addFilter(redactor)
        h._growth_os = True  # type: ignore[attr-defined]
        root.addHandler(h)
