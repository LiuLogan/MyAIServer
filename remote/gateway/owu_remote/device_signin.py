"""Server-side browser sign-in helper for the device-invite flow.

``sign_in`` authenticates an existing Open WebUI account against the local
upstream and returns only validated native browser ``Set-Cookie`` strings.
It never returns a response body, bearer token, or any credential.  Any
failure -- including MFA challenges, non-200 statuses, redirects, malformed
responses, cross-domain or attribute-deficient cookies, and transport errors
-- yields an empty list.
"""

from __future__ import annotations

from email.utils import parsedate_to_datetime
import time
from urllib.parse import urlsplit

from aiohttp import ClientSession, ClientTimeout, DummyCookieJar, web

SIGNIN_PATH = "/api/v1/auths/signin"
ACTIVE_ROLES = frozenset({"user"})
NATIVE_LOGIN_COOKIES = frozenset({"token", "refresh_token", "device_cookie"})
NATIVE_COOKIE_PATHS = {
    "token": "/",
    "refresh_token": "/api/v1/auths",
    "device_cookie": "/api/v1/auths/signin",
}
MIN_TIMEOUT_SECONDS = 0.1
MAX_TIMEOUT_SECONDS = 10.0
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


def _parse_set_cookie(raw: object) -> dict | None:
    """Parse one Set-Cookie header without rewriting it."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    if "\r" in raw or "\n" in raw:
        return None

    parts = [part.strip() for part in raw.split(";")]
    if not parts or "=" not in parts[0]:
        return None
    name, value = parts[0].split("=", 1)
    name = name.strip()
    if not name or any(ch.isspace() for ch in name):
        return None

    attrs: dict[str, str | None] = {}
    for part in parts[1:]:
        if not part:
            continue
        if "=" in part:
            key, attr_value = part.split("=", 1)
            key = key.strip().lower()
            attr_value = attr_value.strip()
            if not key or key in attrs:
                return None
            attrs[key] = attr_value
        else:
            key = part.strip().lower()
            if not key or key in attrs:
                return None
            attrs[key] = None

    return {"name": name, "value": value.strip(), "attrs": attrs}


def _is_deleted_cookie(value: str, attrs: dict[str, str | None]) -> bool | None:
    """Return True for an expired/clearing cookie, False for a live one."""
    if value in ("", '""', "''"):
        return True

    if "max-age" in attrs:
        raw_max_age = attrs["max-age"]
        if raw_max_age is None:
            return None
        try:
            if int(raw_max_age.strip()) <= 0:
                return True
        except (TypeError, ValueError):
            return None

    if "expires" in attrs:
        raw_expires = attrs["expires"]
        if not raw_expires:
            return None
        try:
            expires_at = parsedate_to_datetime(raw_expires)
            if expires_at.tzinfo is None:
                return None
            if expires_at.timestamp() <= time.time():
                return True
        except (TypeError, ValueError, OverflowError):
            return None

    return False


def _validate_native_cookie(parsed: dict, *, require_secure: bool = True) -> bool | None:
    """Validate native login cookie flags/path; return deleted state or None."""
    name = parsed["name"]
    attrs = parsed["attrs"]

    if require_secure and "secure" not in attrs:
        return None
    if "httponly" not in attrs:
        return None

    samesite = attrs.get("samesite")
    if not isinstance(samesite, str) or samesite.strip().lower() not in (
        "lax",
        "strict",
        "none",
    ):
        return None

    path = attrs.get("path")
    if not isinstance(path, str) or path != NATIVE_COOKIE_PATHS[name]:
        return None

    return _is_deleted_cookie(parsed["value"], attrs)


def _is_trusted_loopback_upstream(upstream: object) -> bool:
    """True only for a plain-HTTP loopback upstream without userinfo/path.

    The gateway config already requires its upstream to be loopback.  On that
    local-only hop the native app may legitimately omit Secure (for example
    ``WEBUI_AUTH_COOKIE_SECURE=false`` / ``WEBUI_SESSION_COOKIE_SECURE=false``).
    """
    if not isinstance(upstream, str) or not upstream.strip():
        return False
    try:
        parsed = urlsplit(upstream.strip())
        hostname = parsed.hostname
        port = parsed.port  # also validates the port if present
    except ValueError:
        return False
    if parsed.scheme != "http" or not hostname:
        return False
    if hostname.lower() not in LOOPBACK_HOSTS:
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        return False
    return port is None or 1 <= port <= 65535


def requires_secure_native_cookies(
    *, upstream: object, public_scheme: str, public_hostname: str | None
) -> bool:
    """Whether upstream native login cookies must carry Secure themselves.

    Secure is required unless either (a) the gateway talks to a trusted
    loopback HTTP upstream -- those cookies never leave the host and the
    gateway adds Secure in ``_harden_auth_cookie`` before returning them to an
    HTTPS browser -- or (b) the isolated public origin itself is loopback HTTP.
    Non-loopback or non-HTTP upstreams always require Secure.
    """
    if _is_trusted_loopback_upstream(upstream):
        return False
    if public_scheme == "http" and public_hostname in LOOPBACK_HOSTS:
        return False
    return True


async def sign_in(request: web.Request, account: str, password: str) -> list[str]:
    """Sign in an existing Open WebUI account via the local upstream.

    Returns validated native login Set-Cookie strings, or ``[]`` on any
    failure.  Never logs or returns credentials, response bodies, or bearer
    tokens.
    """
    try:
        if not isinstance(account, str) or not isinstance(password, str):
            return []
        email = account.strip()
        if not email or not password:
            return []

        cfg = request.app["cfg"]
        upstream = getattr(cfg, "upstream", None)
        public_origin = getattr(cfg, "public_origin", None)
        if not isinstance(upstream, str) or not upstream.strip():
            return []
        if not isinstance(public_origin, str) or not public_origin.strip():
            return []

        origin = public_origin.strip().rstrip("/")
        parsed_origin = urlsplit(origin)
        if (
            parsed_origin.scheme not in ("http", "https")
            or not parsed_origin.netloc
            or parsed_origin.username is not None
            or parsed_origin.password is not None
            or parsed_origin.path
            or parsed_origin.query
            or parsed_origin.fragment
        ):
            return []
        scheme = getattr(cfg, "public_scheme", "") or parsed_origin.scheme
        if scheme not in ("http", "https"):
            return []
        public_host = parsed_origin.netloc
        # Native cookies must be Secure on HTTPS/production and non-loopback
        # upstreams.  A trusted loopback HTTP upstream may omit Secure; the
        # gateway adds it back before the browser response.
        require_secure = requires_secure_native_cookies(
            upstream=upstream,
            public_scheme=scheme,
            public_hostname=parsed_origin.hostname,
        )

        try:
            timeout_seconds = float(getattr(cfg, "upstream_timeout", MAX_TIMEOUT_SECONDS))
        except (TypeError, ValueError):
            timeout_seconds = MAX_TIMEOUT_SECONDS
        if not timeout_seconds > 0:
            timeout_seconds = MAX_TIMEOUT_SECONDS
        timeout_seconds = max(
            MIN_TIMEOUT_SECONDS, min(timeout_seconds, MAX_TIMEOUT_SECONDS)
        )
        timeout = ClientTimeout(
            total=timeout_seconds,
            connect=min(timeout_seconds, 5.0),
            sock_connect=min(timeout_seconds, 5.0),
            sock_read=timeout_seconds,
        )

        peer = getattr(request, "remote", None) or "127.0.0.1"
        # Fresh, fixed proxy-style headers only: never forward caller cookies/headers.
        headers = {
            "Host": public_host,
            "Origin": origin,
            "Referer": f"{origin}/",
            "X-Forwarded-Proto": scheme,
            "X-Forwarded-Host": public_host,
            "X-Real-IP": peer,
            "X-Forwarded-For": peer,
            "X-WebUI-Client": "browser",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

        url = upstream.strip().rstrip("/") + SIGNIN_PATH
        async with ClientSession(
            cookie_jar=DummyCookieJar(), trust_env=False, timeout=timeout
        ) as session:
            async with session.post(
                url,
                json={"email": email, "password": password},
                headers=headers,
                allow_redirects=False,
                timeout=timeout,
            ) as resp:
                if resp.status != 200:
                    return []

                binding_required = (
                    (resp.headers.get("X-WebUI-Session-Binding") or "")
                    .strip()
                    .lower()
                    == "required"
                )
                raw_cookies = list(resp.headers.getall("Set-Cookie", []))
                try:
                    payload = await resp.json(content_type=None)
                except Exception:
                    return []

        if not isinstance(payload, dict):
            return []

        # Reject unfinished MFA/pending challenges; browser sign-in must complete here.
        if "next_step" in payload or "challenge_token" in payload:
            return []
        # Defense in depth for inactive/archived account markers.
        if (
            payload.get("archived_at")
            or payload.get("disabled")
            or payload.get("deleted_at")
        ):
            return []
        if "is_active" in payload and payload.get("is_active") is not True:
            return []

        email_value = payload.get("email")
        role = payload.get("role")
        if not isinstance(email_value, str) or email_value.strip().lower() != email.lower():
            return []
        if not isinstance(role, str) or role not in ACTIVE_ROLES:
            return []

        seen: dict[str, tuple[bool, str]] = {}
        for raw in raw_cookies:
            parsed_cookie = _parse_set_cookie(raw)
            if parsed_cookie is None:
                return []
            # Native login cookies are host-only; reject any Domain attribute.
            if "domain" in parsed_cookie["attrs"]:
                return []
            name = parsed_cookie["name"]
            if name not in NATIVE_LOGIN_COOKIES:
                continue

            deleted = _validate_native_cookie(parsed_cookie, require_secure=require_secure)
            if deleted is None or name in seen:
                return []
            seen[name] = (deleted, raw)

        refresh = seen.get("refresh_token")
        if refresh is None or refresh[0]:
            return []

        token = seen.get("token")
        if token is None:
            # 0.14.3 Browser Session Binding enrollment: refresh_token is issued now and
            # the browser completes binding via /api/v1/auths/sessions/refresh/browser.
            if not binding_required:
                return []
        elif token[0] and not binding_required:
            return []

        device = seen.get("device_cookie")
        if device is not None and device[0]:
            return []

        # Preserve upstream order and original Set-Cookie text (paths/flags intact).
        return [
            raw
            for name, (deleted, raw) in seen.items()
            if not deleted and name in NATIVE_LOGIN_COOKIES
        ]
    except Exception:
        # Fail closed without logging credentials, bodies, tokens, or cookie values.
        return []