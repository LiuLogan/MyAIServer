"""Read-only Codex quota lookup.

Reads the local ``~/.codex/auth.json`` access token, calls the upstream usage
endpoint, and normalizes the response. The token is never refreshed, rewritten,
stored, or echoed back; failures degrade to ``ok:false`` with a Chinese message
instead of fabricated numbers.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiohttp

OWNER_LABEL = "本机 Codex 登录的 ChatGPT 账号"


def _read_access_token(auth_path: Path) -> str | None:
    if not auth_path.exists():
        return None
    try:
        data = json.loads(auth_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    tokens = data.get("tokens")
    if isinstance(tokens, dict):
        token = tokens.get("access_token")
        if isinstance(token, str) and token:
            return token
    token = data.get("access_token")
    return token if isinstance(token, str) and token else None


def _window(raw: Any) -> dict | None:
    if not isinstance(raw, dict):
        return None
    used = raw.get("used_percent")
    if not isinstance(used, (int, float)):
        used = None
    remaining = max(0, min(100, round(100 - used, 2))) if used is not None else None
    return {
        "used_percent": used,
        "remaining_percent": remaining,
        "window_seconds": raw.get("limit_window_seconds"),
        "reset_at": raw.get("reset_at"),
        "reset_after_seconds": raw.get("reset_after_seconds"),
    }


async def fetch_quota(auth_path: Path, quota_url: str) -> dict:
    base: dict[str, Any] = {
        "ok": False,
        "source": "codex_auth",
        "owner_label": OWNER_LABEL,
        "account": None,
        "fetched_at": None,
        "error": None,
        "plan_type": None,
        "primary": None,
        "secondary": None,
    }
    token = _read_access_token(auth_path)
    if not token:
        base["error"] = "未找到 Codex 登录状态（auth.json 无 access_token）"
        return base

    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.get(
                quota_url, headers={"Authorization": f"Bearer {token}"}
            ) as resp:
                text = await resp.text()
                if resp.status != 200:
                    base["error"] = f"额度接口返回 {resp.status}"
                    return base
                payload = json.loads(text)
    except (aiohttp.ClientError, asyncio.TimeoutError, json.JSONDecodeError):
        base["error"] = "额度接口暂不可达，请稍后再试"
        return base

    if not isinstance(payload, dict):
        base["error"] = "额度接口返回格式异常"
        return base

    rate = payload.get("rate_limit") if isinstance(payload.get("rate_limit"), dict) else {}
    base.update(
        {
            "ok": True,
            "account": payload.get("email"),
            "plan_type": payload.get("plan_type"),
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "primary": _window(rate.get("primary_window")),
            "secondary": _window(rate.get("secondary_window")),
        }
    )
    return base
