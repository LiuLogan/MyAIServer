"""Status self-check adapter.

Delegates to ``owu_shell/diagnostics.py`` when present (schema:
``work/diagnostics-schema.md``); otherwise a degraded baseline probes the webui
health and shell readiness. Missing optional components are reported as
``disabled``, never fabricated as ok/error. All details go through the shared
redaction schema.
"""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any

import aiohttp

from .config import Config

STATUS_RANK = {"error": 3, "warn": 2, "ok": 1, "disabled": 0}
REFRESH_SECONDS = 30


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load_diagnostics() -> Any:
    try:
        return importlib.import_module("owu_shell.diagnostics")
    except Exception:
        # Diagnostics failed to import; fall back to the degraded baseline
        # instead of failing the status request with a 500.
        return None


def _build_ctx(cfg: Config) -> Any:
    diag = _load_diagnostics()
    if diag is None or not hasattr(diag, "ProbeContext"):
        return None
    auth_path = cfg.codex_auth_path or Path.home() / ".codex" / "auth.json"
    return diag.ProbeContext(
        data_dir=cfg.data_dir,
        webui_url=cfg.upstream,
        shell_port=cfg.listen_port,
        admin_email=cfg.admin_email,
        admin_password=cfg.admin_password,
        codex_auth_path=str(auth_path),
        codex_usage_url=cfg.quota_url,
    )


async def _probe_health(base_url: str) -> tuple[str, str, dict[str, Any]]:
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as session:
            async with session.get(base_url.rstrip("/") + "/health") as resp:
                await resp.text()
                if resp.status == 200:
                    return "ok", "Open WebUI 健康检查通过", {"status": "ok"}
                return "error", f"健康检查返回 {resp.status}", {"status": resp.status}
    except (aiohttp.ClientError, TimeoutError):
        return "error", "Open WebUI 不可达", {}


def _baseline_items(static_dir: Path) -> list[dict[str, Any]]:
    return [
        {
            "id": "webui",
            "name": "Open WebUI",
            "status": "disabled",
            "message": "健康检查未接入",
            "impact": "无法读取上游会话",
            "fix": "确认 Open WebUI 容器运行且地址可达",
            "verify": "GET /health 返回 200",
            "log_file": "logs/webui.log",
            "checked_at": _now(),
            "details": {},
        },
        {
            "id": "shell",
            "name": "薄壳自身",
            "status": "ok" if static_dir.exists() else "warn",
            "message": "本地静态资源与数据目录就绪" if static_dir.exists() else "静态资源目录缺失",
            "impact": "页面可能无法正常加载",
            "fix": "检查 shell/static 目录与数据目录权限",
            "verify": "本地路由可访问",
            "log_file": "logs/shell.log",
            "checked_at": _now(),
            "details": {},
        },
    ]


def _overall(items: list[dict[str, Any]]) -> str:
    worst = "disabled"
    for item in items:
        if STATUS_RANK.get(item["status"], 0) > STATUS_RANK[worst]:
            worst = item["status"]
    return "warn" if worst == "disabled" else worst


async def collect_status(cfg: Config, *, force: bool = False) -> dict[str, Any]:
    diag = _load_diagnostics()
    if diag is not None and hasattr(diag, "collect_status"):
        return await diag.collect_status(ctx=_build_ctx(cfg), force=force)

    items = _baseline_items(cfg.static_dir)
    health_status, health_message, health_details = await _probe_health(cfg.upstream)
    for item in items:
        if item["id"] == "webui":
            item["status"] = health_status
            item["message"] = health_message
            item["details"] = health_details
            item["checked_at"] = _now()

    overall = _overall(items)
    summary = {
        "ok": "全部正常",
        "warn": "存在待处理或降级项",
        "error": "存在不可用项",
        "disabled": "诊断未接入",
    }[overall]
    return {
        "overall": overall,
        "summary": summary,
        "checked_at": _now(),
        "refresh_seconds": REFRESH_SECONDS,
        "items": items,
    }


def build_report(status: dict[str, Any]) -> str:
    diag = _load_diagnostics()
    if diag is not None and hasattr(diag, "export_report"):
        return diag.export_report(status)
    return "整体状态：" + status.get("overall", "unknown")


def component_logs(component: str, lines: int = 200, data_dir: Path | None = None) -> dict[str, Any]:
    diag = _load_diagnostics()
    if diag is not None and hasattr(diag, "get_component_logs"):
        return {"component": component, "lines": diag.get_component_logs(component, lines=lines, data_dir=data_dir)}
    return {"component": component, "lines": [], "note": "日志暂未接入"}
