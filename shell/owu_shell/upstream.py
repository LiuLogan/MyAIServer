"""Minimal Open WebUI API client used by the thin shell.

Only two upstream capabilities are needed for the first milestone:
- admin-side user creation (one Open WebUI user per shell username)
- per-user chat list reads

The admin token and per-user tokens stay in memory on the server side and are
never sent to the browser.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
from typing import Any

import aiohttp


class UpstreamError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def derive_upstream_password(secret: bytes, email: str) -> str:
    digest = hmac.new(secret, b"owu-shell-user:" + email.encode("utf-8"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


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

    async def _signin(self, email: str, password: str) -> str:
        status, payload = await self._json(
            "POST", "/api/v1/auths/signin", body={"email": email, "password": password}
        )
        if status != 200 or not isinstance(payload, dict) or not payload.get("token"):
            raise UpstreamError("Open WebUI 登录失败", status=status)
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
            if status != 200 or not isinstance(payload, dict) or not payload.get("id"):
                raise UpstreamError("Open WebUI 创建用户失败", status=status)
            return str(payload["id"])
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