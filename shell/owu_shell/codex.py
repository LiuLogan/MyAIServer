"""Local Codex targets and sessions — minimal honest implementation.

The local target reuses the Open WebUI machine connection (owu-terminal). The
online probe is a real reachability check against the configured machine URL;
the machine key never leaves the server. If the terminal is unreachable or the
Open Terminal API is not wired yet, session endpoints return a 503 with a clear
Chinese message instead of fabricated sessions or outputs.

Sessions, once wired, are bound to the shell user id, fixed to the target at
creation, and filtered by ownership on list/detail/message/stop.
"""

from __future__ import annotations

import asyncio
from typing import Any

import aiohttp

from .upstream import UpstreamClient


class CodexUnavailable(Exception):
    def __init__(self, message: str, status: int = 503):
        super().__init__(message)
        self.message = message
        self.status = status


BLOCKED_MESSAGE = "本地 Open Terminal 暂不可达，Codex 会话暂不可用"


async def _probe_machine(machine: dict[str, Any]) -> tuple[bool, str, bool]:
    url = (machine.get("url") or "").rstrip("/")
    key = machine.get("key")
    if not url:
        return False, "未配置本地终端地址", False
    headers = {}
    if isinstance(key, str) and key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as session:
            async with session.get(url + "/health", headers=headers) as resp:
                if resp.status < 500:
                    return True, "终端在线", False
                return False, f"终端返回状态 {resp.status}", False
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return False, "Open Terminal 暂不可达（未发布端口或离线）", False


async def build_targets(upstream: UpstreamClient) -> dict[str, Any]:
    machines = await upstream.list_machines()
    local = next(
        (m for m in machines if isinstance(m, dict) and (m.get("id") == "owu-terminal" or m.get("server_type") == "terminal")),
        None,
    )
    targets: list[dict[str, Any]] = []
    if local and local.get("enabled", True):
        online, detail, logged_in = await _probe_machine(local)
        targets.append(
            {
                "id": "local",
                "label": "本地电脑",
                "online": online,
                "configured": True,
                "codex_logged_in": logged_in,
                "machine": local.get("id"),
                "detail": detail,
            }
        )
    else:
        targets.append(
            {
                "id": "local",
                "label": "本地电脑",
                "online": False,
                "configured": False,
                "codex_logged_in": False,
                "machine": None,
                "detail": "未配置本地终端节点",
            }
        )
    targets.append(
        {
            "id": "cloud",
            "label": "云电脑",
            "online": False,
            "configured": False,
            "codex_logged_in": False,
            "machine": None,
            "detail": "未部署云电脑节点",
        }
    )
    return {"default_target": "local", "targets": targets}


def require_available(target: dict[str, Any] | None) -> None:
    if target is None:
        raise CodexUnavailable("未选择目标")
    if target.get("configured") is False:
        raise CodexUnavailable(f"{target.get('label') or target.get('id')} 尚未部署或未配置", status=409)
    if target.get("online") is False:
        raise CodexUnavailable(f"{target.get('label') or target.get('id')} 当前离线，会话暂不可用")
    if target.get("codex_logged_in") is False:
        raise CodexUnavailable(f"{target.get('label') or target.get('id')} 尚未完成 Codex 登录")
    raise CodexUnavailable(BLOCKED_MESSAGE)
