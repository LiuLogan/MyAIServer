"""HTTP/WS application: gateway endpoints, session checks and reverse proxy."""

from __future__ import annotations

import asyncio
import importlib
import json
import logging
import secrets
import time
from ipaddress import ip_address
from urllib.parse import quote, urlparse

from aiohttp import (
    ClientError,
    ClientSession,
    ClientTimeout,
    DummyCookieJar,
    UnixConnector,
    web,
    WSMsgType,
)
from webauthn.helpers import base64url_to_bytes
from yarl import URL

from . import device_gateway as dg, model_permissions, pages, webauthn_flow
from .challenges import ChallengeStore
from .config import Config
from .policy import classify_path, safe_next
from .ratelimit import FailureLimiter
from .store import CredentialExistsError, Store
from .webauthn_flow import FlowError

SESSION_COOKIE = "owu_remote_session"
FLOW_COOKIE = "owu_remote_flow"
DEVICE_COOKIE = "owu_device"
DEVICE_TRUST_TTL = 180 * 24 * 60 * 60  # 180 days browser device trust
MANAGE_COOKIE = "owu_remote_manage"
SELF_PREFIX = "/__owu_remote"

HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
}

logger = logging.getLogger("owu_remote")

# Loaded lazily/optionally so passkey mode keeps working independently.
device_page = None
device_signin = None


def _device_module(name: str):
    module = globals().get(name)
    if module is not None:
        return module
    try:
        module = importlib.import_module(f".{name}", __package__)
    except Exception:
        logger.warning("%s module unavailable", name)
        return None
    globals()[name] = module
    return module


class _BodyTooLarge(Exception):
    pass


# ---------------------------------------------------------------------------
# Response helpers
# ---------------------------------------------------------------------------


def _base_headers(resp: web.StreamResponse, html_page: bool = False) -> None:
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    if html_page:
        resp.headers["Content-Security-Policy"] = pages.CSP


def json_response(data: dict, status: int = 200) -> web.Response:
    resp = web.json_response(data, status=status)
    _base_headers(resp)
    return resp


def html_response(body: str, status: int = 200) -> web.Response:
    resp = web.Response(
        text=body, content_type="text/html", charset="utf-8", status=status
    )
    _base_headers(resp, html_page=True)
    return resp


def _set_session_cookie(
    resp: web.Response,
    token: str,
    cfg: Config,
    *,
    max_age: int | None = None,
    secure: bool | None = None,
) -> None:
    resp.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=cfg.session_ttl if max_age is None else max_age,
        httponly=True,
        samesite="Lax",
        path="/",
        secure=cfg.cookie_secure if secure is None else secure,
    )


def _set_device_cookie(resp: web.Response, token: str, cfg: Config) -> None:
    """Long-lived browser device trust cookie (only a hash is stored server-side)."""
    resp.set_cookie(
        DEVICE_COOKIE,
        token,
        max_age=DEVICE_TRUST_TTL,
        httponly=True,
        samesite="Lax",
        path="/",
        secure=cfg.cookie_secure or cfg.is_https,
    )


def _set_flow_cookie(resp: web.Response, flow: str, cfg: Config) -> None:
    resp.set_cookie(
        FLOW_COOKIE,
        flow,
        max_age=cfg.challenge_ttl,
        httponly=True,
        samesite="Lax",
        path=SELF_PREFIX,
        secure=cfg.cookie_secure,
    )


def _clear_cookie(
    resp: web.Response, name: str, path: str, *, secure: bool = False
) -> None:
    resp.set_cookie(
        name,
        "",
        max_age=0,
        expires=0,
        httponly=True,
        samesite="Lax",
        path=path,
        secure=secure,
    )


_FALLBACK_SESSION_NOTICE = (
    '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
    "<title>当前浏览器已登录普通账号</title></head><body>"
    "<h1>当前浏览器已登录普通账号</h1>"
    "<p>当前浏览器已登录普通账号，请点击退出或使用无痕窗口 / 另一浏览器打开管理员页。</p>"
    '<form method="post" action="/__owu_remote/logout">'
    '<button type="submit">退出当前账号</button></form>'
    '<p><a href="/">进入 LocalGPT</a></p>'
    "</body></html>"
)


def _session_notice_page() -> str:
    module = _device_module("device_page")
    renderer = getattr(module, "session_notice_page", None) if module is not None else None
    if callable(renderer):
        try:
            body = renderer()
            if isinstance(body, str) and body:
                return body
        except Exception:
            logger.warning("session notice page render failed")
    return _FALLBACK_SESSION_NOTICE


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------


def create_app(
    cfg: Config,
    store: Store,
    *,
    client_session: ClientSession | None = None,
    challenges: ChallengeStore | None = None,
    limiter: FailureLimiter | None = None,
) -> web.Application:
    # Only WebAuthn JSON uses Request.read(). Proxy uploads have their own limit.
    app = web.Application(client_max_size=128 * 1024)
    app["cfg"] = cfg
    app["store"] = store
    app["challenges"] = challenges or ChallengeStore()
    app["limiter"] = limiter or FailureLimiter(cfg.max_failures, cfg.failure_window)
    app["device_limiter"] = FailureLimiter(cfg.max_failures, cfg.failure_window)
    app["manage_limiter"] = FailureLimiter(cfg.max_failures, cfg.failure_window)
    app["register_lock"] = asyncio.Lock()
    # ClientSession 必须在事件循环已运行时创建，因此在 on_startup 里惰性创建
    # （aiohttp 3.x 的 ClientSession() 构造器会调用 asyncio.get_running_loop()）。
    app["client_session"] = client_session
    app["owns_session"] = client_session is None

    async def _on_startup(_app: web.Application) -> None:
        if _app["owns_session"] and _app["client_session"] is None:
            _app["client_session"] = ClientSession(cookie_jar=DummyCookieJar())
        # 过期会话/录入令牌只在启动时清理（单进程、单用户；运行期不保留过期哈希）。
        try:
            _app["store"].purge_expired()
        except Exception:  # pragma: no cover - maintenance best effort
            logger.warning("purge_expired failed", exc_info=True)

    app.on_startup.append(_on_startup)

    app.add_routes(
        [
            web.get("/__owu_remote/healthz", healthz),
            web.get("/__owu_remote/login", login_page),
            web.post("/__owu_remote/device/login", device_login),
            web.post("/__owu_remote/device/register", device_register),
            web.get("/__owu_remote/manage", manage_page_view),
            web.get("/__owu_remote/manage/session", manage_session_status),
            web.post("/__owu_remote/manage/options", manage_options),
            web.post("/__owu_remote/manage/verify", manage_verify),
            web.post("/__owu_remote/manage/data", manage_data),
            web.post("/__owu_remote/manage/issue", manage_issue),
            web.post("/__owu_remote/manage/models", manage_models),
            web.post("/__owu_remote/manage/logout", manage_logout),
            web.post("/__owu_remote/auth/options", auth_options),
            web.post("/__owu_remote/auth/verify", auth_verify),
            web.post("/__owu_remote/logout", logout),
            web.post("/__owu_remote/logout-all", logout_all),
            web.get("/__owu_remote/enroll", enroll_page),
            web.post("/__owu_remote/enroll/options", enroll_options),
            web.post("/__owu_remote/enroll/verify", enroll_verify),
            web.get("/__owu_remote/account", account_page),
            web.post("/__owu_remote/account/passkey/options", account_passkey_options),
            web.post("/__owu_remote/account/passkey/verify", account_passkey_verify),
            web.view("/{tail:.*}", proxy_handler),
        ]
    )

    async def _on_cleanup(_app: web.Application) -> None:
        if _app["owns_session"] and _app["client_session"] is not None:
            await _app["client_session"].close()

    app.on_cleanup.append(_on_cleanup)
    return app


def _get_session(store: Store, token: str | None, cfg: Config, *, touch: bool = True) -> dict | None:
    """Look up a session and enforce strict separation between auth modes.

    Wrong-mode tokens are rejected without touching last_seen_at so a legacy
    passkey session cannot be kept alive while invite mode is active.
    """
    if not token:
        return None
    idle = cfg.active_session_idle
    session = store.get_session(token, idle, touch=False)
    if not dg.session_matches_mode(session, cfg.auth_mode):
        return None
    if touch:
        session = store.get_session(token, idle, touch=True) or session
    return session


