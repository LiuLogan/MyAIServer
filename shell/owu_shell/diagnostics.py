"""OWU-014 dependency self-check: traffic-light status collection, redacted
logs and exportable diagnostic report.

Public interface (consumed by the backend main line; routes are wired there):

- ``PROBE_IDS``: stable probe ids, display order.
- ``async collect_status(ctx=None, force=False) -> dict``: full health check,
  5s short cache; per-probe short timeout, overall deadline <= 10s.
- ``export_report(status) -> str``: redacted plain-text report.
- ``get_component_logs(component, lines=200) -> list[str]``: tail of a
  component log, redacted twice.
- ``redact(text) -> str``: single-text redaction.

Safety: probes are read-only. Credentials are read from secret files / inside
containers, never printed, logged or exported. No container restart, no
token refresh, no volume deletion, no public exposure.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import dataclasses
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

import aiohttp

from .logutil import DiagnosticsLogger, redact, redact_mapping

PROBE_IDS = [
    "wsl",
    "docker",
    "webui",
    "terminal",
    "shell",
    "ports",
    "disk",
    "webui_auth",
    "terminal_auth",
    "codex_cli",
    "codex_login",
    "codex_sandbox",
    "chatgpt_connect",
    "models",
    "codex_targets",
    "quota",
    "remote_entry",
    "vault",
]

STATUS_LABELS = {
    "ok": "正常",
    "warn": "待授权/待配置",
    "error": "异常",
    "disabled": "未启用",
}

DEFAULT_WEBUI_URL = "http://127.0.0.1:18080"
DEFAULT_REMOTE_URL = "http://127.0.0.1:18443"
DEFAULT_SHELL_PORT = 18081
OVERALL_DEADLINE = 10.0
PROBE_TIMEOUT = 3.0
CACHE_SECONDS = 5.0

HttpCall = Callable[..., Awaitable[tuple[int, Any]]]
CmdRunner = Callable[[list[str], float], Awaitable[tuple[int, str, str]]]


def _iso(dt: datetime | None = None) -> str:
    return (dt or datetime.now(timezone.utc)).astimezone().isoformat(timespec="seconds")


@dataclasses.dataclass
class ProbeContext:
    """Injected dependencies for probes; tests replace the defaults."""

    data_dir: Path
    webui_url: str = DEFAULT_WEBUI_URL
    shell_host: str = "127.0.0.1"
    shell_port: int = DEFAULT_SHELL_PORT
    remote_url: str = DEFAULT_REMOTE_URL
    wsl_distro: str = "OwuMobile"
    compose_dir: str = "/opt/owu-mobile"
    admin_email: str = "<your-native-admin-email>"
    admin_password: str | None = None
    codex_auth_path: str = str(Path.home() / ".codex" / "auth.json")
    codex_usage_url: str = "https://chatgpt.com/backend-api/wham/usage"
    http_call: HttpCall | None = None
    run_cmd: CmdRunner | None = None
    read_file: Callable[[str], str] | None = None
    exists: Callable[[str], bool] | None = None
    port_listening: Callable[[str, int], Awaitable[bool]] | None = None
    disk_usage: Callable[[str], tuple[int, int, int]] | None = None  # free, total, used


# --------------------------------------------------------------------------- #
# Default runners
# --------------------------------------------------------------------------- #


async def _default_http(
    method: str,
    url: str,
    headers: dict[str, str] | None = None,
    json_body: Any = None,
    timeout: float = PROBE_TIMEOUT,
) -> tuple[int, Any]:
    timeout_cfg = aiohttp.ClientTimeout(total=timeout)
    async with aiohttp.ClientSession(timeout=timeout_cfg) as session:
        async with session.request(method, url, headers=headers, json=json_body) as resp:
            text = await resp.text()
            try:
                payload: Any = json.loads(text)
            except json.JSONDecodeError:
                payload = text
            return resp.status, payload


def _decode(raw: bytes) -> str:
    text = raw.decode("utf-8", "replace")
    if text.count("\x00") > len(text) / 4:  # WSL may emit UTF-16LE stderr
        text = raw.decode("utf-16-le", "replace").replace("\x00", "")
    return text.strip()


async def _default_run(cmd: list[str], timeout: float = 5.0) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, "", "timeout"
    return proc.returncode, _decode(out), _decode(err)


async def _default_port_listening(host: str, port: int) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 2.0)
        writer.close()
        await writer.wait_closed()
        return True
    except (OSError, asyncio.TimeoutError):
        return False


def _default_disk_usage(path: str) -> tuple[int, int, int]:
    usage = __import__("shutil").disk_usage(path)
    return usage.free, usage.total, usage.used


def default_context(data_dir: Path | str | None = None) -> ProbeContext:
    env = os.environ
    data_path = Path(data_dir or env.get("OWU_SHELL_DATA_DIR") or (Path(__file__).resolve().parents[1] / ".local" / "shell"))
    webui_url = (env.get("OWU_SHELL_UPSTREAM") or DEFAULT_WEBUI_URL).strip().rstrip("/")
    try:
        shell_port = int(env.get("OWU_SHELL_LISTEN_PORT") or str(DEFAULT_SHELL_PORT))
    except ValueError:
        shell_port = DEFAULT_SHELL_PORT
    admin_password = env.get("OWU_SHELL_ADMIN_PASSWORD") or None
    pw_file = env.get("OWU_SHELL_ADMIN_PASSWORD_FILE") or ""
    if pw_file and not admin_password:
        try:
            admin_password = Path(pw_file).expanduser().read_text(encoding="utf-8").strip()
        except OSError:
            admin_password = None
    return ProbeContext(
        data_dir=data_path,
        webui_url=webui_url,
        shell_port=shell_port,
        admin_email=env.get("OWU_SHELL_ADMIN_EMAIL") or "<your-native-admin-email>",
        admin_password=admin_password,
    )


# --------------------------------------------------------------------------- #
# Item construction and summary
# --------------------------------------------------------------------------- #


def _item(
    id: str,
    name: str,
    status: str,
    message: str,
    *,
    impact: str = "",
    fix: str = "",
    verify: str = "",
    code: str | None = None,
    details: dict[str, Any] | None = None,
    checked_at: str | None = None,
) -> dict[str, Any]:
    impact = impact or "暂无直接影响。"
    fix = fix or "按提示复核；若仍异常，请保留诊断报告联系维护者。"
    verify = verify or "重新体检，本项状态随之更新。"
    return {
        "id": id,
        "name": name,
        "status": status,
        "message": message,
        "impact": impact,
        "fix": fix,
        "verify": verify,
        "log_file": f"logs/{id}.log",
        "checked_at": checked_at or _iso(),
        "code": code,
        "details": details or {},
    }


def _summarize(items: list[dict[str, Any]]) -> tuple[str, str]:
    errors = [i for i in items if i["status"] == "error"]
    warns = [i for i in items if i["status"] == "warn"]
    disabled = [i for i in items if i["status"] == "disabled"]
    if errors:
        overall = "error"
        summary = f"{len(errors)} 项需要处理"
    elif warns:
        overall = "warn"
        summary = f"{len(warns)} 项待授权/待配置"
    else:
        overall = "ok"
        summary = "全部正常"
    if disabled:
        summary += f"；{len(disabled)} 项未启用"
    return overall, summary


def _http_error_code(exc: BaseException) -> str:
    if isinstance(exc, asyncio.TimeoutError):
        return "UPSTREAM_TIMEOUT"
    return "UPSTREAM_UNREACHABLE"


# --------------------------------------------------------------------------- #
# Internal helpers
# --------------------------------------------------------------------------- #


def _wsl_prefix(ctx: ProbeContext) -> list[str]:
    if sys.platform == "win32":
        return ["wsl.exe", "-d", ctx.wsl_distro, "-u", "root", "--"]
    return []


def _sh_quote(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"


def _compose_exec(ctx: ProbeContext, service: str, shell_cmd: str) -> list[str]:
    # Compose resolves compose.yaml/.env from the WSL host cwd; the `cd`
    # applies to that host shell. The container command runs via `sh -c`
    # inside the terminal container.
    host_cmd = (
        f"cd {ctx.compose_dir} && docker compose exec -T {service} "
        f"sh -c {_sh_quote(shell_cmd)}"
    )
    return _wsl_prefix(ctx) + ["bash", "-lc", host_cmd]


async def _admin_token(ctx: ProbeContext, logs: DiagnosticsLogger) -> tuple[str | None, str | None]:
    """Sign in as admin; returns (token, error_code). Password never logged."""
    if not ctx.admin_password:
        logs.log("WARN", "管理员密码未配置", code="AUTH_NOT_CONFIGURED")
        return None, "AUTH_NOT_CONFIGURED"
    http = ctx.http_call or _default_http
    try:
        status, payload = await http(
            "POST",
            f"{ctx.webui_url}/api/v1/auths/signin",
            headers={"Accept": "application/json"},
            json_body={"email": ctx.admin_email, "password": ctx.admin_password},
            timeout=PROBE_TIMEOUT,
        )
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
        code = _http_error_code(exc)
        logs.log("ERROR", "管理员登录不可达", code=code)
        return None, code
    if status == 200 and isinstance(payload, dict) and payload.get("token"):
        return str(payload["token"]), None
    if status in (401, 403):
        logs.log("ERROR", "管理员凭据被拒绝", code="AUTH_CREDENTIAL_INVALID", http_status=status)
        return None, "AUTH_CREDENTIAL_INVALID"
    logs.log("ERROR", "管理员登录返回异常状态", code="UPSTREAM_UNREACHABLE", http_status=status)
    return None, "UPSTREAM_UNREACHABLE"


def _parse_jwt_expiry(token: str) -> float | None:
    try:
        header_b64 = token.split(".")[1]
        header_b64 += "=" * (-len(header_b64) % 4)
        data = json.loads(base64.urlsafe_b64decode(header_b64))
        exp = data.get("exp")
        return float(exp) if exp else None
    except (ValueError, IndexError, json.JSONDecodeError):
        return None


def _parse_codex_auth(text: str) -> dict[str, Any]:
    data = json.loads(text)
    tokens = data.get("tokens") if isinstance(data.get("tokens"), dict) else {}
    access = tokens.get("access_token") or data.get("access_token")
    refresh = tokens.get("refresh_token") or data.get("refresh_token")
    return {"access": access, "refresh": refresh}


# --------------------------------------------------------------------------- #
# Probes
# --------------------------------------------------------------------------- #


async def _run(ctx: ProbeContext, cmd: list[str], timeout: float) -> tuple[int, str, str]:
    runner = ctx.run_cmd or _default_run
    return await runner(cmd, timeout)


async def probe_wsl(ctx: ProbeContext, logs: DiagnosticsLogger) -> dict[str, Any]:
    cmd = _wsl_prefix(ctx) + ["true"]
    try:
        rc, _out, _err = await _run(ctx, cmd, 3.0)
    except OSError as exc:
        logs.log("ERROR", "WSL 命令不可用", code="WSL_UNAVAILABLE", error=redact(str(exc)))
        return _item(
            "wsl", "WSL 发行版", "error",
            "WSL 发行版不可达，本机运行环境未就绪",
            impact="Docker、WebUI、Terminal 等容器服务都无法启动。",
            fix="确认已安装 WSL2 且发行版 OwuMobile 可正常启动；必要时重启电脑后再体检。",
            verify="在 PowerShell 运行 wsl.exe -d OwuMobile -u root -- true，退出码为 0 即恢复。",
            code="WSL_UNAVAILABLE",
        )
    if rc == 0:
        logs.log("INFO", "WSL 发行版可达")
        return _item(
            "wsl", "WSL 发行版", "ok", "WSL 发行版 OwuMobile 可达",
            impact="容器服务的 Linux 运行时就绪。",
            fix="无需处理。",
            verify="重新体检本项保持绿色。",
        )
    logs.log("ERROR", "WSL 发行版返回非零退出码", code="WSL_UNAVAILABLE", rc=rc)
    return _item(
        "wsl", "WSL 发行版", "error", "WSL 发行版返回异常状态",
        impact="容器服务依赖的 Linux 运行时不可用。",
        fix="打开 WSL 确认发行版 OwuMobile 已启动；若损坏需按安装文档重建。",
        verify="重新体检，本项变绿。",
        code="WSL_UNAVAILABLE",
    )


async def probe_docker(ctx: ProbeContext, logs: DiagnosticsLogger) -> dict[str, Any]:
    cmd = _wsl_prefix(ctx) + ["docker", "info"]
    try:
        rc, _out, err = await _run(ctx, cmd, 4.0)
    except OSError as exc:
        logs.log("ERROR", "Docker 命令不可用", code="DOCKER_DAEMON_DOWN", error=redact(str(exc)))
        return _item(
            "docker", "Docker daemon", "error", "Docker 命令不可用",
            impact="容器无法创建或启动。",
            fix="在 WSL 内启动 Docker daemon（service docker start），确认 Docker 已安装。",
            verify="重新体检，本项变绿；或在 WSL 内运行 docker info 退出码为 0。",
            code="DOCKER_DAEMON_DOWN",
        )
    if rc == 0:
        logs.log("INFO", "Docker daemon 可达")
        return _item("docker", "Docker daemon", "ok", "Docker daemon 正常运行")
    logs.log("ERROR", "Docker daemon 未就绪", code="DOCKER_DAEMON_DOWN", rc=rc)
    return _item(
        "docker", "Docker daemon", "error", "Docker daemon 未启动或不可用",
        impact="WebUI / Terminal 容器无法运行。",
        fix="在 WSL OwuMobile 内执行 service docker start，等待 daemon 就绪后重新体检。",
        verify="WSL 内 docker info 退出码为 0，或重新体检本项变绿。",
        code="DOCKER_DAEMON_DOWN",
    )


async def probe_webui(ctx: ProbeContext, logs: DiagnosticsLogger) -> dict[str, Any]:
    http = ctx.http_call or _default_http
    try:
        status, payload = await http("GET", f"{ctx.webui_url}/health", timeout=PROBE_TIMEOUT)
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
        code = _http_error_code(exc)
        logs.log("ERROR", "WebUI 健康检查不可达", code=code)
        return _item(
            "webui", "Open WebUI", "error", "Open WebUI 服务不可达",
            impact="浏览器无法进入聊天界面。",
            fix="检查 WebUI 容器是否已启动；等待健康检查通过后重新体检。",
            verify="浏览器打开 http://127.0.0.1:18080/health 返回 status=true。",
            code=code,
        )
    healthy = status == 200 and isinstance(payload, dict) and payload.get("status") is True
    details: dict[str, Any] = {"http_status": status}
    if isinstance(payload, dict):
        if payload.get("name"):
            details["name"] = str(payload["name"])
        if payload.get("version"):
            details["version"] = str(payload["version"])
    if healthy:
        logs.log("INFO", "WebUI 健康检查通过", **details)
        return _item("webui", "Open WebUI", "ok", "Open WebUI 容器健康", details=details)
    logs.log("ERROR", "WebUI 健康检查未通过", code="CONTAINER_UNHEALTHY", **details)
    return _item(
        "webui", "Open WebUI", "error", "Open WebUI 健康检查未通过",
        impact="界面可能无法打开或功能异常。",
        fix="查看 WebUI 容器状态与日志；必要时按运维文档重启 webui 容器。",
        verify="访问 /health 返回 status=true，重新体检本项变绿。",
        code="CONTAINER_UNHEALTHY",
        details=details,
    )


def _parse_ps_output(out: str) -> list[dict[str, Any]]:
    objects: list[dict[str, Any]] = []
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue  # skip WSL/driver warning lines
        if isinstance(obj, dict) and obj.get("Service"):
            objects.append(obj)
    return objects


async def _compose_ps(ctx: ProbeContext) -> tuple[list[dict[str, Any]], str | None]:
    cmd = _wsl_prefix(ctx) + [
        "bash", "-lc",
        f"cd {ctx.compose_dir} && docker compose ps --format json",
    ]
    rc, out, err = await _run(ctx, cmd, 4.0)
    if rc != 0:
        return [], redact(err)[:280]
    return _parse_ps_output(out), None


def _ps_states(objects: list[dict[str, Any]]) -> dict[str, str]:
    states: dict[str, str] = {}
    for obj in objects:
        state = str(obj.get("State") or "")
        status = str(obj.get("Status") or "")
        states[str(obj["Service"])] = f"{state} {status}".strip()
    return states


async def _compose_ps_status(ctx: ProbeContext) -> tuple[dict[str, str], str | None]:
    objects, err = await _compose_ps(ctx)
    return _ps_states(objects), err


async def _machine_registration(ctx: ProbeContext, token: str | None) -> dict[str, Any]:
    """Read-only check that owu-terminal is registered in WebUI machines."""
    info: dict[str, Any] = {"present": False, "enabled": False, "checked": token is not None}
    if not token:
        return info
    http = ctx.http_call or _default_http
    try:
        status, payload = await http(
            "GET", f"{ctx.webui_url}/api/v1/configs/machines",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=PROBE_TIMEOUT,
        )
        if status != 200 or not isinstance(payload, dict):
            return info
        machines = payload.get("MACHINE_CONNECTIONS")
        if machines is None:
            machines = payload.get("machines")
        machines = machines or []
        entry = next(
            (m for m in machines if isinstance(m, dict) and m.get("id") == "owu-terminal"),
            None,
        )
        if entry:
            info = {"present": True, "enabled": bool(entry.get("enabled", True)), "checked": True}
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
        info["checked"] = False
    return info


async def probe_terminal(ctx: ProbeContext, logs: DiagnosticsLogger) -> dict[str, Any]:
    states, ps_err = await _compose_ps_status(ctx)
    if not states:
        logs.log("ERROR", "无法读取容器状态", code="UPSTREAM_UNREACHABLE", error=ps_err or "")
        return _item(
            "terminal", "Open Terminal", "error", "无法读取 Terminal 容器状态",
            impact="Codex 执行节点不可用。",
            fix="确认 Docker daemon 正常后，检查 terminal 容器是否退出。",
            verify="重新体检，本项变绿。",
            code="UPSTREAM_UNREACHABLE",
        )
    status_text = states.get("terminal", "")
    running = status_text.lower().startswith("up") or "running" in status_text.lower()
    token, _auth_code = await _admin_token(ctx, logs)
    machine = await _machine_registration(ctx, token)
    details = {"status": status_text, "machine": "owu-terminal", **machine}
    if not running:
        logs.log("ERROR", "Terminal 容器未运行", code="CONTAINER_NOT_RUNNING", status=status_text)
        return _item(
            "terminal", "Open Terminal", "error", "Terminal 容器未运行",
            impact="Codex 任务无法在本机执行。",
            fix="在 compose 目录启动 terminal 容器；若反复退出，查看容器日志排查原因。",
            verify="docker compose ps 中 terminal 为 Up 状态，重新体检本项变绿。",
            code="CONTAINER_NOT_RUNNING",
            details=details,
        )
    if machine["checked"] and not machine["present"]:
        logs.log("ERROR", "owu-terminal 未在 WebUI 登记", code="MACHINE_NOT_REGISTERED")
        return _item(
            "terminal", "Open Terminal", "error", "Terminal 容器运行中，但机器未在 WebUI 登记",
            impact="Codex 模型无法绑定到本机执行节点。",
            fix="在 WebUI 机器登记中添加 owu-terminal（http://terminal:8000，bearer）。",
            verify="机器列表出现 owu-terminal 且启用，重新体检本项变绿。",
            code="MACHINE_NOT_REGISTERED",
            details=details,
        )
    if machine["checked"] and not machine["enabled"]:
        logs.log("ERROR", "owu-terminal 已禁用", code="MACHINE_DISABLED")
        return _item(
            "terminal", "Open Terminal", "error", "owu-terminal 机器登记存在但已禁用",
            impact="Codex 任务无法选择本机节点。",
            fix="在 WebUI 机器登记中启用 owu-terminal。",
            verify="机器条目恢复启用，重新体检本项变绿。",
            code="MACHINE_DISABLED",
            details=details,
        )
    logs.log("INFO", "Terminal 容器运行中", status=status_text)
    return _item(
        "terminal", "Open Terminal", "ok", "Open Terminal 容器正在运行",
        details=details,
    )


async def probe_shell(ctx: ProbeContext, logs: DiagnosticsLogger) -> dict[str, Any]:
    check = ctx.port_listening or _default_port_listening
    listening = await check(ctx.shell_host, ctx.shell_port)
    if listening:
        logs.log("INFO", "薄壳服务端口在监听", port=ctx.shell_port)
        return _item(
            "shell", "薄壳服务", "ok", "薄壳服务正在监听本机端口",
            details={"host": ctx.shell_host, "port": ctx.shell_port},
        )
    logs.log("ERROR", "薄壳服务端口未监听", code="SHELL_NOT_RUNNING", port=ctx.shell_port)
    return _item(
        "shell", "薄壳服务", "error", "薄壳服务未启动或端口未监听",
        impact="手机/浏览器无法打开薄壳入口。",
        fix="启动薄壳服务（venv 运行 owu_shell），确认监听 127.0.0.1:18081。",
        verify="浏览器访问薄壳地址能打开登录页，重新体检本项变绿。",
        code="SHELL_NOT_RUNNING",
        details={"host": ctx.shell_host, "port": ctx.shell_port},
    )


async def probe_ports(ctx: ProbeContext, logs: DiagnosticsLogger) -> dict[str, Any]:
    check = ctx.port_listening or _default_port_listening
    expected = [
        ("webui", 18080, "Open WebUI"),
        ("shell", ctx.shell_port, "薄壳服务"),
    ]
    entries: list[dict[str, Any]] = []
    missing: list[str] = []
    for role, port, label in expected:
        listening = await check(ctx.shell_host, port)
        entries.append({"role": role, "port": port, "listening": listening, "label": label})
        if not listening:
            missing.append(label)
    if not missing:
        logs.log("INFO", "关键端口均在监听", ports=entries)
        return _item("ports", "端口占用", "ok", "关键端口均在监听", details={"ports": entries})
    logs.log("WARN", "部分关键端口未监听", code="PORT_NOT_LISTENING", ports=entries)
    return _item(
        "ports", "端口占用", "warn", f"端口未监听：{', '.join(missing)}",
        impact="对应服务可能无法访问。",
        fix="先确认对应容器/服务是否启动；若端口被其他程序占用，按运维文档调整。",
        verify="重新体检，未监听端口恢复为在监听。",
        code="PORT_NOT_LISTENING",
        details={"ports": entries},
    )


async def probe_disk(ctx: ProbeContext, logs: DiagnosticsLogger) -> dict[str, Any]:
    usage = ctx.disk_usage or _default_disk_usage
    try:
        free, total, _used = usage(str(ctx.data_dir))
    except OSError as exc:
        logs.log("WARN", "磁盘用量无法读取", code="DISK_UNVERIFIED", error=redact(str(exc)))
        return _item(
            "disk", "磁盘空间", "warn", "磁盘用量无法读取",
            impact="无法判断剩余空间是否充足。",
            fix="确认数据目录所在磁盘可访问后重新体检。",
            verify="重新体检本项显示剩余空间数值。",
            code="DISK_UNVERIFIED",
        )
    free_gb = round(free / 1_073_741_824, 1)
    total_gb = round(total / 1_073_741_824, 1)
    used_percent = round(100 * (total - free) / total, 1) if total else 0.0
    details = {"free_gb": free_gb, "total_gb": total_gb, "used_percent": used_percent}
    if free_gb < 2:
        logs.log("ERROR", "磁盘空间严重不足", code="DISK_CRITICAL", **details)
        return _item(
            "disk", "磁盘空间", "error", f"磁盘剩余空间仅 {free_gb} GB，严重不足",
            impact="容器可能写入失败、对话记录无法保存。",
            fix="清理备份/镜像/临时文件，释放至少 5 GB 空间后再体检。",
            verify="重新体检剩余空间高于 5 GB，本项恢复绿/黄。",
            code="DISK_CRITICAL",
            details=details,
        )
    if free_gb < 5:
        logs.log("WARN", "磁盘空间偏低", code="DISK_LOW", **details)
        return _item(
            "disk", "磁盘空间", "warn", f"磁盘剩余空间 {free_gb} GB，偏低",
            impact="空间偏紧，长期运行可能写满磁盘。",
            fix="清理无用备份与临时文件，预留 5 GB 以上空闲。",
            verify="重新体检剩余空间高于 5 GB。",
            code="DISK_LOW",
            details=details,
        )
    logs.log("INFO", "磁盘空间充足", **details)
    return _item("disk", "磁盘空间", "ok", f"磁盘剩余 {free_gb} GB，空间充足", details=details)


async def probe_webui_auth(ctx: ProbeContext, logs: DiagnosticsLogger) -> dict[str, Any]:
    token, code = await _admin_token(ctx, logs)
    if token:
        logs.log("INFO", "管理员凭据可用，会话有效")
        return _item("webui_auth", "WebUI 管理员凭据", "ok", "管理员凭据有效，可正常登录")
    if code == "AUTH_NOT_CONFIGURED":
        return _item(
            "webui_auth", "WebUI 管理员凭据", "warn", "管理员密码未配置",
            impact="薄壳无法代管理员创建/管理上游用户。",
            fix="按安装文档配置管理员密码 secret 文件，不要把密码写进代码或前端。",
            verify="重新体检本项变绿。",
            code="AUTH_NOT_CONFIGURED",
        )
    message = "管理员凭据被拒绝，请核对密码" if code == "AUTH_CREDENTIAL_INVALID" else "管理员登录暂不可用"
    logs.log("ERROR", message, code=code)
    return _item(
        "webui_auth", "WebUI 管理员凭据", "error", message,
        impact="薄壳无法完成管理员侧操作。",
        fix="核对管理员 secret 文件中的密码；若密码被改动，按运维文档更新后重新体检。",
        verify="用管理员账号在 WebUI 登录成功后，重新体检本项变绿。",
        code=code,
    )


async def probe_terminal_auth(ctx: ProbeContext, logs: DiagnosticsLogger) -> dict[str, Any]:
    shell_cmd = (
        'KEY=$(cat /run/secrets/terminal 2>/dev/null); '
        'if [ -z "$KEY" ]; then echo NOKEY; exit 3; fi; '
        'curl -s -o /dev/null -w "%{http_code}" -H "Authorization: Bearer $KEY" '
        'http://127.0.0.1:8000/health'
    )
    cmd = _compose_exec(ctx, "terminal", shell_cmd)
    try:
        rc, out, err = await _run(ctx, cmd, PROBE_TIMEOUT)
    except OSError as exc:
        logs.log("ERROR", "Terminal 鉴权探测不可用", code="UPSTREAM_UNREACHABLE", error=redact(str(exc)))
        return _item(
            "terminal_auth", "Terminal 鉴权", "error", "Terminal 鉴权探测不可用",
            impact="无法验证 Terminal 接口凭据。",
            fix="确认 terminal 容器运行中后重新体检。",
            verify="重新体检本项变绿或给出具体错误码。",
            code="UPSTREAM_UNREACHABLE",
        )
    code_out = out.strip().splitlines()[-1].strip() if out.strip() else ""
    if rc == 3 or code_out == "NOKEY":
        logs.log("WARN", "Terminal 密钥未配置", code="AUTH_NOT_CONFIGURED")
        return _item(
            "terminal_auth", "Terminal 鉴权", "warn", "Terminal 接口密钥未配置",
            impact="薄壳无法调用 Terminal 执行 Codex 任务。",
            fix="按安装文档检查 terminal secret 文件挂载与内容。",
            verify="重新体检本项变绿。",
            code="AUTH_NOT_CONFIGURED",
        )
    if code_out in ("401", "403"):
        logs.log("ERROR", "Terminal 密钥被拒绝", code="AUTH_CREDENTIAL_INVALID", http_status=code_out)
        return _item(
            "terminal_auth", "Terminal 鉴权", "error", "Terminal 接口密钥无效或被拒绝",
            impact="Codex 任务无法发送到 Terminal。",
            fix="核对 terminal secret 文件中的 bearer key；确认与 Terminal 配置一致后重新体检。",
            verify="重新体检返回 200/404，本项变绿。",
            code="AUTH_CREDENTIAL_INVALID",
        )
    if code_out in ("200", "404", "405"):
        logs.log("INFO", "Terminal 鉴权通过", http_status=code_out)
        return _item(
            "terminal_auth", "Terminal 鉴权", "ok", "Terminal bearer 鉴权通过",
            details={"http_status": code_out},
        )
    logs.log("ERROR", "Terminal 不可达或返回异常", code="UPSTREAM_UNREACHABLE", http_status=code_out)
    return _item(
        "terminal_auth", "Terminal 鉴权", "error", "Terminal 接口不可达",
        impact="无法调用 Terminal 执行 Codex 任务。",
        fix="确认 terminal 容器运行、私网可达后重新体检。",
        verify="重新体检本项变绿。",
        code="UPSTREAM_UNREACHABLE",
        details={"http_status": code_out},
    )


async def probe_codex_cli(ctx: ProbeContext, logs: DiagnosticsLogger) -> dict[str, Any]:
    cmd = _compose_exec(ctx, "terminal", "codex --version")
    try:
        rc, out, err = await _run(ctx, cmd, PROBE_TIMEOUT)
        # Single retry for a transient exec-attach failure (avoids false
        # "未找到" between runs).
        if rc != 0:
            rc, out, err = await _run(ctx, cmd, PROBE_TIMEOUT)
    except OSError as exc:
        logs.log("ERROR", "Codex CLI 探测不可用", code="UPSTREAM_UNREACHABLE", error=redact(str(exc)))
        return _item(
            "codex_cli", "Codex CLI", "error", "Codex CLI 探测不可用",
            impact="无法确认终端内是否安装 Codex。",
            fix="确认 terminal 容器运行后重新体检。",
            verify="重新体检本项变绿或提示未安装。",
            code="UPSTREAM_UNREACHABLE",
        )
    if rc == 0:
        raw = out.strip() or err.strip()
        version = raw.splitlines()[-1].strip() if raw else "unknown"
        logs.log("INFO", "Codex CLI 已安装", version=version)
        return _item("codex_cli", "Codex CLI", "ok", f"Codex CLI 已安装（{version}）", details={"version": version})
    if rc in (126, 127):
        logs.log("ERROR", "Codex CLI 未找到", code="CODEX_CLI_MISSING", rc=rc)
        return _item(
            "codex_cli", "Codex CLI", "error", "Terminal 容器内未找到 Codex CLI",
            impact="无法执行 Codex 任务。",
            fix="按镜像/安装文档确认 terminal 镜像内含 codex 命令；不要在容器内手动改动环境。",
            verify="容器内 codex --version 有版本输出，重新体检本项变绿。",
            code="CODEX_CLI_MISSING",
        )
    logs.log("ERROR", "Codex CLI 探测失败（容器/执行通道异常）", code="UPSTREAM_UNREACHABLE", rc=rc)
    return _item(
        "codex_cli", "Codex CLI", "error", "Codex CLI 探测失败，容器或执行通道异常",
        impact="暂时无法确认终端内是否安装 Codex。",
        fix="确认 terminal 容器运行稳定后重新体检；若持续失败，查看容器日志排查。",
        verify="重新体检本项变绿或明确提示未安装。",
        code="UPSTREAM_UNREACHABLE",
    )


async def _read_codex_auth(ctx: ProbeContext) -> tuple[dict[str, Any] | None, str | None]:
    """Return (auth_fields, error_code). Read-only host file; never refreshes."""
    read_file = ctx.read_file or (lambda p: Path(p).read_text(encoding="utf-8"))
    exists = ctx.exists or (lambda p: Path(p).exists())
    path = ctx.codex_auth_path
    if not exists(path):
        return None, "AUTH_NOT_CONFIGURED"
    try:
        text = read_file(path)
    except OSError:
        return None, "CREDENTIAL_FILE_CORRUPT"
    try:
        fields = _parse_codex_auth(text)
    except json.JSONDecodeError:
        return None, "CREDENTIAL_FILE_CORRUPT"
    return fields, None


async def probe_codex_login(ctx: ProbeContext, logs: DiagnosticsLogger) -> dict[str, Any]:
    fields, code = await _read_codex_auth(ctx)
    if code == "AUTH_NOT_CONFIGURED":
        logs.log("WARN", "Codex 尚未登录", code="AUTH_NOT_CONFIGURED")
        return _item(
            "codex_login", "Codex 登录态", "warn", "尚未登录 ChatGPT / Codex",
            impact="Codex 任务无法使用本机账号额度执行。",
            fix="由机主本人在 terminal 容器完成 codex device-auth 登录；助手不代登录、不刷新令牌。",
            verify="容器内 codex login status 显示已登录，重新体检本项变绿。",
            code="AUTH_NOT_CONFIGURED",
        )
    if code == "CREDENTIAL_FILE_CORRUPT":
        logs.log("ERROR", "Codex 认证文件损坏", code="CREDENTIAL_FILE_CORRUPT")
        return _item(
            "codex_login", "Codex 登录态", "error", "Codex 认证文件损坏或不可解析",
            impact="Codex 登录态不可用，可能需要重新登录。",
            fix="备份后重新执行 codex 登录；不要手动编辑认证文件。",
            verify="重新登录后认证文件可解析，本项变绿。",
            code="CREDENTIAL_FILE_CORRUPT",
        )
    assert fields is not None
    access = fields.get("access")
    refresh = fields.get("refresh")
    if not access:
        logs.log("ERROR", "Codex 认证文件缺少访问令牌", code="CREDENTIAL_FILE_CORRUPT")
        return _item(
            "codex_login", "Codex 登录态", "error", "Codex 认证文件缺少访问令牌",
            impact="登录态不完整，无法调用模型。",
            fix="重新执行 codex 登录生成完整认证文件。",
            verify="重新登录后本项变绿。",
            code="CREDENTIAL_FILE_CORRUPT",
        )
    exp = _parse_jwt_expiry(access)
    now = datetime.now(timezone.utc).timestamp()
    expired = exp is not None and exp < now
    details: dict[str, Any] = {
        "has_refresh_token": bool(refresh),
        "token_expires_at": datetime.fromtimestamp(exp, timezone.utc).isoformat(timespec="seconds") if exp else None,
    }
    if expired:
        logs.log("ERROR", "Codex 访问令牌已过期", code="TOKEN_EXPIRED", **details)
        return _item(
            "codex_login", "Codex 登录态", "error", "Codex / ChatGPT 登录令牌已过期或被撤销",
            impact="Codex 任务将被上游拒绝。",
            fix="由机主本人重新完成 codex 登录；令牌过期只提示引导，不自动刷新或改写认证文件。",
            verify="codex login status 显示有效登录，重新体检本项变绿。",
            code="TOKEN_EXPIRED",
            details=details,
        )
    if not refresh:
        logs.log("WARN", "缺少刷新令牌", code="TOKEN_REFRESH_MISSING", **details)
        return _item(
            "codex_login", "Codex 登录态", "warn", "登录态缺少刷新令牌，续期能力存疑",
            impact="令牌到期后可能需要重新登录。",
            fix="重新执行一次完整 codex 登录，补齐刷新令牌。",
            verify="认证文件含刷新令牌，本项恢复绿色。",
            code="TOKEN_REFRESH_MISSING",
            details=details,
        )
    logs.log("INFO", "Codex 登录态有效", **details)
    return _item("codex_login", "Codex 登录态", "ok", "Codex / ChatGPT 登录态有效", details=details)


async def probe_codex_sandbox(ctx: ProbeContext, logs: DiagnosticsLogger) -> dict[str, Any]:
    objects, ps_err = await _compose_ps(ctx)
    terminal = next((o for o in objects if o.get("Service") == "terminal"), None)
    container_name = str(terminal.get("Name")) if terminal else "terminal"
    cmd = _wsl_prefix(ctx) + ["docker", "inspect", container_name]
    try:
        rc, out, _err = await _run(ctx, cmd, PROBE_TIMEOUT)
    except OSError as exc:
        logs.log("WARN", "无法读取容器隔离配置", code="SANDBOX_UNVERIFIED", error=redact(str(exc)))
        return _item(
            "codex_sandbox", "Codex 沙箱", "warn", "无法读取 Terminal 容器隔离配置",
            impact="无法确认沙箱是否按要求加固。",
            fix="确认 Docker 与 terminal 容器正常后重新体检。",
            verify="重新体检本项显示沙箱状态。",
            code="SANDBOX_UNVERIFIED",
        )
    if rc != 0:
        logs.log("WARN", "容器隔离配置读取失败", code="SANDBOX_UNVERIFIED")
        return _item(
            "codex_sandbox", "Codex 沙箱", "warn", "Terminal 容器隔离配置读取失败",
            impact="无法确认沙箱加固状态。",
            fix="检查 terminal 容器是否存在后重新体检。",
            verify="重新体检本项变绿或报拦截。",
            code="SANDBOX_UNVERIFIED",
        )
    try:
        inspected = json.loads(out)
        host_cfg = inspected[0].get("HostConfig") or {}
    except (json.JSONDecodeError, IndexError, TypeError):
        logs.log("WARN", "容器隔离配置解析失败", code="SANDBOX_UNVERIFIED")
        return _item(
            "codex_sandbox", "Codex 沙箱", "warn", "Terminal 容器隔离配置解析失败",
            impact="无法确认沙箱加固状态。",
            fix="检查 terminal 容器是否存在后重新体检。",
            verify="重新体检本项变绿或报拦截。",
            code="SANDBOX_UNVERIFIED",
        )
    security = host_cfg.get("SecurityOpt") or []
    cap_drop = host_cfg.get("CapDrop") or []
    has_seccomp = any("seccomp" in str(opt) for opt in security)
    has_all_drop = "ALL" in cap_drop
    if has_seccomp and has_all_drop:
        logs.log("INFO", "沙箱隔离已启用")
        return _item(
            "codex_sandbox", "Codex 沙箱", "ok", "Terminal 沙箱隔离已启用",
            details={"seccomp": has_seccomp, "cap_drop_all": has_all_drop},
        )
    logs.log("ERROR", "沙箱隔离项缺失", code="SANDBOX_BLOCKED", seccomp=has_seccomp, cap_drop_all=has_all_drop)
    return _item(
        "codex_sandbox", "Codex 沙箱", "error", "Terminal 沙箱隔离配置不完整",
        impact="代码执行隔离可能被放宽，存在越界风险。",
        fix="按 compose.yaml 与 seccomp 配置核对 terminal 容器安全选项；不要放宽 cap_drop / seccomp。",
        verify="恢复隔离配置后重新体检本项变绿。",
        code="SANDBOX_BLOCKED",
        details={"seccomp": has_seccomp, "cap_drop_all": has_all_drop},
    )


async def probe_chatgpt_connect(ctx: ProbeContext, logs: DiagnosticsLogger) -> dict[str, Any]:
    token, auth_code = await _admin_token(ctx, logs)
    if not token:
        not_configured = auth_code == "AUTH_NOT_CONFIGURED"
        return _item(
            "chatgpt_connect", "ChatGPT Connect",
            "warn" if not_configured else "error",
            "连接器状态无法读取（管理员未配置或不可用）",
            impact="无法判断 ChatGPT 授权是否有效。",
            fix="先配置/恢复 WebUI 管理员凭据，再检查连接器授权。",
            verify="管理员登录正常后重新体检本项。",
            code=auth_code or "UPSTREAM_UNREACHABLE",
        )
    http = ctx.http_call or _default_http
    try:
        status, payload = await http(
            "GET", f"{ctx.webui_url}/siwc/admin/status",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=PROBE_TIMEOUT,
        )
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
        code = _http_error_code(exc)
        logs.log("ERROR", "连接器状态不可达", code=code)
        return _item(
            "chatgpt_connect", "ChatGPT Connect", "error", "ChatGPT 连接器不可达",
            impact="模型列表与对话可能不可用。",
            fix="确认 WebUI 容器正常；检查 ChatGPT Connect 函数是否启用。",
            verify="/siwc/admin/status 可访问，重新体检本项变绿。",
            code=code,
        )
    if status == 404:
        logs.log("WARN", "连接器路由缺失", code="CONNECTOR_ROUTE_MISSING")
        return _item(
            "chatgpt_connect", "ChatGPT Connect", "warn", "连接器路由未就绪（/siwc 404）",
            impact="ChatGPT 模型不可用。",
            fix="在 WebUI 启用 ChatGPT Connect 函数后按提示重启 webui 容器。",
            verify="访问 /siwc/admin 不再 404，重新体检本项变绿。",
            code="CONNECTOR_ROUTE_MISSING",
        )
    if status in (401, 403):
        logs.log("ERROR", "连接器管理员凭据被拒绝", code="AUTH_CREDENTIAL_INVALID")
        return _item(
            "chatgpt_connect", "ChatGPT Connect", "error", "连接器管理员凭据被拒绝",
            impact="无法读取连接器授权状态。",
            fix="核对 WebUI 管理员凭据后重新体检。",
            verify="管理员登录正常后本项变绿。",
            code="AUTH_CREDENTIAL_INVALID",
        )
    connected = isinstance(payload, dict) and bool(payload.get("connected"))
    if connected:
        logs.log("INFO", "ChatGPT Connect 已授权")
        return _item("chatgpt_connect", "ChatGPT Connect", "ok", "ChatGPT Connect 已授权并连接")
    pending = isinstance(payload, dict) and payload.get("pending")
    logs.log("WARN", "ChatGPT Connect 待授权", code="CONNECTOR_NOT_AUTHORIZED", pending=bool(pending))
    return _item(
        "chatgpt_connect", "ChatGPT Connect", "warn", "ChatGPT Connect 尚未授权",
        impact="ChatGPT 模型不可用。",
        fix="由机主本人登录 WebUI 打开 /siwc/admin 完成 Continue with ChatGPT 授权；助手不代点授权。",
        verify="授权完成后 /siwc/admin/status 显示 connected，重新体检本项变绿。",
        code="CONNECTOR_NOT_AUTHORIZED",
    )


async def probe_models(ctx: ProbeContext, logs: DiagnosticsLogger) -> dict[str, Any]:
    token, auth_code = await _admin_token(ctx, logs)
    if not token:
        not_configured = auth_code == "AUTH_NOT_CONFIGURED"
        return _item(
            "models", "已勾选模型",
            "warn" if not_configured else "error",
            "模型列表无法读取（管理员未配置或不可用）",
            impact="无法判断是否已暴露可用模型。",
            fix="先配置/恢复 WebUI 管理员凭据。",
            verify="管理员登录正常后重新体检本项。",
            code=auth_code or "UPSTREAM_UNREACHABLE",
        )
    http = ctx.http_call or _default_http
    try:
        status, payload = await http(
            "GET", f"{ctx.webui_url}/siwc/admin/models",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=PROBE_TIMEOUT,
        )
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
        code = _http_error_code(exc)
        logs.log("ERROR", "模型列表不可达", code=code)
        return _item(
            "models", "已勾选模型", "error", "模型列表接口不可达",
            impact="无法确认可用模型。",
            fix="确认连接器与 WebUI 正常后重新体检。",
            verify="模型接口可访问，重新体检本项变绿。",
            code=code,
        )
    if status in (401, 403):
        logs.log("ERROR", "模型列表凭据被拒绝", code="AUTH_CREDENTIAL_INVALID")
        return _item(
            "models", "已勾选模型", "error", "模型列表凭据被拒绝",
            impact="无法读取已勾选模型。",
            fix="核对管理员凭据后重新体检。",
            verify="管理员登录正常后本项变绿。",
            code="AUTH_CREDENTIAL_INVALID",
        )
    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        models = []
    enabled = [m for m in models if isinstance(m, dict) and m.get("enabled", True)]
    if enabled:
        logs.log("INFO", "已勾选模型", model_count=len(enabled))
        return _item(
            "models", "已勾选模型", "ok", f"已勾选 {len(enabled)} 个模型",
            details={"model_count": len(enabled)},
        )
    logs.log("WARN", "尚未勾选模型", code="MODEL_NOT_CONFIGURED")
    return _item(
        "models", "已勾选模型", "warn", "尚未在连接器中勾选可用模型",
        impact="对话时没有可选的 ChatGPT 模型。",
        fix="登录 WebUI 在 /siwc/admin 勾选需要暴露的模型并保存。",
        verify="模型选择器出现 ChatGPT 模型，重新体检本项变绿。",
        code="MODEL_NOT_CONFIGURED",
    )


async def _terminal_health_target(ctx: ProbeContext, logs: DiagnosticsLogger) -> dict[str, Any]:
    """Real reachability probe for the local terminal node (mirrors codex.py).

    Container Up is only a precondition: ``online`` requires the terminal
    ``/health`` endpoint to actually answer (status < 500). A running container
    whose health endpoint does not answer is reported offline, not online.
    """
    states, _ps_err = await _compose_ps_status(ctx)
    status_text = states.get("terminal", "")
    running = status_text.lower().startswith("up") or "running" in status_text.lower()

    token, _auth_code = await _admin_token(ctx, logs)
    machine = await _machine_registration(ctx, token)
    registered = machine["present"] if machine["checked"] else True
    enabled = machine["enabled"] if machine["checked"] else True
    configured = bool(registered and enabled)

    fields, _auth = await _read_codex_auth(ctx)
    access = fields.get("access") if fields else None
    logged_in = bool(access)
    if access:
        exp = _parse_jwt_expiry(access)
        if exp is not None and exp < time.time():
            logged_in = False

    online = False
    health_code: str | None = None
    if not running:
        detail = "终端容器未运行"
    else:
        shell_cmd = (
            'KEY=$(cat /run/secrets/terminal 2>/dev/null); '
            'if [ -z "$KEY" ]; then echo NOKEY; exit 3; fi; '
            'curl -s -o /dev/null -w "%{http_code}" -H "Authorization: Bearer $KEY" '
            'http://127.0.0.1:8000/health'
        )
        cmd = _compose_exec(ctx, "terminal", shell_cmd)
        try:
            rc, out, _err = await _run(ctx, cmd, PROBE_TIMEOUT)
        except OSError:
            detail = "Terminal 健康检查不可用"
        else:
            code_out = out.strip().splitlines()[-1].strip() if out.strip() else ""
            health_code = code_out or None
            if code_out == "NOKEY" or rc == 3:
                detail = "Terminal 接口密钥未配置"
            elif code_out in ("401", "403"):
                detail = "Terminal 接口鉴权失败"
            elif code_out.isdigit() and code_out != "000" and int(code_out) < 500:
                online = True
                detail = "终端在线"
            else:
                detail = "Terminal 健康检查未通过"

    return {
        "id": "local",
        "label": "本地电脑",
        "online": online,
        "configured": configured,
        "codex_logged_in": logged_in,
        "machine": "owu-terminal" if configured else None,
        "detail": detail,
        "health_code": health_code,
        "running": running,
        "registered": registered,
        "enabled": enabled,
    }


async def probe_codex_targets(ctx: ProbeContext, logs: DiagnosticsLogger) -> dict[str, Any]:
    local = await _terminal_health_target(ctx, logs)
    targets = [
        local,
        {"id": "cloud", "label": "云电脑", "online": False,
         "configured": False, "codex_logged_in": False,
         "machine": None, "detail": "未部署云电脑节点"},
    ]

    if not local["configured"]:
        code = "MACHINE_DISABLED" if local["registered"] else "MACHINE_NOT_REGISTERED"
        logs.log("WARN", "本地终端节点未登记或未启用", code=code)
        return _item(
            "codex_targets", "Codex 执行目标", "warn", "本地终端节点未登记或未启用",
            impact="Codex 模型无法绑定到本机执行节点。",
            fix="在 WebUI 机器登记中确认 owu-terminal 已添加并启用。",
            verify="机器登记恢复后重新体检本项。",
            code=code,
            details={"targets": targets},
        )
    if local["online"] and local["codex_logged_in"]:
        logs.log("INFO", "本地 Codex 节点在线")
        return _item(
            "codex_targets", "Codex 执行目标", "ok", "本地 Codex 节点在线",
            details={"targets": targets},
        )
    if local["online"]:
        logs.log("WARN", "本地节点在线但 Codex 未登录", code="AUTH_NOT_CONFIGURED")
        return _item(
            "codex_targets", "Codex 执行目标", "warn", "本地节点在线，但尚未完成 Codex 登录",
            impact="节点可达，但当前账号额度未接入，无法执行 Codex 任务。",
            fix="由机主本人在 terminal 容器完成 codex 登录；助手不代登录、不刷新令牌。",
            verify="Codex 登录态探测变绿后，重新体检本项变绿。",
            code="AUTH_NOT_CONFIGURED",
            details={"targets": targets},
        )
    logs.log("ERROR", "本地 Codex 节点离线", code="TARGET_OFFLINE")
    return _item(
        "codex_targets", "Codex 执行目标", "error", "本地 Codex 节点离线（health 不通）",
        impact="Codex 任务只能等待本地节点恢复后执行。",
        fix="确认 terminal 容器运行、私网内 /health 可响应；云电脑节点未部署属于未启用，不影响本机使用。",
        verify="terminal 容器健康检查通过后，重新体检本项变绿。",
        code="TARGET_OFFLINE",
        details={"targets": targets},
    )


async def probe_quota(ctx: ProbeContext, logs: DiagnosticsLogger) -> dict[str, Any]:
    fields, code = await _read_codex_auth(ctx)
    if code == "AUTH_NOT_CONFIGURED":
        logs.log("WARN", "额度数据源未登录", code="AUTH_NOT_CONFIGURED")
        return _item(
            "quota", "额度数据源", "warn", "本机 Codex 尚未登录，额度数据源不可用",
            impact="顶部额度横条将显示 --。",
            fix="由机主本人完成 codex 登录后，额度数据自动可读；诊断不返回额度数值、不落令牌。",
            verify="codex 登录有效后重新体检本项变绿。",
            code="AUTH_NOT_CONFIGURED",
            details={"source": "本机 Codex 登录的 ChatGPT 账号"},
        )
    if code == "CREDENTIAL_FILE_CORRUPT":
        logs.log("ERROR", "额度数据源认证文件损坏", code="CREDENTIAL_FILE_CORRUPT")
        return _item(
            "quota", "额度数据源", "error", "额度数据源认证文件损坏",
            impact="额度横条无法读取。",
            fix="重新登录 codex 生成完整认证文件。",
            verify="认证文件可解析后本项变绿。",
            code="CREDENTIAL_FILE_CORRUPT",
            details={"source": "本机 Codex 登录的 ChatGPT 账号"},
        )
    assert fields is not None
    access = fields.get("access")
    usage_state = "not_checked"
    usage_code: str | None = None
    if access and ctx.codex_usage_url:
        http = ctx.http_call or _default_http
        try:
            status, _ = await http(
                "GET", ctx.codex_usage_url,
                headers={"Authorization": f"Bearer {access}", "Accept": "application/json"},
                timeout=PROBE_TIMEOUT,
            )
            if status == 200:
                usage_state = "reachable"
            elif status in (401, 403):
                usage_state = "denied"
                usage_code = "TOKEN_EXPIRED"
            else:
                usage_state = f"http_{status}"
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
            usage_state = "unreachable"
    details = {
        "source": "本机 Codex 登录的 ChatGPT 账号",
        "has_token": bool(access),
        "usage": usage_state,
    }
    if usage_code == "TOKEN_EXPIRED":
        logs.log("ERROR", "额度令牌被拒绝", code="TOKEN_EXPIRED")
        return _item(
            "quota", "额度数据源", "error", "本机 Codex 登录令牌已过期或被撤销",
            impact="额度横条将无法读取，上游任务也会被拒绝。",
            fix="由机主本人重新完成 codex 登录；诊断不自动刷新或改写认证文件。",
            verify="codex login status 显示有效登录后重新体检本项变绿。",
            code="TOKEN_EXPIRED",
            details=details,
        )
    if usage_state == "unreachable":
        logs.log("WARN", "额度接口暂不可达", code="UPSTREAM_UNREACHABLE")
        return _item(
            "quota", "额度数据源", "warn", "额度数据源可读，但用量接口暂不可达",
            impact="额度横条可能暂时显示 --。",
            fix="确认网络与上游可用后重新体检。",
            verify="用量接口恢复 200 后本项变绿。",
            code="UPSTREAM_UNREACHABLE",
            details=details,
        )
    logs.log("INFO", "额度数据源可读", usage=usage_state)
    return _item(
        "quota", "额度数据源", "ok", "额度数据源可读（本机 Codex 账号）",
        details=details,
    )


async def probe_remote_entry(ctx: ProbeContext, logs: DiagnosticsLogger) -> dict[str, Any]:
    http = ctx.http_call or _default_http
    try:
        status, payload = await http(
            "GET", f"{ctx.remote_url}/__owu_remote/healthz", timeout=PROBE_TIMEOUT
        )
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
        code = "REMOTE_GATEWAY_DOWN"
        logs.log("ERROR", "远程网关不可达", code=code, error=_http_error_code(exc))
        return _item(
            "remote_entry", "远程入口", "error", "远程入口网关不可达",
            impact="外网/手机经网关访问的入口不可用（本机回环不受影响）。",
            fix="检查 owu-remote-gateway 服务是否启动；若暂不需要外网访问可忽略本项。",
            verify="网关 healthz 可访问后重新体检本项。",
            code=code,
        )
    configured = isinstance(payload, dict) and bool(payload.get("configured"))
    if configured:
        logs.log("INFO", "远程入口已配置")
        return _item(
            "remote_entry", "远程入口", "ok", "远程入口网关已配置并可达",
            details={"http_status": status},
        )
    logs.log("INFO", "远程入口未配置（未启用）", code="OPTIONAL_NOT_CONFIGURED")
    return _item(
        "remote_entry", "远程入口", "disabled", "远程入口尚未配置（未启用）",
        impact="仅本机回环可访问；手机/外网入口暂不可用，不影响本机使用。",
        fix="需要外网访问时，按 remote/ 模块文档完成 Tailscale 授权与 Passkey 注册。",
        verify="配置完成后 healthz 返回 configured=true，本项变绿。",
        code="OPTIONAL_NOT_CONFIGURED",
        details={"http_status": status},
    )


_VAULT_STATUS_MAP = {
    "unconfigured": ("disabled", "OPTIONAL_NOT_CONFIGURED", "加密凭据库尚未初始化（未启用）"),
    "locked": ("warn", "VAULT_LOCKED", "加密凭据库已锁定，需主密码解锁"),
    "ready": ("ok", None, "加密凭据库正常"),
    "corrupted": ("error", "VAULT_CORRUPT", "加密凭据库密文损坏"),
}


async def probe_vault(ctx: ProbeContext, logs: DiagnosticsLogger) -> dict[str, Any]:
    probe: Callable[..., Any] | None = None
    try:
        from . import vault as vault_mod  # type: ignore
        probe = getattr(vault_mod, "probe_vault", None)
    except ImportError:
        probe = None
    if probe is None:
        logs.log("INFO", "vault 模块未接入（未启用）", code="OPTIONAL_NOT_CONFIGURED")
        return _item(
            "vault", "加密内部凭据", "disabled", "加密凭据库模块尚未接入（未启用）",
            impact="单一入口密码与内部凭据托管能力暂不可用。",
            fix="待 OWU-013 凭据库模块接入后，本项自动纳入体检。",
            verify="模块接入后重新体检本项显示正常/待解锁状态。",
            code="OPTIONAL_NOT_CONFIGURED",
        )
    try:
        result = probe(ctx.data_dir)
        if asyncio.iscoroutine(result):
            result = await result
        status_value = getattr(result, "value", str(result))
    except Exception as exc:  # vault failure must not break the whole check
        logs.log("ERROR", "vault 探测异常", code="VAULT_CORRUPT", error=redact(repr(exc))[:280])
        return _item(
            "vault", "加密内部凭据", "error", "加密凭据库状态异常",
            impact="内部凭据可能无法解密使用。",
            fix="按凭据库文档检查主密码解锁与密文完整性。",
            verify="重新解锁/校验后重新体检本项。",
            code="VAULT_CORRUPT",
        )
    status, code, message = _VAULT_STATUS_MAP.get(
        str(status_value), ("warn", "VAULT_LOCKED", "加密凭据库状态待确认")
    )
    impacts = {
        "disabled": "凭据托管能力暂不可用，不影响本机基本使用。",
        "warn": "内部凭据暂不能解密使用，需先解锁。",
        "ok": "内部凭据可正常解密使用。",
        "error": "内部凭据可能无法解密使用。",
    }
    fixes = {
        "disabled": "需要单一入口密码时，按凭据库文档初始化 vault。",
        "warn": "由机主本人输入主密码解锁；助手不代填密码。",
        "ok": "无需处理。",
        "error": "备份后按凭据库文档校验密文完整性，必要时重新录入凭据。",
    }
    logs.log("INFO", message, code=code)
    return _item(
        "vault", "加密内部凭据", status, message,
        impact=impacts[status],
        fix=fixes[status],
        verify="重新体检本项显示对应状态。",
        code=code,
        details={"vault_status": str(status_value)},
    )


PROBES: dict[str, Callable[[ProbeContext, DiagnosticsLogger], Awaitable[dict[str, Any]]]] = {
    "wsl": probe_wsl,
    "docker": probe_docker,
    "webui": probe_webui,
    "terminal": probe_terminal,
    "shell": probe_shell,
    "ports": probe_ports,
    "disk": probe_disk,
    "webui_auth": probe_webui_auth,
    "terminal_auth": probe_terminal_auth,
    "codex_cli": probe_codex_cli,
    "codex_login": probe_codex_login,
    "codex_sandbox": probe_codex_sandbox,
    "chatgpt_connect": probe_chatgpt_connect,
    "models": probe_models,
    "codex_targets": probe_codex_targets,
    "quota": probe_quota,
    "remote_entry": probe_remote_entry,
    "vault": probe_vault,
}


# --------------------------------------------------------------------------- #
# Registry, collection, export
# --------------------------------------------------------------------------- #


class _LogRegistry:
    def __init__(self, data_dir: Path | str) -> None:
        self.data_dir = Path(data_dir)
        self._loggers: dict[str, DiagnosticsLogger] = {}

    def get(self, component: str) -> DiagnosticsLogger:
        if component not in self._loggers:
            self._loggers[component] = DiagnosticsLogger(self.data_dir / "logs", component)
        return self._loggers[component]

    def close(self) -> None:
        for logger in self._loggers.values():
            logger.close()


_CACHE: dict[str, Any] = {"status": None, "at": None}


_ITEM_NAMES = {pid: probe.__name__.replace("probe", "").replace("_", " ").title() for pid, probe in PROBES.items()}


def _fallback_item(pid: str, exc: BaseException) -> dict[str, Any]:
    name = _ITEM_NAMES.get(pid, pid)
    return _item(
        pid, name, "error", "探测过程出现未归类异常",
        impact="该环节状态未能确认。",
        fix="查看对应诊断日志；必要时重启对应服务后重新体检。",
        verify="重新体检本项给出明确状态。",
        code="UNKNOWN",
        details={"error": redact(repr(exc))[:280]},
    )


async def collect_status(ctx: ProbeContext | None = None, *, force: bool = False) -> dict[str, Any]:
    ctx = ctx or default_context()
    now = datetime.now(timezone.utc).astimezone()
    cached = _CACHE.get("status")
    if not force and cached is not None and _CACHE.get("at") is not None:
        age = (now - _CACHE["at"]).total_seconds()
        if age < CACHE_SECONDS:
            return cached

    registry = _LogRegistry(ctx.data_dir)
    coros = [PROBES[pid](ctx, registry.get(pid)) for pid in PROBE_IDS]
    results = await asyncio.wait_for(
        asyncio.gather(*coros, return_exceptions=True),
        timeout=OVERALL_DEADLINE,
    )
    items: list[dict[str, Any]] = []
    for pid, res in zip(PROBE_IDS, results):
        if isinstance(res, BaseException):
            registry.get(pid).log("ERROR", "探测异常", code="UNKNOWN", error=redact(repr(res))[:280])
            items.append(_fallback_item(pid, res))
        else:
            items.append(res)
    registry.close()

    overall, summary = _summarize(items)
    status = {
        "overall": overall,
        "summary": summary,
        "checked_at": _iso(now),
        "refresh_seconds": 30,
        "items": items,
    }
    _CACHE["status"] = status
    _CACHE["at"] = now
    return status


def export_report(status: dict[str, Any]) -> str:
    """Render a redacted plain-text report. No credentials are included."""
    lines: list[str] = []
    lines.append("OwuMobile 体检报告")
    lines.append(f"检查时间：{status.get('checked_at', '-')}")
    overall = status.get("overall", "unknown")
    lines.append(f"整体状态：{STATUS_LABELS.get(overall, overall)} — {status.get('summary', '')}")
    lines.append("")
    for item in status.get("items", []):
        status_label = STATUS_LABELS.get(item.get("status"), item.get("status", "?"))
        lines.append(f"● {status_label}｜{item.get('name', item.get('id'))}（{item.get('id')}）")
        lines.append(f"  状态：{item.get('message', '')}")
        if item.get("impact"):
            lines.append(f"  影响：{item['impact']}")
        if item.get("fix"):
            lines.append(f"  修复：{item['fix']}")
        if item.get("verify"):
            lines.append(f"  验证：{item['verify']}")
        lines.append(f"  日志：{item.get('log_file', '')}")
        code = item.get("code")
        if code:
            lines.append(f"  错误码：{code}")
        details = item.get("details") or {}
        if details:
            safe = redact_mapping(details)
            detail_str = " ".join(f"{k}={v}" for k, v in safe.items())
            lines.append(f"  摘要：{detail_str}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def get_component_logs(component: str, lines: int = 200, data_dir: Path | str | None = None) -> list[str]:
    base = Path(data_dir) if data_dir else default_context().data_dir
    logger = DiagnosticsLogger(base / "logs", component)
    try:
        return logger.tail(lines)
    finally:
        logger.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OwuMobile 一键体检（OWU-014）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--report", metavar="PATH", help="导出脱敏报告到文件")
    parser.add_argument("--component", help="只查看指定探测项 id")
    parser.add_argument("--data-dir", help="数据目录（默认取环境变量或 .local/shell）")
    args = parser.parse_args(argv)

    ctx = default_context(args.data_dir)
    status = asyncio.run(collect_status(ctx, force=True))
    if args.component:
        status = {**status, "items": [i for i in status["items"] if i["id"] == args.component]}

    report = export_report(status)
    if args.report:
        Path(args.report).write_text(report, encoding="utf-8")
    if args.json:
        print(json.dumps(status, ensure_ascii=False, indent=2))
    else:
        print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
