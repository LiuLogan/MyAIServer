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
import time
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


def _file_card(file: Any, source: str) -> dict | None:
    if not isinstance(file, dict):
        return None
    fid = file.get("id")
    name = file.get("name") or file.get("filename") or ""
    if not fid and not name:
        return None
    return {
        "id": str(fid) if fid is not None else "",
        "name": str(name),
        "size": file.get("size") if isinstance(file.get("size"), int) else None,
        "mime": file.get("meta", {}).get("content_type")
        if isinstance(file.get("meta"), dict)
        else file.get("content_type"),
        "download_url": f"/api/files/{fid}" if fid is not None else None,
        "source": source,
    }


def _message_files(msg: dict) -> tuple[list[dict], list[dict]]:
    files: list[dict] = []
    attachments: list[dict] = []
    raw_files = msg.get("files")
    if isinstance(raw_files, dict):
        raw_files = list(raw_files.values())
    if isinstance(raw_files, list):
        for entry in raw_files:
            card = _file_card(entry, "generated" if msg.get("role") == "assistant" else "upload")
            if card:
                (files if msg.get("role") == "assistant" else attachments).append(card)
    return files, attachments


def _message_reasoning(msg: dict) -> dict | None:
    reasoning = msg.get("reasoning")
    summary = None
    if isinstance(reasoning, dict):
        summary = reasoning.get("summary") or reasoning.get("text")
    elif isinstance(reasoning, str):
        summary = reasoning
    meta = msg.get("meta") if isinstance(msg.get("meta"), dict) else {}
    started = meta.get("response_started_at")
    ended = meta.get("response_ended_at")
    duration_ms: int | None = None
    if isinstance(started, (int, float)) and isinstance(ended, (int, float)) and ended >= started:
        duration_ms = int((ended - started) * 1000)
    if summary is None and duration_ms is None:
        return None
    return {"summary": summary, "duration_ms": duration_ms}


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
        if not isinstance(msg, dict):
            continue
        mid = msg.get("id")
        files, attachments = _message_files(msg)
        entry = {
            "id": str(mid) if mid is not None else f"m{index}",
            "role": str(msg.get("role") or "assistant"),
            "content": _message_text(msg.get("content")),
            "reasoning": _message_reasoning(msg),
            "files": files,
            "attachments": attachments,
            "created_at": msg.get("timestamp") if msg.get("timestamp") is not None else None,
        }
        tools = msg.get("tools")
        if isinstance(tools, list) and tools:
            entry["tools"] = tools
        messages.append(entry)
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
        self._efforts_cache: tuple[float, dict[str, list[str]]] | None = None
        self._efforts_ttl = 300.0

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
        # ``_user_token`` signs in the mapped upstream user; a signin failure
        # raises UpstreamError(status=401) and stays a 502 upstream fault. A
        # 401/403/404 from the detail endpoint itself means "no such chat or no
        # access": normalize to 404 and do not retry (the non-owner case keeps
        # returning 401 after a token refresh), never falling back to admin.
        token = await self._user_token(user, secret)
        status, payload = await self._json("GET", path, token=token)
        if status in (401, 403, 404):
            raise UpstreamError("会话不存在或无权访问", status=404)
        if status != 200 or not isinstance(payload, dict):
            raise UpstreamError("Open WebUI 会话读取失败", status=status)
        owner = _chat_owner(payload)
        # Fail closed: detail reads must prove ownership in the payload as
        # well as through the per-user upstream token.
        if owner is None or owner != str(user["upstream_user_id"]):
            raise UpstreamError("会话不存在或无权访问", status=404)
        return payload

    async def _request(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        body: Any = None,
        form: Any = None,
    ) -> aiohttp.ClientResponse:
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            return await self._session.request(
                method, self.base_url + path, json=body, data=form, headers=headers
            )
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise UpstreamError("Open WebUI 不可达") from exc

    async def _models_catalog(self, token: str) -> list[dict]:
        resp = await self._request("GET", "/api/v1/models", token=token)
        status = resp.status
        payload = await resp.json(content_type=None)
        if status != 200 or not isinstance(payload, dict):
            raise UpstreamError("Open WebUI 模型目录读取失败", status=status)
        data = payload.get("data")
        return data if isinstance(data, list) else []

    async def list_models(self, *, user: dict, secret: bytes) -> list[dict]:
        token = await self._user_token(user, secret)
        return await self._models_catalog(token)

    async def list_models_admin(self) -> list[dict]:
        # Connector models are injected without DB rows; upstream's access
        # filter hides them from non-admin callers. The catalog (ids/names/
        # efforts) is not secret, so it is read server-side with the admin
        # token. Completions still use the per-user token.
        token = await self._get_admin_token()
        return await self._models_catalog(token)

    async def admin_model_efforts(self) -> dict[str, list[str]]:
        now = time.monotonic()
        if self._efforts_cache and now - self._efforts_cache[0] < self._efforts_ttl:
            return self._efforts_cache[1]
        for attempt in range(2):
            token = await self._get_admin_token(force=attempt > 0)
            resp = await self._request("GET", "/siwc/admin/models", token=token)
            status = resp.status
            if status == 401 and attempt == 0:
                self._admin_token = None
                continue
            payload = await resp.json(content_type=None)
            efforts: dict[str, list[str]] = {}
            if status == 200 and isinstance(payload, dict):
                for item in payload.get("models") or []:
                    if isinstance(item, dict) and isinstance(item.get("id"), str):
                        levels = item.get("reasoning_efforts")
                        efforts[item["id"]] = levels if isinstance(levels, list) else []
            self._efforts_cache = (now, efforts)
            return efforts
        self._efforts_cache = (now, {})
        return {}

    async def list_machines(self) -> list[dict]:
        token = await self._get_admin_token()
        resp = await self._request("GET", "/api/v1/configs/machines", token=token)
        status = resp.status
        payload = await resp.json(content_type=None)
        if status != 200:
            return []
        if isinstance(payload, list):
            return payload
        if isinstance(payload, dict):
            for key in ("MACHINE_CONNECTIONS", "items"):
                if isinstance(payload.get(key), list):
                    return payload[key]
        return []

    async def create_chat(self, *, user: dict, secret: bytes, model: str | None) -> dict:
        token = await self._user_token(user, secret)
        body = {"chat": {"id": "", "title": "", "models": [model] if model else []}}
        resp = await self._request("POST", "/api/v1/chats/new", token=token, body=body)
        status = resp.status
        payload = await resp.json(content_type=None)
        if status not in (200, 201) or not isinstance(payload, dict):
            raise UpstreamError("Open WebUI 新建会话失败", status=status)
        return payload

    async def upload_file(
        self,
        *,
        user: dict,
        secret: bytes,
        filename: str,
        mime: str | None,
        data: bytes,
        metadata: dict | None = None,
    ) -> dict:
        token = await self._user_token(user, secret)
        form = aiohttp.FormData()
        form.add_field("file", data, filename=filename, content_type=mime or "application/octet-stream")
        if metadata:
            form.add_field("metadata", json.dumps(metadata, ensure_ascii=False))
        resp = await self._request("POST", "/api/v1/files/", token=token, form=form)
        status = resp.status
        payload = await resp.json(content_type=None)
        if status not in (200, 201) or not isinstance(payload, dict):
            raise UpstreamError("Open WebUI 文件上传失败", status=status)
        return payload

    async def get_file_meta(self, *, user: dict, secret: bytes, file_id: str) -> dict | None:
        token = await self._user_token(user, secret)
        resp = await self._request("GET", "/api/v1/files/" + quote(file_id, safe=""), token=token)
        status = resp.status
        if status in (403, 404):
            return None
        payload = await resp.json(content_type=None)
        if status != 200 or not isinstance(payload, dict):
            return None
        if str(payload.get("user_id", "")) != str(user["upstream_user_id"]):
            return None
        return payload

    async def download_file(self, *, user: dict, secret: bytes, file_id: str) -> tuple[bytes, dict[str, str]]:
        token = await self._user_token(user, secret)
        resp = await self._request(
            "GET",
            "/api/v1/files/" + quote(file_id, safe="") + "/content?attachment=true",
            token=token,
        )
        status = resp.status
        if status in (403, 404):
            raise UpstreamError("文件不存在或无权访问", status=404)
        if status != 200:
            raise UpstreamError("Open WebUI 文件下载失败", status=status)
        data = await resp.read()
        headers = {k: v for k, v in resp.headers.items()}
        return data, headers

    async def list_runs(self, *, user: dict, secret: bytes, chat_id: str) -> list[str]:
        token = await self._user_token(user, secret)
        resp = await self._request(
            "GET", "/api/v1/chats/" + quote(chat_id, safe="") + "/runs", token=token
        )
        status = resp.status
        if status in (403, 404):
            raise UpstreamError("会话不存在或无权访问", status=404)
        payload = await resp.json(content_type=None)
        if status != 200 or not isinstance(payload, dict):
            return []
        run_ids = payload.get("run_ids")
        return run_ids if isinstance(run_ids, list) else []

    async def cancel_run(self, run_id: str) -> bool:
        # Run-level cancel is admin-only upstream; the shell uses its admin
        # token server-side, never exposing it to the browser.
        token = await self._get_admin_token()
        resp = await self._request(
            "POST", "/api/v1/runs/" + quote(run_id, safe="") + "/cancel", token=token
        )
        return resp.status in (200, 201, 204)

    async def completion_stream(
        self, *, user: dict, secret: bytes, payload: dict
    ) -> aiohttp.ClientResponse:
        token = await self._user_token(user, secret)
        return await self._request("POST", "/api/chat/completions", token=token, body=payload)

    async def save_chat(self, *, user: dict, secret: bytes, chat_id: str, chat_payload: dict) -> bool:
        token = await self._user_token(user, secret)
        resp = await self._request(
            "POST", "/api/v1/chats/" + quote(chat_id, safe=""), token=token, body={"chat": chat_payload}
        )
        return resp.status in (200, 201)

    async def append_messages(
        self, *, user: dict, secret: bytes, chat_id: str, messages: dict[str, dict]
    ) -> bool:
        token = await self._user_token(user, secret)
        resp = await self._request(
            "POST",
            "/api/v1/chats/" + quote(chat_id, safe="") + "/messages",
            token=token,
            body={"messages": messages},
        )
        return resp.status in (200, 201)

    async def update_message(
        self, *, user: dict, secret: bytes, chat_id: str, message_id: str, content: str
    ) -> bool:
        token = await self._user_token(user, secret)
        resp = await self._request(
            "POST",
            "/api/v1/chats/" + quote(chat_id, safe="") + "/messages/" + quote(message_id, safe=""),
            token=token,
            body={"content": content},
        )
        return resp.status in (200, 201)

    async def delete_message(
        self, *, user: dict, secret: bytes, chat_id: str, message_id: str
    ) -> bool:
        token = await self._user_token(user, secret)
        resp = await self._request(
            "DELETE",
            "/api/v1/chats/" + quote(chat_id, safe="") + "/messages/" + quote(message_id, safe=""),
            token=token,
        )
        return resp.status in (200, 201, 204)