def _session(request: web.Request) -> dict | None:
    cfg: Config = request.app["cfg"]
    store: Store = request.app["store"]
    token = request.cookies.get(SESSION_COOKIE)
    return _get_session(store, token, cfg)


def _client_ip(request: web.Request) -> str:
    """Rate-limit key.

    Default (``trust_proxy=False``): the direct peer address, so inbound
    X-Forwarded-For cannot be spoofed.  Behind the Tailscale Funnel hop this is
    the loopback tailscaled address for every public client, which makes the
    bucket global; enable ``OWU_REMOTE_TRUST_PROXY`` only after confirming the
    Funnel hop overwrites/appends XFF, and take the right-most hop (the one
    appended by the trusted proxy) rather than the spoofable left-most value.
    """
    cfg: Config = request.app["cfg"]
    peer = request.remote or "unknown"
    if cfg.trust_proxy:
        xff = request.headers.getall("X-Forwarded-For", [])
        try:
            if len(xff) == 1 and ip_address(peer).is_loopback:
                last = xff[0].rsplit(",", 1)[-1].strip()
                if "%" not in last:
                    return str(ip_address(last))
        except ValueError:
            pass
    return peer


def _host_ok(request: web.Request, cfg: Config) -> bool:
    hosts = request.headers.getall("Host", [])
    if len(hosts) != 1:
        return False
    authority = hosts[0].strip().lower()
    if authority == urlparse(cfg.public_origin).netloc.lower():
        return True
    # Local health checks and self-tests may target the loopback listener.
    local = request.transport.get_extra_info("sockname") if request.transport else None
    host = f"[{cfg.listen_host}]" if ":" in cfg.listen_host else cfg.listen_host
    return bool(local and authority == f"{host}:{local[1]}")


def _origin_ok(request: web.Request, cfg: Config) -> bool:
    origins = request.headers.getall("Origin", [])
    return not origins or origins == [cfg.public_origin]


def _csrf_ok(request: web.Request, cfg: Config) -> bool:
    return _host_ok(request, cfg) and request.headers.getall("Origin", []) == [cfg.public_origin]


async def _json_body(request: web.Request) -> dict:
    try:
        body = await request.json()
    except web.HTTPRequestEntityTooLarge:
        raise
    except Exception:
        return {}
    return body if isinstance(body, dict) else {}


# ---------------------------------------------------------------------------
# Health / fail-closed guard
# ---------------------------------------------------------------------------


async def healthz(request: web.Request) -> web.Response:
    cfg: Config = request.app["cfg"]
    return json_response(
        {"ok": True, "service": "owu-remote-gateway", "configured": cfg.configured}
    )


def _configured_guard(request: web.Request) -> web.Response | None:
    cfg: Config = request.app["cfg"]
    if not cfg.configured:
        return json_response({"detail": "service not configured"}, status=503)
    return None


def _passkey_only(request: web.Request) -> web.Response | None:
    if request.app["cfg"].auth_mode != "passkey":
        return json_response({"detail": "not found"}, status=404)
    return None


# ---------------------------------------------------------------------------
# Login ceremony
# ---------------------------------------------------------------------------


async def login_page(request: web.Request) -> web.Response:
    guard = _configured_guard(request)
    if guard is not None:
        return guard
    cfg: Config = request.app["cfg"]
    next_path = safe_next(request.query.get("next"))
    if not _host_ok(request, cfg) or not _origin_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)
    if _session(request) is not None:
        raise web.HTTPFound(next_path)
    if cfg.auth_mode == "invite":
        module = _device_module("device_page")
        renderer = getattr(module, "device_login_page", None) if module is not None else None
        if not callable(renderer):
            logger.warning("device login page unavailable")
            return json_response({"detail": "service unavailable"}, status=503)
        try:
            body = renderer("/")
        except Exception:
            logger.warning("device login page render failed")
            return json_response({"detail": "service unavailable"}, status=503)
        if not isinstance(body, str):
            return json_response({"detail": "service unavailable"}, status=503)
        return html_response(body)
    return html_response(pages.login_page(next_path))


async def device_login(request: web.Request) -> web.Response:
    cfg: Config = request.app["cfg"]
    if cfg.auth_mode != "invite":
        return json_response({"detail": "not found"}, status=404)
    guard = _configured_guard(request)
    if guard is not None:
        return guard
    if not _csrf_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)
    if not dg.is_json_content_type(request.headers.get("Content-Type")):
        return json_response({"detail": "unsupported media type"}, status=415)
    content_length = request.headers.get("Content-Length")
    if content_length is not None:
        if not content_length.strip().isdigit():
            return json_response({"detail": "invalid request"}, status=400)
        if int(content_length) > dg.MAX_DEVICE_BODY:
            return json_response({"detail": "payload too large"}, status=413)
    try:
        raw = await request.read()
    except web.HTTPRequestEntityTooLarge:
        return json_response({"detail": "payload too large"}, status=413)
    if len(raw) > dg.MAX_DEVICE_BODY:
        return json_response({"detail": "payload too large"}, status=413)
    parsed = dg.parse_device_login_payload(raw)
    if parsed is None:
        return json_response({"detail": "invalid request"}, status=400)
    account, password, code = parsed

    limiter: FailureLimiter = request.app["device_limiter"]
    keys = dg.rate_limit_keys(account)

    def _fail() -> web.Response:
        for key in keys:
            limiter.record(key)
        return json_response({"detail": "authentication failed"}, status=401)

    if any(limiter.is_limited(key) for key in keys):
        return json_response({"detail": "too many attempts"}, status=429)

    store: Store = request.app["store"]
    signin_module = _device_module("device_signin")
    if signin_module is None or not callable(getattr(signin_module, "sign_in", None)):
        logger.warning("device signin unavailable")
        return json_response({"detail": "service unavailable"}, status=503)
    try:
        if "@" in account:
            native_account = account
            mapped = store.get_device_user_by_email(account)
            display_username = mapped["username"] if mapped is not None else None
        else:
            mapped = store.get_device_user(account)
            if mapped is None:
                return _fail()
            native_account, display_username = mapped["native_email"], mapped["username"]
    except Exception:
        logger.warning("device account resolve failed")
        return _fail()
    try:
        native_cookies = await signin_module.sign_in(request, native_account, password)
    except Exception:
        logger.warning("device signin failed")
        return _fail()
    cookies = dg.validate_native_cookies(native_cookies)
    if cookies is None:
        return _fail()

    old_device_token = request.cookies.get(DEVICE_COOKIE)
    device_token = secrets.token_urlsafe(32)
    token = secrets.token_urlsafe(32)

    def _success() -> web.Response:
        resp = json_response({"ok": True})
        for cookie in cookies:
            resp.headers.add("Set-Cookie", _harden_auth_cookie(cookie, cfg))
        _set_session_cookie(
            resp,
            token,
            cfg,
            max_age=cfg.invite_session_ttl,
            secure=cfg.cookie_secure or cfg.is_https,
        )
        _set_device_cookie(resp, device_token, cfg)
        return resp

    try:
        trusted = store.device_trust_valid(native_account, old_device_token)
    except Exception:
        logger.warning("device trust check failed")
        trusted = False

    if trusted:
        # Same browser/device previously verified for this exact account:
        # password alone is enough.  Any supplied code is ignored and not consumed.
        try:
            opened = store.create_device_session(
                native_account,
                token,
                cfg.invite_session_ttl,
                device_token=device_token,
                device_ttl=DEVICE_TRUST_TTL,
            )
        except Exception:
            logger.warning("device trusted session failed")
            opened = False
        if not opened:
            return json_response({"detail": "service unavailable"}, status=503)
        if old_device_token:
            try:
                store.revoke_device_trust(native_account, old_device_token)
            except Exception:
                pass
        return _success()

    if not code:
        # Password was verified, but this browser has no device trust for the
        # account yet.  Do not issue any cookie, do not consume an invite and
        # do not count this as a failed attempt; the UI asks for an invite code.
        return json_response({"detail": "invite_required"}, status=403)

    try:
        consumed = store.consume_device_invite(
            native_account,
            code,
            token,
            cfg.invite_session_ttl,
            display_account=display_username or native_account,
            device_token=device_token,
            device_ttl=DEVICE_TRUST_TTL,
        )
    except Exception:
        logger.warning("device invite consume failed")
        consumed = False
    if not consumed:
        for key in keys:
            limiter.record(key)
        return json_response({"detail": "invite_invalid"}, status=401)
    if old_device_token:
        try:
            store.revoke_device_trust(native_account, old_device_token)
        except Exception:
            pass
    return _success()


