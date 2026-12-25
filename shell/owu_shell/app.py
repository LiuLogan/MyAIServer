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
import re
import sqlite3
import uuid
from pathlib import Path

from aiohttp import web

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


def create_app(cfg: Config) -> web.Application:
    app = web.Application(middlewares=[security_headers])
    app[CONFIG_KEY] = cfg
    app[STORE_KEY] = Store(cfg.data_dir)
    app[SECRET_KEY] = load_or_create_secret(cfg.data_dir)
    app[REGISTER_LOCK_KEY] = asyncio.Lock()
    app[UPSTREAM_KEY] = None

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
    return app