"""HTTP routes for the OwuMobile thin shell.

Routes:
- ``GET /`` and ``/assets/*``: the small mobile-first front end
- ``POST /api/register``: create shell user + mapped Open WebUI user + session
- ``POST /api/login`` / ``POST /api/logout``
- ``GET /api/me``: current shell user
- ``GET /api/chats``: current shell user's Open WebUI chat list
- ``GET /api/chats/{chat_id}``: read-only chat detail using the current user's upstream token
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from aiohttp import web

from . import codex, quota, status_adapter
from .config import Config
from .store import (
    Store,
    hash_password,
    load_or_create_secret,
    normalize_username,
    verify_password,
)
from .upstream import (
    UpstreamClient,
    UpstreamError,
    derive_upstream_email,
    derive_upstream_password,
    normalize_chat,
)

COOKIE_NAME = "owu_shell_session"
COOKIE_MAX_AGE = 10 * 365 * 24 * 3600  # persistent; refreshed on each authenticated visit
USERNAME_RE = re.compile(r"^[\w.-]{2,32}$", re.UNICODE)
CHAT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
ASSETS = {
    "app.js": "application/javascript",
    "style.css": "text/css",
}
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'"
)
CONFIG_KEY = web.AppKey("config", Config)
STORE_KEY = web.AppKey("store", Store)
SECRET_KEY = web.AppKey("secret", bytes)
REGISTER_LOCK_KEY = web.AppKey("register_lock", asyncio.Lock)
UPSTREAM_KEY = web.AppKey("upstream", UpstreamClient)
ACTIVE_KEY = web.AppKey("active", dict)


class ActiveGen:
    """In-memory record of an in-flight generation for one chat."""

    def __init__(self, user_id: str, chat_id: str):
        self.user_id = user_id
        self.chat_id = chat_id
        self.cancel_event = asyncio.Event()
        self.upstream_response: Any = None
        self.done = False
        self.content = ""
        self.reasoning = ""


@web.middleware
async def security_headers(request: web.Request, handler):
    try:
        response = await handler(request)
    except web.HTTPException as exc:
        response = exc
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.path.startswith("/api/") or request.path == "/":
        response.headers.setdefault("Cache-Control", "no-store")
    return response


def _json(payload, *, status: int = 200) -> web.Response:
    return web.json_response(payload, status=status)


def _error(status: int, message: str) -> web.Response:
    return _json({"error": message}, status=status)


def _set_session_cookie(response: web.Response, token: str, cfg: Config) -> None:
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=COOKIE_MAX_AGE,
        path="/",
        httponly=True,
        samesite="Lax",
        secure=cfg.cookie_secure,
    )


def _session_user(request: web.Request) -> tuple[dict | None, str | None]:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None, None
    user = request.app[STORE_KEY].get_user_by_session(token)
    if not user:
        return None, None
    return user, token


def _is_owner(request: web.Request, user: dict) -> bool:
    cfg: Config = request.app[CONFIG_KEY]
    store: Store = request.app[STORE_KEY]
    owner = store.resolve_owner_username(cfg.owner_username)
    return owner is not None and user.get("username_norm") == normalize_username(owner)


async def _read_json(request: web.Request) -> tuple[dict | None, web.Response | None]:
    try:
        data = await request.json()
    except Exception:
        return None, _error(400, "请求格式错误")
    if not isinstance(data, dict):
        return None, _error(400, "请求格式错误")
    return data, None


async def index(request: web.Request) -> web.Response:
    path = Path(request.app[CONFIG_KEY].static_dir) / "index.html"
    if not path.is_file():
        raise web.HTTPNotFound()
    response = web.Response(body=path.read_bytes(), content_type="text/html", charset="utf-8")
    response.headers["Content-Security-Policy"] = CSP
    return response


async def asset(request: web.Request) -> web.Response:
    name = request.match_info["name"]
    if name not in ASSETS:
        raise web.HTTPNotFound()
    path = Path(request.app[CONFIG_KEY].static_dir) / name
    if not path.is_file():
        raise web.HTTPNotFound()
    return web.Response(body=path.read_bytes(), content_type=ASSETS[name], charset="utf-8")


async def register(request: web.Request) -> web.Response:
    data, bad = await _read_json(request)
    if bad is not None:
        return bad
    username = data.get("username")
    password = data.get("password")
    if not isinstance(username, str) or not isinstance(password, str):
        return _error(400, "请输入用户名和密码")
    username = username.strip()
    if not USERNAME_RE.fullmatch(username):
        return _error(400, "用户名需为 2–32 位字母、数字、中文、下划线、点或连字符")
    if not (4 <= len(password) <= 128):
        return _error(400, "密码长度需为 4–128 位")

    cfg: Config = request.app[CONFIG_KEY]
    store: Store = request.app[STORE_KEY]
    upstream: UpstreamClient = request.app[UPSTREAM_KEY]
    secret: bytes = request.app[SECRET_KEY]
    username_norm = normalize_username(username)

    async with request.app[REGISTER_LOCK_KEY]:
        if store.username_exists(username_norm):
            return _error(409, "用户名已被占用")
        if cfg.owner_username and username_norm == normalize_username(cfg.owner_username):
            # The configured owner account must already exist (verified by the
            # operator before enabling this setting); a newcomer cannot claim
            # owner rights by registering the reserved name first.
            return _error(403, "该用户名已预留为机主账号，不能通过注册抢占")
        user_id = uuid.uuid4().hex
        upstream_email = derive_upstream_email(secret, username_norm)
        upstream_password = derive_upstream_password(secret, upstream_email)
        try:
            upstream_user_id = await upstream.create_user(
                name=username, email=upstream_email, password=upstream_password
            )
        except UpstreamError:
            return _error(502, "Open WebUI 暂不可用，注册失败")
        password_salt, password_hash = hash_password(password)
        try:
            store.insert_user(
                user_id=user_id,
                username=username,
                username_norm=username_norm,
                password_salt=password_salt,
                password_hash=password_hash,
                upstream_user_id=upstream_user_id,
                upstream_email=upstream_email,
            )
        except sqlite3.IntegrityError:
            return _error(409, "用户名已被占用")
        except sqlite3.Error:
            # Upstream user may already exist; a retry with the same username
            # reuses it through the deterministic email/signin recovery path.
            return _error(502, "本地保存失败，请重试")
        try:
            token = store.create_session(user_id)
        except sqlite3.Error:
            return _error(502, "注册已保存，请直接登录")
        response = _json({"username": username}, status=201)
        _set_session_cookie(response, token, cfg)
        return response


async def login(request: web.Request) -> web.Response:
    data, bad = await _read_json(request)
    if bad is not None:
        return bad
    username = data.get("username")
    password = data.get("password")
    if not isinstance(username, str) or not isinstance(password, str) or not username.strip():
        return _error(400, "请输入用户名和密码")

    user = request.app[STORE_KEY].get_user_by_username(normalize_username(username))
    if not user or not verify_password(password, user["password_salt"], user["password_hash"]):
        return _error(401, "用户名或密码错误")
    token = request.app[STORE_KEY].create_session(user["id"])
    response = _json({"username": user["username"]})
    _set_session_cookie(response, token, request.app[CONFIG_KEY])
    return response


async def logout(request: web.Request) -> web.Response:
    token = request.cookies.get(COOKIE_NAME)
    if token:
        request.app[STORE_KEY].delete_session(token)
    response = _json({"ok": True})
    response.del_cookie(COOKIE_NAME, path="/")
    return response


async def me(request: web.Request) -> web.Response:
    user, token = _session_user(request)
    if not user:
        return _error(401, "未登录")
    response = _json({"username": user["username"]})
    _set_session_cookie(response, token, request.app[CONFIG_KEY])
    return response


async def chats(request: web.Request) -> web.Response:
    user, token = _session_user(request)
    if not user:
        return _error(401, "未登录")
    try:
        result = await request.app[UPSTREAM_KEY].list_chats(
            user=user, secret=request.app[SECRET_KEY]
        )
    except UpstreamError:
        return _error(502, "Open WebUI 暂不可用，读取会话失败")
    response = _json({"chats": result})
    _set_session_cookie(response, token, request.app[CONFIG_KEY])
    return response


async def chat_detail(request: web.Request) -> web.Response:
    user, token = _session_user(request)
    if not user:
        return _error(401, "未登录")
    chat_id = request.match_info["chat_id"]
    if not CHAT_ID_RE.fullmatch(chat_id):
        return _error(404, "对话不存在或无权访问")
    try:
        payload = await request.app[UPSTREAM_KEY].get_chat(
            user=user, secret=request.app[SECRET_KEY], chat_id=chat_id
        )
    except UpstreamError as exc:
        if exc.status == 404:
            return _error(404, "对话不存在或无权访问")
        return _error(502, "Open WebUI 暂不可用，读取会话失败")
    chat = normalize_chat(payload)
    if not chat["id"]:
        chat["id"] = chat_id
    response = _json({"chat": chat})
    _set_session_cookie(response, token, request.app[CONFIG_KEY])
    return response


async def models(request: web.Request) -> web.Response:
    user, token = _session_user(request)
    if not user:
        return _error(401, "未登录")
    upstream = request.app[UPSTREAM_KEY]
    try:
        base = await upstream.list_models_admin()
        efforts = await upstream.admin_model_efforts()
    except UpstreamError:
        return _error(502, "Open WebUI 暂不可用，读取模型失败")

    model_list: list[dict[str, Any]] = []
    for entry in base:
        mid = entry.get("id")
        if not isinstance(mid, str):
            continue
        name = entry.get("name") or mid
        levels = efforts.get(mid)
        if not isinstance(levels, list):
            levels = []
        model_list.append(
            {
                "id": mid,
                "name": name,
                "display_name": re.sub(r"^ChatGPT/", "", str(name)),
                "reasoning_levels": levels,
                "default_reasoning_level": levels[0] if levels else "medium",
                "selected": False,
            }
        )
    default_model = model_list[0]["id"] if model_list else None
    response = _json({"default_model": default_model, "models": model_list})
    _set_session_cookie(response, token, request.app[CONFIG_KEY])
    return response


async def create_chat(request: web.Request) -> web.Response:
    user, token = _session_user(request)
    if not user:
        return _error(401, "未登录")
    data, bad = await _read_json(request)
    if bad is not None:
        return bad
    model = data.get("model") if isinstance(data.get("model"), str) else None
    upstream = request.app[UPSTREAM_KEY]
    try:
        res = await upstream.create_chat(user=user, secret=request.app[SECRET_KEY], model=model)
    except UpstreamError:
        return _error(502, "Open WebUI 暂不可用，新建会话失败")
    chat_obj = res.get("chat") if isinstance(res.get("chat"), dict) else res
    chat_id = chat_obj.get("id") or res.get("id")
    title = chat_obj.get("title") or res.get("title") or ""
    response = _json({"chat": {"id": chat_id, "title": title}}, status=201)
    _set_session_cookie(response, token, request.app[CONFIG_KEY])
    return response


async def _require_chat_owner(
    request: web.Request, user: dict, chat_id: str
) -> tuple[dict | None, web.Response | None]:
    upstream = request.app[UPSTREAM_KEY]
    try:
        payload = await upstream.get_chat(user=user, secret=request.app[SECRET_KEY], chat_id=chat_id)
    except UpstreamError as exc:
        if exc.status == 404:
            return None, _error(404, "对话不存在或无权访问")
        return None, _error(502, "Open WebUI 暂不可用，读取会话失败")
    return payload, None


async def send_messages(request: web.Request) -> web.Response:
    user, token = _session_user(request)
    if not user:
        return _error(401, "未登录")
    data, bad = await _read_json(request)
    if bad is not None:
        return bad
    content = data.get("content")
    if not isinstance(content, str) or not content.strip():
        return _error(400, "消息内容不能为空")
    model = data.get("model") if isinstance(data.get("model"), str) else None
    level = data.get("reasoning_level") if isinstance(data.get("reasoning_level"), str) else None
    attachment_ids = data.get("attachment_ids") or []
    if not isinstance(attachment_ids, list) or not all(isinstance(x, str) for x in attachment_ids):
        return _error(400, "附件参数非法")

    chat_id = request.match_info["chat_id"]
    if not CHAT_ID_RE.fullmatch(chat_id):
        return _error(404, "对话不存在或无权访问")

    upstream = request.app[UPSTREAM_KEY]
    secret = request.app[SECRET_KEY]
    active = request.app[ACTIVE_KEY]

    payload, err = await _require_chat_owner(request, user, chat_id)
    if err is not None:
        return err

    for fid in attachment_ids:
        meta = await upstream.get_file_meta(user=user, secret=secret, file_id=fid)
        if meta is None:
            return _error(404, "附件不存在或无权访问")

    if chat_id in active:
        return _error(409, "会话正在生成中，请稍候")

    chat = normalize_chat(payload)
    history = [
        {"role": msg["role"], "content": msg["content"]}
        for msg in chat["messages"]
        if msg.get("content")
    ]
    user_msg: dict[str, Any] = {"role": "user", "content": content}
    if attachment_ids:
        user_msg["files"] = attachment_ids

    payload_body: dict[str, Any] = {
        "messages": history + [user_msg],
        "stream": True,
        "chat_id": chat_id,
        "metadata": {"chat_id": chat_id},
    }
    if model:
        payload_body["model"] = model
    if level:
        payload_body["reasoning_effort"] = level
        payload_body["reasoning"] = {"effort": level, "summary": "auto"}

    try:
        resp = await upstream.completion_stream(user=user, secret=secret, payload=payload_body)
    except UpstreamError:
        return _error(502, "Open WebUI 暂不可用，发送失败")
    if resp.status != 200:
        await resp.read()
        if resp.status == 400:
            return _error(400, "模型或参数不被支持")
        return _error(502, "Open WebUI 暂不可用，发送失败")

    gen = ActiveGen(user["id"], chat_id)
    gen.upstream_response = resp
    active[chat_id] = gen

    response = web.StreamResponse(
        status=200,
        headers={
            "Content-Type": "text/event-stream",
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )
    await response.prepare(request)

    async def emit(event: dict[str, Any]) -> None:
        await response.write(f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode("utf-8"))

    user_msg_id = uuid.uuid4().hex
    assistant_msg_id = uuid.uuid4().hex
    await emit(
        {
            "type": "start",
            "chat_id": chat_id,
            "user_message_id": user_msg_id,
            "assistant_message_id": assistant_msg_id,
        }
    )

    try:
        buffer = ""
        async for chunk in resp.content.iter_any():
            if gen.cancel_event.is_set():
                break
            buffer += chunk.decode("utf-8", errors="ignore")
            while "\n\n" in buffer:
                block, buffer = buffer.split("\n\n", 1)
                for line in block.split("\n"):
                    line = line.strip()
                    if not line or line.startswith(":"):
                        continue
                    if not line.startswith("data: "):
                        continue
                    raw = line[6:]
                    if raw == "[DONE]":
                        continue
                    try:
                        frame = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    choices = frame.get("choices") or [{}]
                    delta = (choices[0].get("delta") or {}) if choices else {}
                    content_delta = delta.get("content")
                    if isinstance(content_delta, str) and content_delta:
                        gen.content += content_delta
                        await emit({"type": "content", "delta": content_delta})
                    reasoning_delta = delta.get("reasoning_content") or delta.get("reasoning")
                    if isinstance(reasoning_delta, str) and reasoning_delta:
                        gen.reasoning += reasoning_delta
                        await emit({"type": "reasoning", "delta": reasoning_delta})
                    tool_calls = delta.get("tool_calls")
                    if isinstance(tool_calls, list):
                        for call in tool_calls:
                            function = call.get("function") or {}
                            await emit(
                                {
                                    "type": "tool",
                                    "name": function.get("name") or "tool",
                                    "status": "running",
                                    "summary": call.get("arguments") or "",
                                }
                            )
        try:
            fresh = await upstream.get_chat(user=user, secret=secret, chat_id=chat_id)
            fresh_chat = normalize_chat(fresh)
            last = fresh_chat["messages"][-1] if fresh_chat["messages"] else None
            if last:
                await emit({"type": "snapshot", "message": last})
        except UpstreamError:
            pass
        await emit({"type": "done", "message_id": assistant_msg_id})
    except (asyncio.CancelledError, ConnectionError, OSError):
        await emit({"type": "error", "message": "连接中断，未收到完整回复", "code": "stream_interrupted"})
    finally:
        active.pop(chat_id, None)
        gen.done = True
    return response


async def stop_chat(request: web.Request) -> web.Response:
    user, token = _session_user(request)
    if not user:
        return _error(401, "未登录")
    chat_id = request.match_info["chat_id"]
    if not CHAT_ID_RE.fullmatch(chat_id):
        return _error(404, "对话不存在或无权访问")
    upstream = request.app[UPSTREAM_KEY]
    secret = request.app[SECRET_KEY]
    _, err = await _require_chat_owner(request, user, chat_id)
    if err is not None:
        return err

    active = request.app[ACTIVE_KEY]
    gen = active.get(chat_id)
    runs: list[str] = []
    try:
        runs = await upstream.list_runs(user=user, secret=secret, chat_id=chat_id)
    except UpstreamError:
        runs = []
    for run_id in runs:
        try:
            await upstream.cancel_run(run_id)
        except UpstreamError:
            pass
    if gen is not None:
        gen.cancel_event.set()
        if gen.upstream_response is not None:
            gen.upstream_response.close()
        active.pop(chat_id, None)
    response = _json({"ok": True, "stopped": gen is not None or bool(runs)})
    _set_session_cookie(response, token, request.app[CONFIG_KEY])
    return response


async def chat_status(request: web.Request) -> web.Response:
    user, token = _session_user(request)
    if not user:
        return _error(401, "未登录")
    chat_id = request.match_info["chat_id"]
    if not CHAT_ID_RE.fullmatch(chat_id):
        return _error(404, "对话不存在或无权访问")
    upstream = request.app[UPSTREAM_KEY]
    secret = request.app[SECRET_KEY]
    payload, err = await _require_chat_owner(request, user, chat_id)
    if err is not None:
        return err
    try:
        runs = await upstream.list_runs(user=user, secret=secret, chat_id=chat_id)
    except UpstreamError as exc:
        if exc.status == 404:
            return _error(404, "对话不存在或无权访问")
        return _error(502, "Open WebUI 暂不可用，读取状态失败")
    active = request.app[ACTIVE_KEY]
    gen = active.get(chat_id)
    state = "generating" if (runs or gen is not None) else "idle"
    chat = normalize_chat(payload)
    messages = chat["messages"]
    message_id = messages[-1]["id"] if messages else None
    response = _json(
        {"state": state, "saved": bool(messages), "message_id": message_id}
    )
    _set_session_cookie(response, token, request.app[CONFIG_KEY])
    return response


async def edit_message(request: web.Request) -> web.Response:
    user, token = _session_user(request)
    if not user:
        return _error(401, "未登录")
    chat_id = request.match_info["chat_id"]
    message_id = request.match_info["message_id"]
    if not CHAT_ID_RE.fullmatch(chat_id) or not CHAT_ID_RE.fullmatch(message_id):
        return _error(404, "消息不存在或无权访问")
    data, bad = await _read_json(request)
    if bad is not None:
        return bad
    content = data.get("content")
    if not isinstance(content, str) or not content.strip():
        return _error(400, "消息内容不能为空")
    _, err = await _require_chat_owner(request, user, chat_id)
    if err is not None:
        return err
    upstream = request.app[UPSTREAM_KEY]
    ok = await upstream.update_message(
        user=user, secret=request.app[SECRET_KEY], chat_id=chat_id,
        message_id=message_id, content=content,
    )
    if not ok:
        return _error(502, "Open WebUI 暂不可用，保存失败")
    response = _json({"ok": True})
    _set_session_cookie(response, token, request.app[CONFIG_KEY])
    return response


async def delete_message(request: web.Request) -> web.Response:
    user, token = _session_user(request)
    if not user:
        return _error(401, "未登录")
    chat_id = request.match_info["chat_id"]
    message_id = request.match_info["message_id"]
    if not CHAT_ID_RE.fullmatch(chat_id) or not CHAT_ID_RE.fullmatch(message_id):
        return _error(404, "消息不存在或无权访问")
    _, err = await _require_chat_owner(request, user, chat_id)
    if err is not None:
        return err
    upstream = request.app[UPSTREAM_KEY]
    ok = await upstream.delete_message(
        user=user, secret=request.app[SECRET_KEY], chat_id=chat_id, message_id=message_id,
    )
    if not ok:
        return _error(502, "Open WebUI 暂不可用，删除失败")
    response = _json({"ok": True})
    _set_session_cookie(response, token, request.app[CONFIG_KEY])
    return response


async def upload_file(request: web.Request) -> web.Response:
    user, token = _session_user(request)
    if not user:
        return _error(401, "未登录")
    upstream = request.app[UPSTREAM_KEY]
    try:
        multipart = await request.multipart()
    except Exception:
        return _error(400, "上传格式错误")
    field = await multipart.next()
    if field is None or not field.filename:
        return _error(400, "缺少文件")
    data = await field.read()
    mime = field.headers.get("Content-Type")
    try:
        res = await upstream.upload_file(
            user=user,
            secret=request.app[SECRET_KEY],
            filename=field.filename,
            mime=mime,
            data=data,
        )
    except UpstreamError:
        return _error(502, "Open WebUI 暂不可用，上传失败")
    meta = res.get("meta") if isinstance(res.get("meta"), dict) else {}
    file_entry = {
        "id": res.get("id"),
        "name": res.get("filename") or meta.get("name") or field.filename,
        "size": meta.get("size"),
        "mime": meta.get("content_type") or mime,
        "download_url": f"/api/files/{res.get('id')}",
        "source": "upload",
    }
    response = _json({"file": file_entry}, status=201)
    _set_session_cookie(response, token, request.app[CONFIG_KEY])
    return response


async def download_file(request: web.Request) -> web.Response:
    user, token = _session_user(request)
    if not user:
        return _error(401, "未登录")
    file_id = request.match_info["file_id"]
    upstream = request.app[UPSTREAM_KEY]
    secret = request.app[SECRET_KEY]
    meta = await upstream.get_file_meta(user=user, secret=secret, file_id=file_id)
    if meta is None:
        return _error(404, "文件不存在或无权访问")
    try:
        data, headers = await upstream.download_file(user=user, secret=secret, file_id=file_id)
    except UpstreamError as exc:
        if exc.status == 404:
            return _error(404, "文件不存在或无权访问")
        return _error(502, "Open WebUI 暂不可用，下载失败")
    filename = meta.get("filename") or (meta.get("meta") or {}).get("name") or file_id
    disposition = f"attachment; filename*=UTF-8''{filename}"
    response = web.Response(
        body=data,
        content_type=headers.get("Content-Type", "application/octet-stream"),
        headers={"Content-Disposition": disposition},
    )
    _set_session_cookie(response, token, request.app[CONFIG_KEY])
    return response


async def quota_route(request: web.Request) -> web.Response:
    user, token = _session_user(request)
    if not user:
        return _error(401, "未登录")
    cfg: Config = request.app[CONFIG_KEY]
    if not _is_owner(request, user):
        return _error(403, "额度信息仅机主可见")
    auth_path = cfg.codex_auth_path or Path.home() / ".codex" / "auth.json"
    result = await quota.fetch_quota(auth_path, cfg.quota_url)
    response = _json(result)
    _set_session_cookie(response, token, cfg)
    return response


async def codex_targets(request: web.Request) -> web.Response:
    user, token = _session_user(request)
    if not user:
        return _error(401, "未登录")
    if not _is_owner(request, user):
        return _error(403, "Codex 终端执行仅机主可用")
    result = await codex.build_targets(request.app[UPSTREAM_KEY])
    response = _json(result)
    _set_session_cookie(response, token, request.app[CONFIG_KEY])
    return response


async def _selected_target(request: web.Request) -> dict[str, Any]:
    result = await codex.build_targets(request.app[UPSTREAM_KEY])
    target_id = request.query.get("target") or result["default_target"]
    return next((t for t in result["targets"] if t["id"] == target_id), result["targets"][0])


def _codex_error(exc: codex.CodexUnavailable) -> web.Response:
    return _error(exc.status, exc.message)


async def codex_sessions_list(request: web.Request) -> web.Response:
    user, token = _session_user(request)
    if not user:
        return _error(401, "未登录")
    if not _is_owner(request, user):
        return _error(403, "Codex 终端执行仅机主可用")
    try:
        target = await _selected_target(request)
        codex.require_available(target)
    except codex.CodexUnavailable as exc:
        return _codex_error(exc)
    response = _json({"sessions": []})
    _set_session_cookie(response, token, request.app[CONFIG_KEY])
    return response


async def codex_sessions_create(request: web.Request) -> web.Response:
    user, token = _session_user(request)
    if not user:
        return _error(401, "未登录")
    if not _is_owner(request, user):
        return _error(403, "Codex 终端执行仅机主可用")
    data, bad = await _read_json(request)
    if bad is not None:
        return bad
    target_id = data.get("target")
    result = await codex.build_targets(request.app[UPSTREAM_KEY])
    target = next((t for t in result["targets"] if t["id"] == target_id), None)
    try:
        codex.require_available(target)
    except codex.CodexUnavailable as exc:
        return _codex_error(exc)
    response = _json({"session": {"id": None, "title": "", "target": target_id, "workdir": "", "status": "blocked"}})
    _set_session_cookie(response, token, request.app[CONFIG_KEY])
    return response


async def _codex_session_owner(request: web.Request, session_id: str) -> web.Response | None:
    user, _token = _session_user(request)
    if not user:
        return _error(401, "未登录")
    if not _is_owner(request, user):
        return _error(403, "Codex 终端执行仅机主可用")
    # Session records are bound to the shell user once the terminal is wired.
    # The terminal is currently unreachable, so session reads fail closed.
    return _error(503, codex.BLOCKED_MESSAGE)


async def codex_session_detail(request: web.Request) -> web.Response:
    resp = await _codex_session_owner(request, request.match_info["session_id"])
    return resp


async def codex_session_message(request: web.Request) -> web.Response:
    resp = await _codex_session_owner(request, request.match_info["session_id"])
    return resp


async def codex_session_stop(request: web.Request) -> web.Response:
    resp = await _codex_session_owner(request, request.match_info["session_id"])
    return resp


async def _status_payload(request: web.Request, force: bool = False) -> dict[str, Any]:
    cfg: Config = request.app[CONFIG_KEY]
    return await status_adapter.collect_status(cfg, force=force)


def _basic_status_payload() -> dict[str, Any]:
    """Sanitized availability summary for non-owner users; no internal probes."""
    checked_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    return {
        "scope": "basic",
        "overall": "ok",
        "summary": "基础入口可访问；详细诊断、日志与报告仅机主可见",
        "checked_at": checked_at,
        "refresh_seconds": 30,
        "items": [
            {
                "id": "entry",
                "name": "服务入口",
                "status": "ok",
                "message": "薄壳入口可正常访问",
                "checked_at": checked_at,
            },
            {
                "id": "diagnostics",
                "name": "详细诊断",
                "status": "disabled",
                "message": "仅机主可查看详细体检、日志与报告",
                "checked_at": checked_at,
            },
        ],
    }


async def status(request: web.Request) -> web.Response:
    user, token = _session_user(request)
    if not user:
        return _error(401, "未登录")
    if _is_owner(request, user):
        payload = {**await _status_payload(request), "scope": "owner"}
    else:
        payload = _basic_status_payload()
    response = _json(payload)
    _set_session_cookie(response, token, request.app[CONFIG_KEY])
    return response


async def status_check(request: web.Request) -> web.Response:
    user, token = _session_user(request)
    if not user:
        return _error(401, "未登录")
    if not _is_owner(request, user):
        return _error(403, "主动诊断仅机主可用")
    payload = {**await _status_payload(request, force=True), "scope": "owner"}
    response = _json(payload)
    _set_session_cookie(response, token, request.app[CONFIG_KEY])
    return response


async def status_report(request: web.Request) -> web.Response:
    user, token = _session_user(request)
    if not user:
        return _error(401, "未登录")
    if not _is_owner(request, user):
        return _error(403, "详细报告仅机主可见")
    payload = await _status_payload(request)
    report = status_adapter.build_report(payload)
    if not isinstance(report, str):
        report = json.dumps(report, ensure_ascii=False, indent=2)
    response = web.Response(
        body=report.encode("utf-8"),
        content_type="text/plain",
        charset="utf-8",
        headers={"Content-Disposition": 'attachment; filename="owu-status-report.txt"'},
    )
    _set_session_cookie(response, token, request.app[CONFIG_KEY])
    return response


async def status_logs(request: web.Request) -> web.Response:
    user, token = _session_user(request)
    if not user:
        return _error(401, "未登录")
    if not _is_owner(request, user):
        return _error(403, "诊断日志仅机主可见")
    component = request.match_info["component"]
    try:
        lines = int(request.query.get("lines", "200"))
    except ValueError:
        lines = 200
    cfg: Config = request.app[CONFIG_KEY]
    response = _json(status_adapter.component_logs(component, lines, data_dir=cfg.data_dir))
    _set_session_cookie(response, token, request.app[CONFIG_KEY])
    return response


def create_app(cfg: Config) -> web.Application:
    app = web.Application(middlewares=[security_headers])
    app[CONFIG_KEY] = cfg
    app[STORE_KEY] = Store(cfg.data_dir)
    app[SECRET_KEY] = load_or_create_secret(cfg.data_dir)
    app[REGISTER_LOCK_KEY] = asyncio.Lock()
    app[UPSTREAM_KEY] = None
    app[ACTIVE_KEY] = {}

    async def _startup(app_: web.Application) -> None:
        app_[UPSTREAM_KEY] = UpstreamClient(
            cfg.upstream,
            cfg.admin_email,
            cfg.admin_password,
            timeout=cfg.upstream_timeout,
        )

    async def _cleanup(app_: web.Application) -> None:
        upstream = app_.get(UPSTREAM_KEY)
        if upstream is not None:
            await upstream.close()

    app.on_startup.append(_startup)
    app.on_cleanup.append(_cleanup)

    app.router.add_get("/", index)
    app.router.add_get("/assets/{name}", asset)
    app.router.add_post("/api/register", register)
    app.router.add_post("/api/login", login)
    app.router.add_post("/api/logout", logout)
    app.router.add_get("/api/me", me)
    app.router.add_get("/api/chats", chats)
    app.router.add_get("/api/chats/{chat_id}", chat_detail)
    app.router.add_get("/api/models", models)
    app.router.add_post("/api/chats", create_chat)
    app.router.add_post("/api/chats/{chat_id}/messages", send_messages)
    app.router.add_post("/api/chats/{chat_id}/messages/{message_id}", edit_message)
    app.router.add_delete("/api/chats/{chat_id}/messages/{message_id}", delete_message)
    app.router.add_post("/api/chats/{chat_id}/stop", stop_chat)
    app.router.add_get("/api/chats/{chat_id}/status", chat_status)
    app.router.add_post("/api/files", upload_file)
    app.router.add_get("/api/files/{file_id}", download_file)
    app.router.add_get("/api/quota", quota_route)
    app.router.add_get("/api/codex/targets", codex_targets)
    app.router.add_get("/api/codex/sessions", codex_sessions_list)
    app.router.add_post("/api/codex/sessions", codex_sessions_create)
    app.router.add_get("/api/codex/sessions/{session_id}", codex_session_detail)
    app.router.add_post("/api/codex/sessions/{session_id}/messages", codex_session_message)
    app.router.add_post("/api/codex/sessions/{session_id}/stop", codex_session_stop)
    app.router.add_get("/api/status", status)
    app.router.add_post("/api/status/check", status_check)
    app.router.add_get("/api/status/report", status_report)
    app.router.add_get("/api/status/logs/{component}", status_logs)
    return app