async def _provision_native_user(cfg: Config, email: str, username: str, password: str):
    """Ask the root-owned local provisioner to create a native ordinary user."""
    socket_path = getattr(cfg, "provision_socket", "")
    if not socket_path:
        return "unavailable"
    timeout = ClientTimeout(total=15, connect=3, sock_connect=3, sock_read=15)
    try:
        connector = UnixConnector(path=socket_path)
        async with ClientSession(
            connector=connector,
            cookie_jar=DummyCookieJar(),
            trust_env=False,
            timeout=timeout,
        ) as session:
            async with session.post(
                "http://localhost/internal/create-user",
                json={"email": email, "name": username, "password": password},
                allow_redirects=False,
                timeout=timeout,
            ) as resp:
                if resp.status == 200:
                    try:
                        payload = await resp.json(content_type=None)
                    except Exception:
                        return "unavailable"
                    user = payload.get("user") if isinstance(payload, dict) else None
                    if (
                        isinstance(payload, dict)
                        and payload.get("ok") is True
                        and isinstance(user, dict)
                        and str(user.get("email", "")).lower() == email.lower()
                        and user.get("role") == "user"
                    ):
                        return "ok"
                    return "unavailable"
                if resp.status == 409:
                    return "conflict"
                if resp.status == 422:
                    return "invalid"
                return "unavailable"
    except Exception:
        return "unavailable"


async def device_register(request: web.Request) -> web.Response:
    """Register a new ordinary user with username + password + one-time invite.

    Frontend chooses a free-form username; the gateway derives a deterministic
    fake native email, creates the native role=user account via the restricted
    local provisioner, persists username -> fake email, consumes the invite and
    opens both native and gateway sessions atomically.
    """
    cfg: Config = request.app["cfg"]
    if cfg.auth_mode != "invite":
        return json_response({"detail": "not found"}, status=404)
    guard = _configured_guard(request)
    if guard is not None:
        return guard
    if not _csrf_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)
    if not dg.is_json_content_type(request.headers.get("Content-Type")):
        return json_response({"detail": "unsupported media type"}, status=415)
    content_length = request.headers.get("Content-Length")
    if content_length is not None:
        if not content_length.strip().isdigit():
            return json_response({"detail": "invalid request"}, status=400)
        if int(content_length) > dg.MAX_DEVICE_BODY:
            return json_response({"detail": "payload too large"}, status=413)
    try:
        raw = await request.read()
    except web.HTTPRequestEntityTooLarge:
        return json_response({"detail": "payload too large"}, status=413)
    if len(raw) > dg.MAX_DEVICE_BODY:
        return json_response({"detail": "payload too large"}, status=413)
    parsed = dg.parse_device_register_payload(raw)
    if parsed is None:
        return json_response({"detail": "invalid_request"}, status=400)
    username, password, code = parsed

    limiter: FailureLimiter = request.app["device_limiter"]
    keys = dg.rate_limit_keys("register:" + username.casefold())

    def _rate_fail() -> web.Response:
        for key in keys:
            limiter.record(key)

    if any(limiter.is_limited(key) for key in keys):
        return json_response({"detail": "too many attempts"}, status=429)

    store: Store = request.app["store"]
    if store.peek_device_invite(code) is None:
        _rate_fail()
        return json_response({"detail": "invite_invalid"}, status=401)
    if store.device_username_exists(username):
        return json_response({"detail": "username_taken"}, status=409)
    if not getattr(cfg, "provision_socket", ""):
        return json_response({"detail": "registration_unavailable"}, status=503)

    signin_module = _device_module("device_signin")
    if signin_module is None or not callable(getattr(signin_module, "sign_in", None)):
        return json_response({"detail": "service unavailable"}, status=503)

    native_email = dg.native_email_for_username(username)
    device_token = ""
    old_device_token = request.cookies.get(DEVICE_COOKIE)
    lock: asyncio.Lock = request.app["register_lock"]
    async with lock:
        if store.peek_device_invite(code) is None:
            _rate_fail()
            return json_response({"detail": "invite_invalid"}, status=401)
        if store.device_username_exists(username):
            return json_response({"detail": "username_taken"}, status=409)
        provision = await _provision_native_user(cfg, native_email, username, password)
        if provision == "invalid":
            return json_response({"detail": "password_invalid"}, status=422)
        adopted_orphan = False
        if provision == "conflict":
            # The native alias may be an orphan left by an earlier attempt that
            # created the account and then failed before persisting device_users
            # (for example native sign-in failed).  Never overwrite it blindly:
            # allow claiming it only if the caller proves the password through
            # native sign-in below; otherwise report username_taken untouched.
            adopted_orphan = True
        elif provision != "ok":
            return json_response({"detail": "registration_unavailable"}, status=503)
        try:
            native_cookies = await signin_module.sign_in(request, native_email, password)
        except Exception:
            logger.warning("device register signin failed")
            native_cookies = []
        cookies = dg.validate_native_cookies(native_cookies)
        if cookies is None:
            if adopted_orphan:
                return json_response({"detail": "username_taken"}, status=409)
            logger.warning("device register native login failed after provision")
            return json_response({"detail": "registration_unavailable"}, status=503)
        if adopted_orphan:
            logger.info("device register adopted existing orphan native alias")
        token = secrets.token_urlsafe(32)
        device_token = secrets.token_urlsafe(32)
        try:
            completed = store.complete_device_registration(
                username,
                native_email,
                code,
                token,
                cfg.invite_session_ttl,
                device_token=device_token,
                device_ttl=DEVICE_TRUST_TTL,
            )
        except Exception:
            logger.warning("device register completion failed")
            completed = False
        if not completed:
            return json_response({"detail": "invite_invalid"}, status=401)
        if old_device_token:
            try:
                store.revoke_device_trust(native_email, old_device_token)
            except Exception:
                pass

    resp = json_response({"ok": True})
    for cookie in cookies:
        resp.headers.add("Set-Cookie", _harden_auth_cookie(cookie, cfg))
    _set_session_cookie(
        resp,
        token,
        cfg,
        max_age=cfg.invite_session_ttl,
        secure=cfg.cookie_secure or cfg.is_https,
    )
    _set_device_cookie(resp, device_token, cfg)
    return resp


# ---------------------------------------------------------------------------
# Administrator manage page (invite mode only, pinned phone credential)
#
# The pinned credential is verified ONCE per page entry: manage_options +
# manage_verify run a single user-verifying WebAuthn assertion and open a
# short-lived administrator-only session (hashed token in manage_sessions,
# HttpOnly + Secure + SameSite=Strict cookie scoped to /__owu_remote/manage).
# Page data and invite issuance then require that session and never prompt for
# the credential again.  The session is not an ordinary login session (its
# token is only looked up in manage_sessions) and ordinary device sessions are
# rejected on every /manage route.
# ---------------------------------------------------------------------------

MANAGE_INVITE_TTL = 600
MANAGE_MAX_BODY = 8192
MANAGE_SESSION_TTL = 1800  # absolute lifetime of one page-entry verification
MANAGE_COOKIE_PATH = "/__owu_remote/manage"


