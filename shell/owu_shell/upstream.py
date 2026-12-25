"""Minimal Open WebUI API client used by the thin shell.

Only the capabilities needed by the thin-shell read-only path live here:
- admin-side user creation (one Open WebUI user per shell username)
- per-user chat list and chat detail reads

The admin token and per-user tokens stay in memory on the server side and are
never sent to the browser. Chat detail reads always use the current shell
user's mapped Open WebUI token, never the admin token.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
from typing import Any
from urllib.parse import quote

import aiohttp


class UpstreamError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def derive_upstream_email(secret: bytes, username_norm: str) -> str:
    """Deterministic upstream email so a retried registration reuses the same user."""
    digest = hmac.new(
        secret, b"owu-shell-email:" + username_norm.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return f"u-{digest[:16]}@owu.local"


def derive_upstream_password(secret: bytes, email: str) -> str:
    digest = hmac.new(secret, b"owu-shell-user:" + email.encode("utf-8"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _message_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
        return "".join(parts)
    if isinstance(content, dict) and isinstance(content.get("text"), str):
        return content["text"]
    return "" if content is None else str(content)


def _ordered_messages(source: dict) -> list[dict]:
    raw_messages = source.get("messages")
    collection: list[dict] = []
    if isinstance(raw_messages, dict):
        collection = [msg for msg in raw_messages.values() if isinstance(msg, dict)]
    elif isinstance(raw_messages, list):
        collection = [msg for msg in raw_messages if isinstance(msg, dict)]

    history = source.get("history")
    history_messages: dict[str, dict] = {}
    current_id: str | None = None
    if isinstance(history, dict):
        raw_history = history.get("messages")
        if isinstance(raw_history, dict):
            history_messages = {
                str(mid): msg
                for mid, msg in raw_history.items()
                if isinstance(msg, dict)
            }
        current = history.get("currentId") or history.get("current_id")
        if current is not None:
            current_id = str(current)

    by_id: dict[str, dict] = {}
    for msg in collection:
        mid = msg.get("id")
        if mid is not None:
            by_id[str(mid)] = msg
    for mid, msg in history_messages.items():
        if mid in by_id:
            merged = dict(by_id[mid])
            merged.update(msg)
            by_id[mid] = merged
        else:
            by_id[mid] = msg
    if not collection and history_messages:
        collection = list(history_messages.values())

    ordered: list[dict] | None = None
    has_unidentified = any(msg.get("id") is None for msg in collection)
    if current_id and current_id in by_id and not has_unidentified:
        chain: list[dict] = []
        chain_ids: set[str] = set()
        cursor: str | None = current_id
        valid = True
        while cursor is not None:
            if cursor in chain_ids or cursor not in by_id:
                valid = False
                break
            msg = by_id[cursor]
            chain.append(msg)
            chain_ids.add(cursor)
            parent = msg.get("parentId", msg.get("parent_id"))
            cursor = str(parent) if parent is not None else None
        if valid:
            # Every off-chain message must be a real side branch that walks
            # back into the active chain. If parent links are incomplete,
            # fall back to upstream order instead of silently dropping nodes.
            for mid in by_id:
                if mid in chain_ids:
                    continue
                branch_cursor: str | None = mid
                walked: set[str] = set()
                while branch_cursor is not None and branch_cursor not in chain_ids:
                    if branch_cursor in walked or branch_cursor not in by_id:
                        valid = False
                        break
                    walked.add(branch_cursor)
                    parent = by_id[branch_cursor].get("parentId", by_id[branch_cursor].get("parent_id"))
                    branch_cursor = str(parent) if parent is not None else None
                if not valid or branch_cursor is None:
                    valid = False
                    break
        if valid and (len(chain) > 1 or len(by_id) == 1):
            ordered = list(reversed(chain))
    if ordered is None:
        ordered = collection or list(by_id.values())
    return ordered


def _chat_owner(payload: dict) -> str | None:
    owner = payload.get("user_id")
    if owner is None:
        raw_chat = payload.get("chat")
        if isinstance(raw_chat, dict):
            owner = raw_chat.get("user_id")
    return None if owner is None else str(owner)


def _is_email_taken_error(status: int, payload: Any) -> bool:
    if status == 409:
        return True
    if status != 400:
        return False
    detail = payload.get("detail") if isinstance(payload, dict) else payload
    if not isinstance(detail, str):
        return False
    lowered = detail.lower()
    if "email_taken" in lowered or "already exists" in lowered or "already in use" in lowered:
        return True
    return "email" in lowered and ("taken" in lowered or "exist" in lowered or "in use" in lowered or "registered" in lowered)


def normalize_chat(payload: dict) -> dict:
    """Normalize Open WebUI chat detail into ``{id, title, messages}``.

    Supports the current list-shaped ``chat.messages`` response and the older
    history tree (``chat.history.messages`` + ``currentId``). When a complete
    branch is present, messages are restored along the active branch from root
    to leaf; if parent links are incomplete or malformed, keep upstream order
    so no message is silently dropped.
    """
    raw_chat = payload.get("chat")
    if isinstance(raw_chat, str):
        try:
            raw_chat = json.loads(raw_chat)
        except (TypeError, ValueError):
            raw_chat = None
    if not isinstance(raw_chat, dict):
        raw_chat = payload
    source = raw_chat if isinstance(raw_chat, dict) else {}

    title = payload.get("title")
    if title in (None, ""):
        title = source.get("title")
    chat_id = payload.get("id") or source.get("id") or ""

    messages: list[dict] = []
    for index, msg in enumerate(_ordered_messages(source)):
        mid = msg.get("id")
        messages.append(
            {
                "id": str(mid) if mid is not None else f"m{index}",
                "role": str(msg.get("role") or "assistant"),
                "content": _message_text(msg.get("content")),
            }
        )
    return {
        "id": str(chat_id),
        "title": str(title) if title is not None else "",
        "messages": messages,
    }


class UpstreamClient:
    def __init__(self, base_url: str, admin_email: str, admin_password: str, timeout: float = 20.0):
        self.base_url = base_url.rstrip("/")
        self.admin_email = admin_email
        self._admin_password = admin_password
        self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout))
        self._admin_token: str | None = None
        self._user_tokens: dict[str, str] = {}

    async def close(self) -> None:
        await self._session.close()

    async def _json(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        body: Any = None,
    ) -> tuple[int, Any]:
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            async with self._session.request(
                method, self.base_url + path, json=body, headers=headers
            ) as response:
                text = await response.text()
                try:
                    payload = json.loads(text) if text else None
                except json.JSONDecodeError:
                    payload = text
                return response.status, payload
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise UpstreamError("Open WebUI 不可达") from exc

    async def _signin_payload(self, email: str, password: str) -> dict:
        status, payload = await self._json(
            "POST", "/api/v1/auths/signin", body={"email": email, "password": password}
        )
        if status != 200 or not isinstance(payload, dict) or not payload.get("token"):
            raise UpstreamError("Open WebUI 登录失败", status=status)
        return payload

    async def _signin(self, email: str, password: str) -> str:
        payload = await self._signin_payload(email, password)
        return str(payload["token"])

    async def _get_admin_token(self, *, force: bool = False) -> str:
        if force or not self._admin_token:
            self._admin_token = await self._signin(self.admin_email, self._admin_password)
        return self._admin_token

    async def create_user(self, *, name: str, email: str, password: str) -> str:
        for attempt in range(2):
            token = await self._get_admin_token(force=attempt > 0)
            status, payload = await self._json(
                "POST",
                "/api/v1/auths/add",
                token=token,
                body={
                    "name": name,
                    "email": email,
                    "password": password,
                    "role": "user",
                },
            )
            if status == 401 and attempt == 0:
                self._admin_token = None
                continue
            if status == 200 and isinstance(payload, dict) and payload.get("id"):
                return str(payload["id"])
            if _is_email_taken_error(status, payload):
                # A previous attempt may have created the upstream user before
                # local persistence failed. Recover that same ordinary user id
                # only when the derived email/password match and the role is user.
                try:
                    signed = await self._signin_payload(email, password)
                except UpstreamError:
                    raise UpstreamError("Open WebUI 创建用户失败", status=status)
                if signed.get("id") and signed.get("role") == "user":
                    return str(signed["id"])
            raise UpstreamError("Open WebUI 创建用户失败", status=status)
        raise UpstreamError("Open WebUI 创建用户失败", status=401)

    async def _user_token(self, user: dict, secret: bytes) -> str:
        token = self._user_tokens.get(user["id"])
        if token:
            return token
        password = derive_upstream_password(secret, user["upstream_email"])
        token = await self._signin(user["upstream_email"], password)
        self._user_tokens[user["id"]] = token
        return token

    async def list_chats(self, *, user: dict, secret: bytes) -> list[dict]:
        for attempt in range(2):
            token = await self._user_token(user, secret)
            status, payload = await self._json("GET", "/api/v1/chats/list", token=token)
            if status == 401 and attempt == 0:
                self._user_tokens.pop(user["id"], None)
                continue
            if status != 200 or not isinstance(payload, list):
                raise UpstreamError("Open WebUI 会话列表读取失败", status=status)
            return payload
        raise UpstreamError("Open WebUI 会话列表读取失败", status=401)

    async def get_chat(self, *, user: dict, secret: bytes, chat_id: str) -> dict:
        path = "/api/v1/chats/" + quote(chat_id, safe="")
        for attempt in range(2):
            token = await self._user_token(user, secret)
            status, payload = await self._json("GET", path, token=token)
            if status == 401 and attempt == 0:
                self._user_tokens.pop(user["id"], None)
                continue
            if status in (403, 404):
                raise UpstreamError("会话不存在或无权访问", status=404)
            if status != 200 or not isinstance(payload, dict):
                raise UpstreamError("Open WebUI 会话读取失败", status=status)
            owner = _chat_owner(payload)
            # Fail closed: detail reads must prove ownership in the payload as
            # well as through the per-user upstream token.
            if owner is None or owner != str(user["upstream_user_id"]):
                raise UpstreamError("会话不存在或无权访问", status=404)
            return payload
        raise UpstreamError("Open WebUI 会话读取失败", status=401)