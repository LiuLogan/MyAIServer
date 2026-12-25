"""Small in-process stand-in for the Open WebUI endpoints used by the shell.

This is test-only code: tokens and passwords are synthetic and never touch a
real Open WebUI instance.
"""

from __future__ import annotations

import secrets
from typing import Any

from aiohttp import web


class FakeOpenWebUI:
    def __init__(
        self,
        *,
        admin_email: str = "admin@owu-mobile.local",
        admin_password: str = "admin-test-password",
    ):
        self.admin_email = admin_email
        self.admin_password = admin_password
        self.users: dict[str, dict[str, Any]] = {}
        self.users_by_id: dict[str, dict[str, Any]] = {
            "admin-1": {
                "id": "admin-1",
                "email": admin_email,
                "name": "Admin",
                "role": "admin",
                "password": admin_password,
            }
        }
        self.tokens: dict[str, str] = {}
        self.chats: dict[str, list[dict[str, Any]]] = {}
        self._counter = 0

    def make_app(self) -> web.Application:
        app = web.Application()
        app.router.add_post("/api/v1/auths/signin", self.signin)
        app.router.add_post("/api/v1/auths/add", self.add_user)
        app.router.add_get("/api/v1/chats/list", self.list_chats)
        return app

    def user_by_name(self, name: str) -> dict[str, Any]:
        for user in self.users.values():
            if user["name"] == name:
                return user
        raise AssertionError(f"user not found: {name}")

    def seed_chat(self, user_id: str, title: str, chat_id: str | None = None) -> None:
        self.chats.setdefault(user_id, []).append(
            {
                "id": chat_id or f"chat-{secrets.token_hex(4)}",
                "title": title,
                "created_at": 1_700_000_000,
                "updated_at": 1_700_000_100,
            }
        )

    def _bearer_user(self, request: web.Request) -> dict[str, Any] | None:
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            return None
        user_id = self.tokens.get(header[7:])
        return self.users_by_id.get(user_id) if user_id else None

    async def signin(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
        except Exception:
            return web.json_response({"detail": "bad request"}, status=400)
        email = str(data.get("email", "")).strip().lower()
        password = str(data.get("password", ""))
        user = self.users.get(email) or (
            self.users_by_id["admin-1"] if email == self.admin_email else None
        )
        if not user or user["password"] != password:
            return web.json_response({"detail": "INVALID_CRED"}, status=400)
        token = f"fake-token-{secrets.token_hex(12)}"
        self.tokens[token] = user["id"]
        return web.json_response(
            {
                "token": token,
                "token_type": "Bearer",
                "id": user["id"],
                "email": user["email"],
                "name": user["name"],
                "role": user["role"],
            }
        )

    async def add_user(self, request: web.Request) -> web.Response:
        caller = self._bearer_user(request)
        if not caller or caller["role"] != "admin":
            return web.json_response({"detail": "FORBIDDEN"}, status=401)
        try:
            data = await request.json()
        except Exception:
            return web.json_response({"detail": "bad request"}, status=400)
        email = str(data.get("email", "")).strip().lower()
        if not email or email in self.users:
            return web.json_response({"detail": "EMAIL_TAKEN"}, status=400)
        self._counter += 1
        user = {
            "id": f"user-{self._counter}",
            "email": email,
            "name": str(data.get("name", "")),
            "role": str(data.get("role") or "user"),
            "password": str(data.get("password", "")),
        }
        self.users[email] = user
        self.users_by_id[user["id"]] = user
        return web.json_response(
            {"id": user["id"], "email": user["email"], "name": user["name"], "role": user["role"]}
        )

    async def list_chats(self, request: web.Request) -> web.Response:
        user = self._bearer_user(request)
        if not user:
            return web.json_response({"detail": "UNAUTHORIZED"}, status=401)
        return web.json_response(self.chats.get(user["id"], []))