def _manage_guard(request: web.Request) -> web.Response | None:
    cfg: Config = request.app["cfg"]
    if cfg.auth_mode != "invite":
        return json_response({"detail": "not found"}, status=404)
    guard = _configured_guard(request)
    if guard is not None:
        return guard
    if not getattr(cfg, "manage_credential_id", ""):
        return json_response({"detail": "not found"}, status=404)
    return None


def _manage_pinned_credential(request: web.Request) -> dict | None:
    prefix = getattr(request.app["cfg"], "manage_credential_id", "")
    if not prefix:
        return None
    try:
        cred = request.app["store"].get_credential(prefix)
    except Exception:
        return None
    if not isinstance(cred, dict):
        return None
    cid = cred.get("credential_id")
    if not isinstance(cid, (bytes, bytearray)) or cid.hex()[:16] != prefix:
        return None
    return cred


def _manage_limiter_keys(request: web.Request) -> tuple[str, str]:
    return "manage:global", "manage:ip:" + _client_ip(request)


def _manage_fail(request: web.Request) -> web.Response:
    limiter: FailureLimiter = request.app["manage_limiter"]
    for key in _manage_limiter_keys(request):
        limiter.record(key)
    return json_response({"detail": "authentication failed"}, status=401)


async def _read_manage_json(request: web.Request):
    limiter: FailureLimiter = request.app["manage_limiter"]
    keys = _manage_limiter_keys(request)
    if any(limiter.is_limited(key) for key in keys):
        return None, json_response({"detail": "too many attempts"}, status=429)
    if not dg.is_json_content_type(request.headers.get("Content-Type")):
        return None, json_response({"detail": "unsupported media type"}, status=415)
    content_length = request.headers.get("Content-Length")
    if content_length is not None:
        if not content_length.strip().isdigit():
            return None, json_response({"detail": "invalid request"}, status=400)
        if int(content_length) > MANAGE_MAX_BODY:
            return None, json_response({"detail": "payload too large"}, status=413)
    try:
        raw = await request.read()
    except web.HTTPRequestEntityTooLarge:
        return None, json_response({"detail": "payload too large"}, status=413)
    if len(raw) > MANAGE_MAX_BODY:
        return None, json_response({"detail": "payload too large"}, status=413)
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None, json_response({"detail": "invalid request"}, status=400)
    if not isinstance(body, dict):
        return None, json_response({"detail": "invalid request"}, status=400)
    return body, None


def _set_manage_cookie(resp: web.Response, token: str, cfg: Config) -> None:
    resp.set_cookie(
        MANAGE_COOKIE,
        token,
        max_age=MANAGE_SESSION_TTL,
        httponly=True,
        samesite="Strict",
        path=MANAGE_COOKIE_PATH,
        secure=cfg.cookie_secure or cfg.is_https,
    )


def _clear_manage_cookie(resp: web.Response, cfg: Config) -> None:
    resp.set_cookie(
        MANAGE_COOKIE,
        "",
        max_age=0,
        expires=0,
        httponly=True,
        samesite="Strict",
        path=MANAGE_COOKIE_PATH,
        secure=cfg.cookie_secure or cfg.is_https,
    )


def _manage_session(request: web.Request) -> dict | None:
    """Return the admin-page session bound to the pinned manage credential."""
    token = request.cookies.get(MANAGE_COOKIE)
    if not token:
        return None
    pinned = _manage_pinned_credential(request)
    if pinned is None:
        return None
    try:
        return request.app["store"].get_manage_session(token, pinned["id_prefix"])
    except Exception:
        logger.warning("manage session lookup failed")
        return None


def _manage_unauthorized(request: web.Request) -> web.Response:
    cfg: Config = request.app["cfg"]
    resp = json_response({"detail": "authentication required"}, status=401)
    _clear_manage_cookie(resp, cfg)
    return resp


def _model_catalog(cfg: Config) -> list[dict]:
    return model_permissions.load_model_catalog(
        getattr(cfg, "model_catalog_path", "")
    )


def _manage_data_payload(store: Store, cfg: Config | None = None) -> dict:
    catalog = _model_catalog(cfg) if cfg is not None else model_permissions.default_catalog()
    catalog_ids = model_permissions.catalog_ids(catalog)
    restricted = store.list_user_model_permissions()
    users = store.list_device_users()
    permissions: dict[str, dict] = {}
    for user in users:
        name = user.get("username") or ""
        key = store.device_username_key(name)
        if key is not None and key in restricted:
            permissions[name] = {"mode": "restricted", "models": list(restricted[key])}
        else:
            permissions[name] = {"mode": "all", "models": list(catalog_ids)}
    return {
        "history": store.list_device_invites(),
        "users": users,
        "models": catalog,
        "model_permissions": permissions,
    }


async def manage_page_view(request: web.Request) -> web.Response:
    guard = _manage_guard(request)
    if guard is not None:
        return guard
    cfg: Config = request.app["cfg"]
    if not _host_ok(request, cfg) or not _origin_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)
    if _session(request) is not None:
        # Ordinary device login is active in this browser.  Keep the admin
        # guard closed, but return a clear HTML notice with a logout button
        # (and a hint to use a private window / another browser) instead of
        # an opaque JSON 403.
        return html_response(_session_notice_page(), status=403)
    if _manage_pinned_credential(request) is None:
        return json_response({"detail": "not found"}, status=404)
    module = _device_module("manage_page")
    renderer = getattr(module, "manage_page", None) if module is not None else None
    if not callable(renderer):
        return json_response({"detail": "service unavailable"}, status=503)
    try:
        body = renderer()
    except Exception:
        logger.warning("manage page render failed")
        return json_response({"detail": "service unavailable"}, status=503)
    if not isinstance(body, str):
        return json_response({"detail": "service unavailable"}, status=503)
    return html_response(body)


async def manage_session_status(request: web.Request) -> web.Response:
    """Report whether the browser already holds a valid admin-page session."""
    guard = _manage_guard(request)
    if guard is not None:
        return guard
    cfg: Config = request.app["cfg"]
    if not _host_ok(request, cfg) or not _origin_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)
    if _session(request) is not None:
        return json_response({"detail": "forbidden"}, status=403)
    if _manage_pinned_credential(request) is None:
        return json_response({"detail": "not found"}, status=404)
    session = _manage_session(request)
    if session is None:
        return json_response({"ok": True, "authenticated": False})
    remaining = max(0, int(session["expires_at"]) - int(time.time()))
    return json_response(
        {
            "ok": True,
            "authenticated": True,
            "session_expires_in": remaining,
        }
    )


async def manage_options(request: web.Request) -> web.Response:
    """Start the single page-entry verification (pinned credential only)."""
    guard = _manage_guard(request)
    if guard is not None:
        return guard
    cfg: Config = request.app["cfg"]
    if not _csrf_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)
    _body, err = await _read_manage_json(request)
    if err is not None:
        return err
    if _session(request) is not None:
        return json_response({"detail": "forbidden"}, status=403)
    pinned = _manage_pinned_credential(request)
    if pinned is None:
        return json_response({"detail": "not found"}, status=404)
    challenge = secrets.token_bytes(32)
    flow = request.app["challenges"].create(
        "manage",
        challenge,
        cfg.challenge_ttl,
        data={"credential_prefix": pinned["id_prefix"], "purpose": "session"},
    )
    options = webauthn_flow.build_auth_options(
        cfg, [pinned], challenge, require_uv=True
    )
    resp = json_response({"flow": flow, "options": options})
    _set_flow_cookie(resp, flow, cfg)
    return resp


