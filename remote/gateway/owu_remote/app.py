"""HTTP/WS application: gateway endpoints, session checks and reverse proxy."""

from __future__ import annotations

import asyncio
import logging
import secrets
from ipaddress import ip_address
from urllib.parse import quote, urlparse

from aiohttp import (
    ClientError,
    ClientSession,
    ClientTimeout,
    DummyCookieJar,
    web,
    WSMsgType,
)
from webauthn.helpers import base64url_to_bytes
from yarl import URL

from . import pages, webauthn_flow
from .challenges import ChallengeStore
from .config import Config
from .policy import classify_path, safe_next
from .ratelimit import FailureLimiter
from .store import CredentialExistsError, Store
from .webauthn_flow import FlowError

SESSION_COOKIE = "owu_remote_session"
FLOW_COOKIE = "owu_remote_flow"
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


def _set_session_cookie(resp: web.Response, token: str, cfg: Config) -> None:
    resp.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=cfg.session_ttl,
        httponly=True,
        samesite="Lax",
        path="/",
        secure=cfg.cookie_secure,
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


def _clear_cookie(resp: web.Response, name: str, path: str) -> None:
    resp.set_cookie(name, "", max_age=0, expires=0, httponly=True, samesite="Lax", path=path)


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


def _session(request: web.Request) -> dict | None:
    cfg: Config = request.app["cfg"]
    store: Store = request.app["store"]
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    return store.get_session(token, cfg.session_idle)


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
    return html_response(pages.login_page(next_path))


async def auth_options(request: web.Request) -> web.Response:
    guard = _configured_guard(request)
    if guard is not None:
        return guard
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
    cfg: Config = request.app["cfg"]
    if not _host_ok(request, cfg) or not _origin_ok(request, cfg):
        return json_response({"detail": "forbidden"}, status=403)
    return html_response(pages.enroll_page())


async def enroll_options(request: web.Request) -> web.Response:
    guard = _configured_guard(request)
    if guard is not None:
        return guard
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
        if name in (SESSION_COOKIE, FLOW_COOKIE):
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


async def proxy_handler(request: web.Request) -> web.StreamResponse:
    cfg: Config = request.app["cfg"]

    kind, _ = classify_path(request.raw_path)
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

    if _session(request) is None:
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
    if websocket:
        return await _proxy_ws(request)
    return await _proxy_http(request)


async def _proxy_http(request: web.Request) -> web.StreamResponse:
    cfg: Config = request.app["cfg"]
    session: ClientSession = request.app["client_session"]

    upstream_url = URL(_upstream_base(cfg) + request.raw_path, encoded=True)
    headers = _build_upstream_headers(request, cfg)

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
        upstream = await session.request(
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

    resp = web.StreamResponse(status=upstream.status)
    for key, value in upstream.headers.items():
        kl = key.lower()
        if kl in HOP_BY_HOP or kl == "set-cookie":
            continue
        if kl == "location":
            value = _rewrite_location(value, cfg)
        resp.headers[key] = value
    for cookie in upstream.headers.getall("Set-Cookie", []):
        if cookie.partition("=")[0].strip() in (SESSION_COOKIE, FLOW_COOKIE):
            continue
        resp.headers.add("Set-Cookie", _harden_cookie(cookie, cfg))
    if cfg.is_https:
        resp.headers["Strict-Transport-Security"] = "max-age=31536000"
    if "X-Content-Type-Options" not in resp.headers:
        resp.headers["X-Content-Type-Options"] = "nosniff"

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
        token = request.cookies[SESSION_COOKIE]
        while store.get_session(token, cfg.session_idle, touch=False) is not None:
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
