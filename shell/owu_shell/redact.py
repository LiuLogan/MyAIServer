"""Redaction helpers shared by status, diagnostics and log output."""

from __future__ import annotations

from typing import Any

SENSITIVE_KEY_SUBSTRINGS = (
    "key",
    "token",
    "secret",
    "password",
    "authorization",
    "cookie",
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "bearer",
)

SENSITIVE_HEADERS = {"authorization", "cookie", "proxy-authorization"}


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(sub in lowered for sub in SENSITIVE_KEY_SUBSTRINGS)


def redact_obj(value: Any) -> Any:
    if isinstance(value, list):
        return [redact_obj(item) for item in value]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if isinstance(key, str) and _is_sensitive_key(key):
                out[key] = "<redacted>"
            else:
                out[key] = redact_obj(item)
        return out
    return value


def redact_headers(headers: dict[str, str]) -> dict[str, str]:
    return {k: ("<redacted>" if k.lower() in SENSITIVE_HEADERS else v) for k, v in headers.items()}