async def manage_verify(request: web.Request) -> web.Response:
    """Verify the pinned credential once and open the admin-page session."""
    guard = _manage_guard(request)
    if guard is not None:
        return guard
    cfg: Config = request.app["cfg"]
    store: Store = request.app["store"]
    if not _csrf_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)
    body, err = await _read_manage_json(request)
    if err is not None:
        return err
    flow = body.get("flow")
    credential = body.get("credential")
    if (
        not isinstance(flow, str)
        or not flow
        or not isinstance(credential, dict)
    ):
        return json_response({"detail": "invalid request"}, status=400)
    if _session(request) is not None:
        return json_response({"detail": "forbidden"}, status=403)
    if request.cookies.get(FLOW_COOKIE) != flow:
        return _manage_fail(request)
    pinned = _manage_pinned_credential(request)
    if pinned is None:
        return _manage_fail(request)
    record = request.app["challenges"].pop(flow, "manage")
    if record is None or not isinstance(record.data, dict):
        return _manage_fail(request)
    if record.data.get("credential_prefix") != pinned["id_prefix"]:
        return _manage_fail(request)
    if record.data.get("purpose") != "session":
        return _manage_fail(request)
    raw_id = credential.get("rawId") or credential.get("id")
    try:
        cred_id = base64url_to_bytes(raw_id)
    except Exception:
        return _manage_fail(request)
    if cred_id != pinned["credential_id"]:
        return _manage_fail(request)
    try:
        result = webauthn_flow.verify_auth(
            cfg, credential, pinned, record.challenge, require_uv=True
        )
    except Exception:
        return _manage_fail(request)
    new_count = int(result.new_sign_count)
    old_count = int(pinned["sign_count"])
    if old_count != 0 and new_count != 0 and new_count <= old_count:
        return _manage_fail(request)
    token = secrets.token_urlsafe(32)
    try:
        store.update_usage(pinned["credential_id"], new_count)
        store.create_manage_session(token, pinned["id_prefix"], MANAGE_SESSION_TTL)
        payload = _manage_data_payload(store, cfg)
    except Exception:
        logger.warning("manage session creation failed")
        return json_response({"detail": "service unavailable"}, status=503)
    resp = json_response(
        {
            "ok": True,
            "authenticated": True,
            "session_expires_in": MANAGE_SESSION_TTL,
            **payload,
        }
    )
    _set_manage_cookie(resp, token, cfg)
    _clear_cookie(
        resp,
        FLOW_COOKIE,
        SELF_PREFIX,
        secure=cfg.cookie_secure or cfg.is_https,
    )
    return resp


async def manage_data(request: web.Request) -> web.Response:
    """Return invite history and ordinary users for a verified admin session."""
    guard = _manage_guard(request)
    if guard is not None:
        return guard
    cfg: Config = request.app["cfg"]
    store: Store = request.app["store"]
    if not _csrf_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)
    _body, err = await _read_manage_json(request)
    if err is not None:
        return err
    if _session(request) is not None:
        return json_response({"detail": "forbidden"}, status=403)
    session = _manage_session(request)
    if session is None:
        return _manage_unauthorized(request)
    try:
        payload = _manage_data_payload(store, cfg)
    except Exception:
        logger.warning("device invite data failed")
        return json_response({"detail": "service unavailable"}, status=503)
    remaining = max(0, int(session["expires_at"]) - int(time.time()))
    return json_response(
        {"ok": True, "session_expires_in": remaining, **payload}
    )


async def manage_issue(request: web.Request) -> web.Response:
    """Issue a one-time invite using the verified admin session (no re-auth)."""
    guard = _manage_guard(request)
    if guard is not None:
        return guard
    cfg: Config = request.app["cfg"]
    store: Store = request.app["store"]
    if not _csrf_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)
    body, err = await _read_manage_json(request)
    if err is not None:
        return err
    if _session(request) is not None:
        return json_response({"detail": "forbidden"}, status=403)
    session = _manage_session(request)
    if session is None:
        return _manage_unauthorized(request)
    remark_raw = body.get("remark", "")
    if not isinstance(remark_raw, str):
        return json_response({"detail": "invalid request"}, status=400)
    remark = remark_raw.strip()
    if len(remark) > 64 or any(ord(ch) < 32 or ord(ch) == 127 for ch in remark):
        return json_response({"detail": "invalid request"}, status=400)
    try:
        code = store.create_device_invite(remark=remark, ttl=MANAGE_INVITE_TTL)
        if not isinstance(code, str) or not code:
            return json_response({"detail": "service unavailable"}, status=503)
        payload = _manage_data_payload(store, cfg)
    except Exception:
        logger.warning("device invite operation failed")
        return json_response({"detail": "service unavailable"}, status=503)
    remaining = max(0, int(session["expires_at"]) - int(time.time()))
    return json_response(
        {
            "ok": True,
            "code": code,
            "remark": remark,
            "expires_in": MANAGE_INVITE_TTL,
            "session_expires_in": remaining,
            **payload,
        }
    )


async def manage_models(request: web.Request) -> web.Response:
    """Save per-user frontend model visibility (stage 1: frontend filter only).

    Body: {"username": "<ordinary user>", "mode": "all" | "restricted",
           "models": ["<catalog model id>", ...]}
    ``mode=all`` removes any restriction (default open).  ``mode=restricted``
    stores the exact allowed list; an empty list means "no model selectable".
    """
    guard = _manage_guard(request)
    if guard is not None:
        return guard
    cfg: Config = request.app["cfg"]
    store: Store = request.app["store"]
    if not _csrf_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)
    body, err = await _read_manage_json(request)
    if err is not None:
        return err
    if _session(request) is not None:
        return json_response({"detail": "forbidden"}, status=403)
    session = _manage_session(request)
    if session is None:
        return _manage_unauthorized(request)

    username_raw = body.get("username")
    mode = body.get("mode")
    if not isinstance(username_raw, str) or not username_raw.strip():
        return json_response({"detail": "invalid request"}, status=400)
    if mode not in ("all", "restricted"):
        return json_response({"detail": "invalid request"}, status=400)
    user = store.get_device_user(username_raw.strip())
    if user is None:
        return json_response({"detail": "invalid request"}, status=400)
    username = user["username"]

    try:
        if mode == "restricted":
            models_raw = body.get("models")
            if not isinstance(models_raw, list):
                return json_response({"detail": "invalid request"}, status=400)
            catalog = _model_catalog(cfg)
            valid_ids = set(model_permissions.catalog_ids(catalog))
            if len(models_raw) > len(valid_ids):
                return json_response({"detail": "invalid request"}, status=400)
            clean: list[str] = []
            for model_id in models_raw:
                if not isinstance(model_id, str) or model_id not in valid_ids:
                    return json_response({"detail": "invalid request"}, status=400)
                if model_id not in clean:
                    clean.append(model_id)
            if not store.set_user_model_permissions(username, clean):
                return json_response({"detail": "service unavailable"}, status=503)
            saved = {"username": username, "mode": "restricted", "models": clean}
        else:
            store.clear_user_model_permissions(username)
            saved = {"username": username, "mode": "all"}
        payload = _manage_data_payload(store, cfg)
    except Exception:
        logger.warning("user model permission update failed")
        return json_response({"detail": "service unavailable"}, status=503)
    remaining = max(0, int(session["expires_at"]) - int(time.time()))
    return json_response(
        {
            "ok": True,
            "saved": saved,
            "session_expires_in": remaining,
            **payload,
        }
    )


async def manage_logout(request: web.Request) -> web.Response:
    """Revoke the admin-page session and expire its cookie."""
    guard = _manage_guard(request)
    if guard is not None:
        return guard
    cfg: Config = request.app["cfg"]
    if not _csrf_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)
    _body, err = await _read_manage_json(request)
    if err is not None:
        return err
    if _session(request) is not None:
        return json_response({"detail": "forbidden"}, status=403)
    token = request.cookies.get(MANAGE_COOKIE)
    if token:
        try:
            request.app["store"].revoke_manage_session(token)
        except Exception:
            logger.warning("manage session revoke failed")
    resp = json_response({"ok": True})
    _clear_manage_cookie(resp, cfg)
    return resp


async def auth_options(request: web.Request) -> web.Response:
    guard = _configured_guard(request)
    if guard is not None:
        return guard
    deny = _passkey_only(request)
    if deny is not None:
        return deny
    cfg: Config = request.app["cfg"]
    store: Store = request.app["store"]
    if not _csrf_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)
    body = await _json_body(request)
    next_path = safe_next(body.get("next"))
    credentials = store.list_credentials()
    if not credentials:
        return json_response({"detail": "no passkey enrolled"}, status=409)

    challenge = secrets.token_bytes(32)
    flow = request.app["challenges"].create("auth", challenge, cfg.challenge_ttl)
    options = webauthn_flow.build_auth_options(cfg, credentials, challenge)
    resp = json_response({"flow": flow, "options": options, "next": next_path})
    _set_flow_cookie(resp, flow, cfg)
    return resp


