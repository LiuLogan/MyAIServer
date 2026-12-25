"""Path normalization, bypass protection and route policy.

The rules are matched case-insensitively against Open WebUI 0.14.3 routes.
Only the path participates in policy, never the query string.
"""

from __future__ import annotations

import re
from urllib.parse import unquote

FORBIDDEN_PATTERNS = [
    re.compile(
        r"^/(?:siwc|api/(?:v1/)?siwc|auth/callback|admin|api/v1/functions|s|"
        r"api/v1/shares|terminals?|ws/terminals?|openai/(?:config|verify)|ollama|"
        r"api/v1/auths/admin|api/v1/terminals/config)(?:/|$)",
        re.IGNORECASE,
    ),
    re.compile(r"^/api/v1/(?:configs|pipelines|runtimes|tether|scim|analytics|"
               r"auths/(?:signup|add|api_key|update/password|mfa/(?:enroll|replace|recovery))|"
               r"users/[^/]+/(?:update|api_key|sessions|archive|restore)|"
               r"tools/(?:create|load|export|id/[^/]+/(?:update|delete|valves|toggle))|"
               r"models/(?:create|import|export|sync|delete|model/(?:update|toggle|delete))"
               r")(?:/|$)", re.IGNORECASE),
    re.compile(r"^/api/v1/machines/(?:ssh|local|managed|"
               r"[^/]+/(?:chats/[^/]+/)?(?:api/)?(?:terminals?|execute|browser|desktop))"
               r"(?:/|$)", re.IGNORECASE),
    re.compile(r"^/api/events/webhooks(?:/|$)", re.IGNORECASE),
    re.compile(r"^/api/v1/chats/(?:shared?|[^/]+/share|[^/]+/clone/shared)(?:/|$)", re.IGNORECASE),
]

# Raw (still percent-encoded) sequences that must never reach the upstream.
_ENCODED_SLASH = re.compile(r"%2[fF]")
_ENCODED_BACKSLASH = re.compile(r"%5[cC]")

_MALICIOUS_RAW_MARKERS = ("\\",)


def _has_control_char(text: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)


def classify_path(raw_path: str) -> tuple[str, str]:
    """Return ``("ok", normalized_path)``, ``("bad", "")`` or ``("forbidden", "")``.

    ``raw_path`` should be the request's ``raw_path`` (still percent encoded).
    """
    if not raw_path or not raw_path.startswith("/"):
        return "bad", ""
    raw_path = raw_path.partition("?")[0]

    # 1. Reject obvious bypass markers on the raw path.
    for marker in _MALICIOUS_RAW_MARKERS:
        if marker in raw_path:
            return "bad", ""
    if _ENCODED_SLASH.search(raw_path) or _ENCODED_BACKSLASH.search(raw_path):
        return "bad", ""
    if _has_control_char(raw_path):
        return "bad", ""

    # 2. Decode iteratively (defence in depth against double/triple encoding such
    # as %252e%252e or %252f): every decoded layer must be free of bypass
    # markers, and forbidden-route matching runs on every layer.  The raw path
    # is forwarded to the upstream unchanged, so a layer that only appears
    # after one or two more decodes is exactly where an upstream router could
    # see a banned path.
    variants: list[str] = [raw_path]
    current = raw_path
    while True:
        nxt = unquote(current)
        if (
            "\\" in nxt
            or _has_control_char(nxt)
            or _ENCODED_SLASH.search(nxt)
            or _ENCODED_BACKSLASH.search(nxt)
        ):
            return "bad", ""
        for seg in nxt.split("/"):
            if seg in (".", ".."):
                return "bad", ""
        if nxt == current:
            break
        if len(variants) >= 4:
            return "bad", ""
        current = nxt
        variants.append(current)

    decoded = current

    # 3. Fold repeated slashes; match policy against every decoded variant.
    folded_variants = [re.sub(r"/+", "/", v).lower() for v in variants]

    for pattern in FORBIDDEN_PATTERNS:
        for folded in folded_variants:
            if pattern.match(folded):
                return "forbidden", re.sub(r"/+", "/", decoded).lower()

    return "ok", re.sub(r"/+", "/", decoded).lower()


def safe_next(value: str | None) -> str:
    """Validate a ``next`` redirect target: same-site relative path only."""
    if not isinstance(value, str) or not value:
        return "/"
    if len(value) > 2048:
        return "/"
    if not value.startswith("/"):
        return "/"
    if value.startswith("//"):
        return "/"
    if "\\" in value or _has_control_char(value):
        return "/"
    if value.startswith("/__owu_remote"):
        return "/"
    return value
