"""Invite-mode request validation and path/session gates for the gateway.

This module is intentionally dependency-free and only contains pure helpers
used by ``app.py``.  Passkey mode does not call any of these helpers.
"""

from __future__ import annotations

import hashlib
import json
import re

MAX_DEVICE_BODY = 8192
MAX_ACCOUNT_LEN = 254
MAX_PASSWORD_LEN = 1024
MAX_CODE_LEN = 256
MAX_USERNAME_LEN = 32
MIN_USERNAME_LEN = 2

# Native Open WebUI email shape (kept for direct/legacy native-account login).
_ACCOUNT_RE = re.compile(
    r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+"
)
# Frontend usernames are free-form but URL/HTML-safe: 2-32 chars, no '@',
# whitespace or control characters. CJK / letters / digits / _ . - allowed.
_USERNAME_RE = re.compile(r"[^\W@][\w.\-]{0,30}[^\W@]|[^\W@]{2}")
_COOKIE_NAME_RE = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
_RESERVED_COOKIE_NAMES = frozenset(
    ("owu_remote_session", "owu_remote_flow", "owu_device", "owu_remote_manage")
)

# Native authentication entry points disabled while invite mode is active.
# Refresh/session-read routes (e.g. /api/v1/sessions/refresh*) and socket.io
# are intentionally not in this list.
_BLOCKED_NATIVE_PREFIXES = (
    "/api/v1/auths/signin",
    "/api/v1/auths/signup",
    "/api/v1/auths/ldap",
    "/api/v1/auths/reauth",
    "/api/v1/auths/add",
    "/api/v1/auths/oauth",
    "/api/v1/auths/mfa",
    "/oauth",
)


def is_json_content_type(value: str | None) -> bool:
    if not isinstance(value, str):
        return False
    return value.split(";", 1)[0].strip().lower() == "application/json"


def valid_account(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) <= MAX_ACCOUNT_LEN
        and bool(_ACCOUNT_RE.fullmatch(value))
    )


def normalize_username(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    name = value.strip()
    if not (MIN_USERNAME_LEN <= len(name) <= MAX_USERNAME_LEN):
        return None
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in name):
        return None
    if "@" in name or "/" in name or "\\" in name:
        return None
    if not _USERNAME_RE.fullmatch(name):
        return None
    return name


_ASCII_USERNAME_RE = re.compile(r"[a-z0-9._-]{2,32}")


def native_email_for_username(username: str) -> str:
    """Derive the deterministic fake native email stored in the username map.

    Native Open WebUI only accepts ASCII email-shaped logins.  Pure ASCII
    usernames get a readable ``owu-<name>@owu.local`` alias; CJK/other
    usernames get a stable hash alias.  The alias never needs a real mailbox.
    """
    name = username.strip().lower()
    if _ASCII_USERNAME_RE.fullmatch(name):
        return f"owu-{name}@owu.local"
    digest = hashlib.sha256(name.casefold().encode("utf-8")).hexdigest()[:16]
    return f"owu-u-{digest}@owu.local"


def parse_device_register_payload(raw: bytes) -> tuple[str, str, str] | None:
    """Strictly parse {username, password, code}; return fields or None."""
    if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_DEVICE_BODY:
        return None
    try:
        body = json.loads(bytes(raw).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None
    if not isinstance(body, dict) or set(body.keys()) != {"username", "password", "code"}:
        return None
    username_raw = body.get("username")
    password = body.get("password")
    code_raw = body.get("code")
    if not all(isinstance(v, str) for v in (username_raw, password, code_raw)):
        return None
    username = normalize_username(username_raw)
    if username is None:
        return None
    code = code_raw.strip()
    if not 1 <= len(code) <= MAX_CODE_LEN:
        return None
    if any(not (33 <= ord(ch) <= 126) for ch in code):
        return None
    if not 1 <= len(password) <= MAX_PASSWORD_LEN:
        return None
    return username, password, code


def parse_device_login_payload(raw: bytes) -> tuple[str, str, str] | None:
    """Parse {account, password} or {account, password, code}.

    ``code`` is optional and normalizes to ``""`` when absent/empty: a trusted
    browser logs in with password only, while a new/untrusted browser receives
    ``invite_required`` and resubmits with a code.  Malformed codes are
    rejected as invalid requests.
    """
    if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_DEVICE_BODY:
        return None
    try:
        body = json.loads(bytes(raw).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None
    if not isinstance(body, dict):
        return None
    keys = set(body.keys())
    if not {"account", "password"} <= keys or not keys <= {"account", "password", "code"}:
        return None
    account_raw = body.get("account")
    password = body.get("password")
    code_raw = body.get("code", "")
    if not all(isinstance(v, str) for v in (account_raw, password, code_raw)):
        return None

    raw_account = account_raw.strip()
    if "@" in raw_account:
        account = raw_account.lower()
        if not valid_account(account):
            return None
    else:
        account = normalize_username(raw_account)
        if account is None:
            return None

    code = code_raw.strip()
    if code:
        if not 1 <= len(code) <= MAX_CODE_LEN:
            return None
        if any(not (33 <= ord(ch) <= 126) for ch in code):
            return None

    if not 1 <= len(password) <= MAX_PASSWORD_LEN:
        return None
    return account, password, code


def rate_limit_keys(account: str) -> tuple[str, str]:
    """Global and account-scoped buckets; header/IP values are never used."""
    digest = hashlib.sha256(account.encode("utf-8")).hexdigest()
    return "device:global", "device:account:" + digest


def validate_native_cookies(cookies: object) -> list[str] | None:
    """Defensive validation of Set-Cookie headers returned by device_signin."""
    if not isinstance(cookies, list) or not cookies:
        return None
    out: list[str] = []
    for raw in cookies:
        if not isinstance(raw, str) or not raw:
            return None
        if any(ch in raw for ch in ("\r", "\n", "\x00")):
            return None
        first = raw.split(";", 1)[0]
        if "=" not in first:
            return None
        name = first.split("=", 1)[0].strip()
        if not name or not _COOKIE_NAME_RE.fullmatch(name):
            return None
        if name.lower() in _RESERVED_COOKIE_NAMES:
            return None
        out.append(raw)
    return out


def session_matches_mode(session: object, auth_mode: str) -> bool:
    """Device sessions only in invite mode; legacy passkey sessions only in passkey."""
    if not isinstance(session, dict):
        return False
    device_bound = bool(session.get("device_account_hash"))
    if auth_mode == "invite":
        return device_bound
    return not device_bound


def is_reserved_gateway_path(normalized_path: str) -> bool:
    path = (normalized_path or "").lower()
    return path == "/__owu_remote" or path.startswith("/__owu_remote/")


def is_blocked_native_auth(normalized_path: str) -> bool:
    path = (normalized_path or "").lower()
    for prefix in _BLOCKED_NATIVE_PREFIXES:
        if path == prefix or path.startswith(prefix + "/"):
            return True
    return False


def is_native_signout(method: str, normalized_path: str) -> bool:
    path = (normalized_path or "").lower().rstrip("/")
    return method.upper() == "POST" and path == "/api/v1/auths/signout"