async def auth_verify(request: web.Request) -> web.Response:
    guard = _configured_guard(request)
    if guard is not None:
        return guard
    deny = _passkey_only(request)
    if deny is not None:
        return deny
    cfg: Config = request.app["cfg"]
    store: Store = request.app["store"]
    limiter: FailureLimiter = request.app["limiter"]
    ip = _client_ip(request)

    if limiter.is_limited(ip):
        return json_response({"detail": "too many attempts"}, status=429)
    if not _csrf_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)

    body = await _json_body(request)
    flow = body.get("flow")
    credential = body.get("credential")
    next_path = safe_next(body.get("next"))
    flow_cookie = request.cookies.get(FLOW_COOKIE)

    def _fail() -> web.Response:
        limiter.record(ip)
        return json_response({"detail": "authentication failed"}, status=401)

    if not flow or flow_cookie != flow or not isinstance(credential, dict):
        return _fail()

    record = request.app["challenges"].pop(flow, "auth")
    if record is None:
        return _fail()

    raw_id = credential.get("rawId") or credential.get("id")
    try:
        cred_id = base64url_to_bytes(raw_id)
    except Exception:
        return _fail()
    stored = store.get_credential_by_id(cred_id)
    if stored is None:
        return _fail()

    try:
        result = webauthn_flow.verify_auth(cfg, credential, stored, record.challenge)
    except FlowError:
        return _fail()

    new_count = int(result.new_sign_count)
    old_count = int(stored["sign_count"])
    if old_count != 0 and new_count != 0 and new_count <= old_count:
        return _fail()

    store.update_usage(cred_id, new_count)
    token = secrets.token_urlsafe(32)
    store.create_session(token, cfg.session_ttl)

    resp = json_response({"ok": True, "next": next_path})
    _set_session_cookie(resp, token, cfg)
    _clear_cookie(resp, FLOW_COOKIE, SELF_PREFIX)
    return resp


# ---------------------------------------------------------------------------
# Logout
# ---------------------------------------------------------------------------


async def logout(request: web.Request) -> web.Response:
    guard = _configured_guard(request)
    if guard is not None:
        return guard
    cfg: Config = request.app["cfg"]
    if not _csrf_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)
    store: Store = request.app["store"]
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        store.revoke_session(token)
    resp = json_response({"ok": True})
    _clear_cookie(resp, SESSION_COOKIE, "/")
    return resp


async def logout_all(request: web.Request) -> web.Response:
    guard = _configured_guard(request)
    if guard is not None:
        return guard
    deny = _passkey_only(request)
    if deny is not None:
        return deny
    cfg: Config = request.app["cfg"]
    if not _csrf_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)
    if _session(request) is None:
        return json_response({"detail": "authentication required"}, status=401)
    store: Store = request.app["store"]
    store.revoke_all_sessions()
    resp = json_response({"ok": True})
    _clear_cookie(resp, SESSION_COOKIE, "/")
    return resp


# ---------------------------------------------------------------------------
# Enrollment ceremony
# ---------------------------------------------------------------------------


def _sanitize_label(label: object) -> str:
    if not isinstance(label, str):
        return ""
    return label.strip()[:64]


async def enroll_page(request: web.Request) -> web.Response:
    guard = _configured_guard(request)
    if guard is not None:
        return guard
    deny = _passkey_only(request)
    if deny is not None:
        return deny
    cfg: Config = request.app["cfg"]
    if not _host_ok(request, cfg) or not _origin_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)
    return html_response(pages.enroll_page())


async def enroll_options(request: web.Request) -> web.Response:
    guard = _configured_guard(request)
    if guard is not None:
        return guard
    deny = _passkey_only(request)
    if deny is not None:
        return deny
    cfg: Config = request.app["cfg"]
    store: Store = request.app["store"]
    if not _csrf_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)

    body = await _json_body(request)
    token = body.get("token")
    if not isinstance(token, str) or not store.peek_enroll_token(token):
        return json_response({"detail": "invalid enrollment token"}, status=403)
    label = _sanitize_label(body.get("label"))

    challenge = secrets.token_bytes(32)
    flow = request.app["challenges"].create("enroll", challenge, cfg.challenge_ttl)
    credentials = store.list_credentials()
    user_id = secrets.token_bytes(64)
    options = webauthn_flow.build_enroll_options(cfg, credentials, challenge, user_id)
    resp = json_response({"flow": flow, "options": options, "label": label})
    _set_flow_cookie(resp, flow, cfg)
    return resp


async def enroll_verify(request: web.Request) -> web.Response:
    guard = _configured_guard(request)
    if guard is not None:
        return guard
    deny = _passkey_only(request)
    if deny is not None:
        return deny
    cfg: Config = request.app["cfg"]
    store: Store = request.app["store"]
    limiter: FailureLimiter = request.app["limiter"]
    ip = _client_ip(request)

    if limiter.is_limited(ip):
        return json_response({"detail": "too many attempts"}, status=429)
    if not _csrf_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)

    body = await _json_body(request)
    flow = body.get("flow")
    credential = body.get("credential")
    token = body.get("token")
    label = _sanitize_label(body.get("label"))
    flow_cookie = request.cookies.get(FLOW_COOKIE)

    def _fail(status: int = 401) -> web.Response:
        limiter.record(ip)
        return json_response({"detail": "enrollment failed"}, status=status)

    if not flow or flow_cookie != flow or not isinstance(credential, dict):
        return _fail()
    if not isinstance(token, str):
        return _fail(403)

    record = request.app["challenges"].pop(flow, "enroll")
    if record is None:
        return _fail()

    try:
        result = webauthn_flow.verify_enroll(cfg, credential, record.challenge)
    except FlowError:
        return _fail()

    # 同一 credential_id 只允许登记一次；在消费录入令牌前先拦，避免白烧令牌。
    if store.get_credential_by_id(result.credential_id) is not None:
        return json_response({"detail": "credential already exists"}, status=409)

    if not store.consume_enroll_token(token):
        return _fail(403)

    transports = credential.get("response", {}).get("transports") or []
    if not isinstance(transports, list):
        transports = []
    try:
        store.add_credential(
            credential_id=result.credential_id,
            public_key=result.credential_public_key,
            sign_count=result.sign_count,
            label=label or "passkey",
            transports=[str(t) for t in transports],
            device_type=getattr(result.credential_device_type, "value", None),
            backed_up=bool(result.credential_backed_up),
        )
    except CredentialExistsError:
        return json_response({"detail": "credential already exists"}, status=409)

    session_token = secrets.token_urlsafe(32)
    store.create_session(session_token, cfg.session_ttl)
    resp = json_response({"ok": True})
    _set_session_cookie(resp, session_token, cfg)
    _clear_cookie(resp, FLOW_COOKIE, SELF_PREFIX)
    return resp


# ---------------------------------------------------------------------------
# Account: append a second passkey while logged in
# ---------------------------------------------------------------------------


async def account_page(request: web.Request) -> web.Response:
    guard = _configured_guard(request)
    if guard is not None:
        return guard
    deny = _passkey_only(request)
    if deny is not None:
        return deny
    cfg: Config = request.app["cfg"]
    if not _host_ok(request, cfg) or not _origin_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)
    if _session(request) is None:
        raise web.HTTPFound("/__owu_remote/login?next=" + quote("/__owu_remote/account"))
    store: Store = request.app["store"]
    return html_response(pages.account_page(store.list_credentials()))


async def account_passkey_options(request: web.Request) -> web.Response:
    guard = _configured_guard(request)
    if guard is not None:
        return guard
    deny = _passkey_only(request)
    if deny is not None:
        return deny
    cfg: Config = request.app["cfg"]
    if _session(request) is None:
        return json_response({"detail": "authentication required"}, status=401)
    if not _csrf_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)

    await _json_body(request)
    challenge = secrets.token_bytes(32)
    flow = request.app["challenges"].create("enroll", challenge, cfg.challenge_ttl)
    credentials = request.app["store"].list_credentials()
    user_id = secrets.token_bytes(64)
    options = webauthn_flow.build_enroll_options(cfg, credentials, challenge, user_id)
    resp = json_response({"flow": flow, "options": options})
    _set_flow_cookie(resp, flow, cfg)
    return resp


async def account_passkey_verify(request: web.Request) -> web.Response:
    guard = _configured_guard(request)
    if guard is not None:
        return guard
    deny = _passkey_only(request)
    if deny is not None:
        return deny
    cfg: Config = request.app["cfg"]
    store: Store = request.app["store"]
    if _session(request) is None:
        return json_response({"detail": "authentication required"}, status=401)
    if not _csrf_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)

    body = await _json_body(request)
    flow = body.get("flow")
    credential = body.get("credential")
    label = _sanitize_label(body.get("label"))
    flow_cookie = request.cookies.get(FLOW_COOKIE)

    if not flow or flow_cookie != flow or not isinstance(credential, dict):
        return json_response({"detail": "enrollment failed"}, status=401)

    record = request.app["challenges"].pop(flow, "enroll")
    if record is None:
        return json_response({"detail": "enrollment failed"}, status=401)

    try:
        result = webauthn_flow.verify_enroll(cfg, credential, record.challenge)
    except FlowError:
        return json_response({"detail": "enrollment failed"}, status=401)

    transports = credential.get("response", {}).get("transports") or []
    if not isinstance(transports, list):
        transports = []
    try:
        store.add_credential(
            credential_id=result.credential_id,
            public_key=result.credential_public_key,
            sign_count=result.sign_count,
            label=label or "passkey",
            transports=[str(t) for t in transports],
            device_type=getattr(result.credential_device_type, "value", None),
            backed_up=bool(result.credential_backed_up),
        )
    except CredentialExistsError:
        return json_response({"detail": "credential already exists"}, status=409)
    return json_response({"ok": True})


# ---------------------------------------------------------------------------
# Reverse proxy (HTTP + WebSocket)
# ---------------------------------------------------------------------------


def _upstream_base(cfg: Config) -> str:
    return cfg.upstream.rstrip("/")


def _ws_url(cfg: Config, path_qs: str) -> str:
    parsed = urlparse(cfg.upstream)
    scheme = "wss" if parsed.scheme == "https" else "ws"
    return f"{scheme}://{parsed.netloc}{path_qs}"


def _filtered_cookie(request: web.Request) -> str | None:
    raw = request.headers.get("Cookie")
    if not raw:
        return None
    kept = []
    for pair in raw.split(";"):
        name = pair.split("=", 1)[0].strip()
        if name in (SESSION_COOKIE, FLOW_COOKIE, DEVICE_COOKIE, MANAGE_COOKIE):
            continue
        kept.append(pair)
    return ";".join(kept) if kept else None


def _build_upstream_headers(request: web.Request, cfg: Config) -> dict[str, str]:
    headers: dict[str, str] = {}
    excluded = HOP_BY_HOP | {
        "host", "forwarded", "x-real-ip", "cookie", "remote-user", "proxy-connection",
        "x-original-url", "x-rewrite-url", "x-user-email", "x-user-name",
    }
    for value in request.headers.getall("Connection", []):
        excluded.update(part.strip().lower() for part in value.split(","))
    for key, value in request.headers.items():
        kl = key.lower()
        if kl in excluded or kl.startswith(("x-forwarded", "x-auth-", "x-remote-",
                                            "tailscale-", "sec-websocket-")):
            continue
        # WebUI's Engine.IO server accepts its local origin only. This helper
        # is called after verifying both the public Origin and the session.
        if kl == "origin" and request.path in ("/ws/socket.io", "/ws/socket.io/"):
            value = _upstream_base(cfg)
        headers[key] = value
    headers["Host"] = urlparse(cfg.public_origin).netloc
    headers["X-Forwarded-Proto"] = cfg.public_scheme or "http"
    headers["X-Forwarded-Host"] = headers["Host"]
    headers["X-Real-IP"] = headers["X-Forwarded-For"] = _client_ip(request)
    cookie = _filtered_cookie(request)
    if cookie:
        headers["Cookie"] = cookie
    return headers


def _rewrite_location(location: str, cfg: Config) -> str:
    base = _upstream_base(cfg)
    if location == base or location.startswith(base + "/"):
        return cfg.public_origin + location[len(base):]
    return location


def _harden_cookie(cookie: str, cfg: Config) -> str:
    if not (cfg.force_cookie_secure and cfg.is_https):
        return cookie
    flags = [p.strip() for p in cookie.split(";")]
    lowered = [p.lower() for p in flags]
    if "secure" not in lowered:
        cookie = cookie + "; Secure"
    if not any(p.startswith("samesite=") for p in lowered):
        cookie = cookie + "; SameSite=Lax"
    return cookie


def _harden_auth_cookie(cookie: str, cfg: Config) -> str:
    """Harden native signin cookies before returning them to a new device."""
    flags = [p.strip() for p in cookie.split(";")]
    lowered = [p.lower() for p in flags]
    if (cfg.cookie_secure or cfg.is_https) and "secure" not in lowered:
        cookie += "; Secure"
    if not any(p.startswith("samesite=") for p in lowered):
        cookie += "; SameSite=Lax"
    if "httponly" not in lowered:
        cookie += "; HttpOnly"
    return cookie


async def proxy_handler(request: web.Request) -> web.StreamResponse:
    cfg: Config = request.app["cfg"]

    kind, normalized_path = classify_path(request.raw_path)
    if kind == "bad":
        return json_response({"detail": "bad request path"}, status=400)
    if kind == "forbidden":
        return json_response({"detail": "not found"}, status=404)

    if cfg.configured:
        if not _host_ok(request, cfg):
            return json_response({"detail": "forbidden"}, status=403)
        if not _origin_ok(request, cfg):
            return json_response({"detail": "forbidden"}, status=403)

    if not cfg.configured:
        return json_response({"detail": "service not configured"}, status=503)

    if cfg.auth_mode == "invite" and dg.is_reserved_gateway_path(normalized_path):
        return json_response({"detail": "not found"}, status=404)

    session = _session(request)
    if session is None:
        if request.headers.get("Upgrade", "").lower() == "websocket":
            return json_response({"detail": "authentication required"}, status=401)
        accept = request.headers.get("Accept", "")
        if request.method in ("GET", "HEAD") and "text/html" in accept:
            target = "/__owu_remote/login?next=" + quote(request.path_qs)
            raise web.HTTPFound(target)
        return json_response({"detail": "authentication required"}, status=401)

    websocket = request.headers.get("Upgrade", "").lower() == "websocket"
    if (websocket or request.method not in ("GET", "HEAD", "OPTIONS")) and not _csrf_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)
    if cfg.auth_mode == "invite" and dg.is_blocked_native_auth(normalized_path):
        return json_response({"detail": "not found"}, status=404)
    if websocket:
        return await _proxy_ws(request)
    return await _proxy_http(request, session)


# Stage 1 (frontend visibility only): model-list responses of restricted users
# are filtered to their allowed ids.  Direct model calls are intentionally not
# intercepted in this round (server-side enforcement is a follow-up).
MODEL_FILTER_MAX_BYTES = 4 * 1024 * 1024


def _model_visibility_filter(
    request: web.Request, session: dict | None, normalized_path: str
) -> set[str] | None:
    """Return allowed model ids when this GET must be filtered, else None."""
    if request.method != "GET" or normalized_path not in model_permissions.MODEL_LIST_PATHS:
        return None
    if not isinstance(session, dict):
        return None
    account_hash = session.get("device_account_hash")
    if not account_hash:
        return None
    try:
        perm = request.app["store"].get_model_permission_by_account_hash(account_hash)
    except Exception:
        logger.warning("model permission lookup failed")
        return None
    if perm is None:
        return None
    return set(perm["models"])


def _model_list_response(
    request: web.Request,
    cfg: Config,
    upstream,
    raw: bytes,
    allowed: set[str],
    gateway_logout: bool,
) -> web.Response:
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception:
        payload = None
    if isinstance(payload, (dict, list)):
        filtered = model_permissions.filter_models_payload(payload, allowed)
        new_body = json.dumps(filtered, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    else:
        new_body = raw
    resp = web.Response(status=upstream.status, body=new_body)
    for key, value in upstream.headers.items():
        kl = key.lower()
        if kl in HOP_BY_HOP or kl in (
            "set-cookie", "content-length", "content-encoding", "etag", "transfer-encoding",
        ):
            continue
        if kl == "location":
            value = _rewrite_location(value, cfg)
        resp.headers[key] = value
    if "Content-Type" not in resp.headers:
        resp.headers["Content-Type"] = upstream.headers.get("Content-Type") or "application/json"
    for cookie in upstream.headers.getall("Set-Cookie", []):
        if cookie.partition("=")[0].strip() in (SESSION_COOKIE, FLOW_COOKIE, DEVICE_COOKIE, MANAGE_COOKIE):
            continue
        resp.headers.add("Set-Cookie", _harden_cookie(cookie, cfg))
    if cfg.is_https:
        resp.headers["Strict-Transport-Security"] = "max-age=31536000"
    if "X-Content-Type-Options" not in resp.headers:
        resp.headers["X-Content-Type-Options"] = "nosniff"
    if gateway_logout:
        _clear_cookie(resp, SESSION_COOKIE, "/", secure=cfg.cookie_secure or cfg.is_https)
    return resp


async def _proxy_http(request: web.Request, session: dict | None = None) -> web.StreamResponse:
    cfg: Config = request.app["cfg"]
    client_session: ClientSession = request.app["client_session"]

    upstream_url = URL(_upstream_base(cfg) + request.raw_path, encoded=True)
    headers = _build_upstream_headers(request, cfg)
    _kind, normalized_path = classify_path(request.raw_path)
    filtered_models = _model_visibility_filter(request, session, normalized_path)
    if filtered_models is not None:
        # Get an uncompressed JSON body so it can be filtered and re-sent.
        headers = {k: v for k, v in headers.items() if k.lower() != "accept-encoding"}
    native_signout = cfg.auth_mode == "invite" and dg.is_native_signout(
        request.method, classify_path(request.raw_path)[1]
    )

    content_length = request.headers.get("Content-Length")
    if content_length and content_length.isdigit() and int(content_length) > cfg.max_body:
        return json_response({"detail": "payload too large"}, status=413)

    has_body = request.method not in ("GET", "HEAD") and not (
        content_length is not None and int(content_length or 0) == 0
    )

    async def body_iter():
        count = 0
        async for chunk in request.content.iter_chunked(65536):
            count += len(chunk)
            if count > cfg.max_body:
                raise _BodyTooLarge()
            yield chunk

    timeout = ClientTimeout(
        total=None, connect=30, sock_connect=30, sock_read=cfg.upstream_timeout
    )
    try:
        upstream = await client_session.request(
            request.method,
            upstream_url,
            headers=headers,
            data=body_iter() if has_body else None,
            allow_redirects=False,
            timeout=timeout,
            auto_decompress=False,
        )
    except _BodyTooLarge:
        return json_response({"detail": "payload too large"}, status=413)
    except asyncio.TimeoutError:
        return json_response({"detail": "upstream timeout"}, status=504)
    except ClientError as exc:
        if isinstance(exc.__cause__, _BodyTooLarge):
            return json_response({"detail": "payload too large"}, status=413)
        return json_response({"detail": "upstream unavailable"}, status=502)

    gateway_logout = False
    if native_signout:
        token = request.cookies.get(SESSION_COOKIE)
        if token:
            try:
                request.app["store"].revoke_session(token)
            except Exception:
                logger.warning("gateway session revoke failed")
        gateway_logout = True

    if filtered_models is not None and upstream.status == 200:
        clen = upstream.content_length
        if (
            (clen is None or clen <= MODEL_FILTER_MAX_BYTES)
            and not upstream.headers.get("Content-Encoding")
        ):
            raw = b""
            resp = None
            try:
                raw = await upstream.read()
                resp = _model_list_response(
                    request, cfg, upstream, raw, filtered_models, gateway_logout
                )
            except Exception:
                logger.warning("model list filter failed; returning raw body")
            finally:
                upstream.close()
            if resp is None:
                resp = web.Response(status=upstream.status, body=raw)
            try:
                await resp.prepare(request)
                await resp.write_eof()
            except (ClientError, ConnectionError, asyncio.TimeoutError):
                if request.transport:
                    request.transport.abort()
            return resp

    resp = web.StreamResponse(status=upstream.status)
    for key, value in upstream.headers.items():
        kl = key.lower()
        if kl in HOP_BY_HOP or kl == "set-cookie":
            continue
        if kl == "location":
            value = _rewrite_location(value, cfg)
        resp.headers[key] = value
    for cookie in upstream.headers.getall("Set-Cookie", []):
        if cookie.partition("=")[0].strip() in (SESSION_COOKIE, FLOW_COOKIE, DEVICE_COOKIE, MANAGE_COOKIE):
            continue
        resp.headers.add("Set-Cookie", _harden_cookie(cookie, cfg))
    if cfg.is_https:
        resp.headers["Strict-Transport-Security"] = "max-age=31536000"
    if "X-Content-Type-Options" not in resp.headers:
        resp.headers["X-Content-Type-Options"] = "nosniff"
    if gateway_logout:
        _clear_cookie(
            resp,
            SESSION_COOKIE,
            "/",
            secure=cfg.cookie_secure or cfg.is_https,
        )

    try:
        await resp.prepare(request)
        async for chunk in upstream.content.iter_chunked(65536):
            await resp.write(chunk)
        await resp.write_eof()
    except (ClientError, ConnectionError, asyncio.TimeoutError):
        # Never report a truncated stream as a successful end of message.
        if request.transport:
            request.transport.abort()
    finally:
        upstream.close()
    return resp


async def _proxy_ws(request: web.Request) -> web.StreamResponse:
    cfg: Config = request.app["cfg"]
    session: ClientSession = request.app["client_session"]
    try:
        upstream_ws = await asyncio.wait_for(
            session.ws_connect(
                URL(_ws_url(cfg, request.raw_path), encoded=True),
                headers=_build_upstream_headers(request, cfg),
                max_msg_size=cfg.max_body, autoping=True, compress=0,
            ),
            timeout=min(30, cfg.upstream_timeout),
        )
    except asyncio.TimeoutError:
        return json_response({"detail": "upstream timeout"}, status=504)
    except ClientError:
        return json_response({"detail": "upstream unavailable"}, status=502)
    ws = web.WebSocketResponse(max_msg_size=cfg.max_body, autoping=True)
    try:
        await ws.prepare(request)
    except BaseException:
        await upstream_ws.close()
        raise

    async def relay(src: web.WebSocketResponse, dst) -> None:
        async for msg in src:
            if msg.type == WSMsgType.TEXT:
                await dst.send_str(msg.data)
            elif msg.type == WSMsgType.BINARY:
                await dst.send_bytes(msg.data)
            elif msg.type == WSMsgType.PING:
                await dst.pong(msg.data)
            elif msg.type == WSMsgType.CLOSE:
                reason = msg.extra or b""
                try:
                    await dst.close(code=msg.data or 1000, message=reason)
                except Exception:
                    pass
                return

    async def watch_session() -> None:
        store = request.app["store"]
        token = request.cookies.get(SESSION_COOKIE, "")
        while _get_session(store, token, cfg, touch=False) is not None:
            await asyncio.sleep(2)
        await ws.close(code=1008, message=b"session ended")

    tasks = [
        asyncio.create_task(watch_session()),
        asyncio.create_task(relay(ws, upstream_ws)),
        asyncio.create_task(relay(upstream_ws, ws)),
    ]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await upstream_ws.close()
        await ws.close()
    return ws
