"""Small in-process stand-in for the Open WebUI endpoints used by the shell.

This is test-only code: tokens and passwords are synthetic and never touch a
real Open WebUI instance.
"""

from __future__ import annotations

import asyncio
import secrets
from typing import Any

from aiohttp import web


class FakeOpenWebUI:
    def __init__(
        self,
        *,
        admin_email: str = "<your-native-admin-email>",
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
        self.chat_details: dict[str, dict[str, Any]] = {}
        self.chat_owners: dict[str, str] = {}
        self.detail_delays: dict[str, float] = {}
        self.detail_calls: list[str] = []
        self.detail_hits = 0
        self.list_calls: list[str] = []
        self.add_user_calls = 0
        self.reject_user_signin = False
        self.fail_chat_detail = False
        self.detail_unauthorized = False
        self.skip_detail_owner_check = False
        self._counter = 0

        self.model_data: list[dict[str, Any]] = [
            {"id": "gpt-5.6-luna", "name": "ChatGPT/GPT-5.6-Luna"},
            {"id": "gpt-6.3-astra", "name": "ChatGPT/GPT-6.3-Astra"},
        ]
        self.admin_models: list[dict[str, Any]] = [
            {"id": "gpt-5.6-luna", "name": "ChatGPT/GPT-5.6-Luna", "reasoning_efforts": ["low", "medium"]},
            {"id": "gpt-6.3-astra", "name": "ChatGPT/GPT-6.3-Astra", "reasoning_efforts": ["low", "medium", "high", "xhigh", "max"]},
        ]
        self.machines: list[dict[str, Any]] = [
            {
                "id": "owu-terminal",
                "name": "OwuMobile Terminal",
                "enabled": True,
                "url": "http://terminal:8000",
                "key": "fake-terminal-key",
                "auth_type": "bearer",
                "server_type": "terminal",
            }
        ]
        self.files: dict[str, dict[str, Any]] = {}
        self.file_counter = 0
        self.runs: dict[str, list[str]] = {}
        self.canceled_runs: list[str] = []
        self.completion_payloads: list[dict[str, Any]] = []
        self.completion_frames: list[str] = [
            'data: {"choices":[{"delta":{"content":"你好","reasoning_content":"正在思考"}}]}',
            'data: {"choices":[{"delta":{"content":"！","finish_reason":"stop"}}]}',
            "data: [DONE]",
        ]

    def make_app(self) -> web.Application:
        app = web.Application()
        app.router.add_post("/api/v1/auths/signin", self.signin)
        app.router.add_post("/api/v1/auths/add", self.add_user)
        app.router.add_get("/api/v1/chats/list", self.list_chats)
        app.router.add_get("/api/v1/chats/{chat_id}", self.chat_detail)
        app.router.add_get("/api/v1/models", self.models)
        app.router.add_get("/siwc/admin/models", self.admin_models_handler)
        app.router.add_get("/api/v1/configs/machines", self.machines_handler)
        app.router.add_post("/api/v1/chats/new", self.new_chat)
        app.router.add_post("/api/chat/completions", self.completion)
        app.router.add_get("/api/v1/chats/{chat_id}/runs", self.list_runs)
        app.router.add_post("/api/v1/runs/{run_id}/cancel", self.cancel_run)
        app.router.add_post("/api/v1/files/", self.upload_file)
        app.router.add_get("/api/v1/files/{file_id}", self.file_meta)
        app.router.add_get("/api/v1/files/{file_id}/content", self.file_content)
        app.router.add_post("/api/v1/chats/{chat_id}/messages/{message_id}", self.update_message)
        app.router.add_delete("/api/v1/chats/{chat_id}/messages/{message_id}", self.delete_message)
        return app

    def user_by_name(self, name: str) -> dict[str, Any]:
        for user in self.users.values():
            if user["name"] == name:
                return user
        raise AssertionError(f"user not found: {name}")

    def seed_chat(
        self,
        user_id: str,
        title: str,
        chat_id: str | None = None,
        *,
        messages: list[dict[str, Any]] | None = None,
        history: dict[str, Any] | None = None,
    ) -> str:
        chat_id = chat_id or f"chat-{secrets.token_hex(4)}"
        self.chats.setdefault(user_id, []).append(
            {
                "id": chat_id,
                "title": title,
                "created_at": 1_700_000_000,
                "updated_at": 1_700_000_100,
            }
        )
        chat_payload: dict[str, Any] = {
            "title": title,
            "messages": messages or [],
        }
        if history is not None:
            chat_payload["history"] = history
        self.chat_details[chat_id] = {
            "id": chat_id,
            "user_id": user_id,
            "title": title,
            "chat": chat_payload,
        }
        self.chat_owners[chat_id] = user_id
        return chat_id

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
        if self.reject_user_signin and email != self.admin_email.lower():
            return web.json_response({"detail": "INVALID_CRED"}, status=400)
        user = self.users.get(email) or (
            self.users_by_id["admin-1"] if email == self.admin_email.lower() else None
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
        self.add_user_calls += 1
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
        self.list_calls.append(user["id"])
        return web.json_response(self.chats.get(user["id"], []))

    async def chat_detail(self, request: web.Request) -> web.Response:
        user = self._bearer_user(request)
        if not user:
            return web.json_response({"detail": "UNAUTHORIZED"}, status=401)
        chat_id = request.match_info["chat_id"]
        self.detail_hits += 1
        self.detail_calls.append(user["id"])
        if self.detail_unauthorized:
            # Mirror real Open WebUI 0.14.3 returning 401 for a non-owner chat.
            return web.json_response({"detail": "UNAUTHORIZED"}, status=401)
        if self.fail_chat_detail:
            return web.json_response({"detail": "UPSTREAM_ERROR"}, status=500)
        detail = self.chat_details.get(chat_id)
        if not detail or (
            not self.skip_detail_owner_check
            and self.chat_owners.get(chat_id) != user["id"]
        ):
            return web.json_response({"detail": "NOT_FOUND"}, status=404)
        delay = self.detail_delays.get(chat_id, 0)
        if delay:
            await asyncio.sleep(delay)
        return web.json_response(detail)

    async def models(self, request: web.Request) -> web.Response:
        if not self._bearer_user(request):
            return web.json_response({"detail": "UNAUTHORIZED"}, status=401)
        return web.json_response({"data": self.model_data})

    async def admin_models_handler(self, request: web.Request) -> web.Response:
        if not self._bearer_user(request):
            return web.json_response({"detail": "UNAUTHORIZED"}, status=401)
        return web.json_response({"models": self.admin_models})

    async def machines_handler(self, request: web.Request) -> web.Response:
        if not self._bearer_user(request):
            return web.json_response({"detail": "UNAUTHORIZED"}, status=401)
        return web.json_response({"MACHINE_CONNECTIONS": self.machines})

    async def new_chat(self, request: web.Request) -> web.Response:
        user = self._bearer_user(request)
        if not user:
            return web.json_response({"detail": "UNAUTHORIZED"}, status=401)
        data = await request.json()
        chat = data.get("chat") if isinstance(data.get("chat"), dict) else data
        chat_id = f"chat-{secrets.token_hex(4)}"
        self.chat_details[chat_id] = {
            "id": chat_id,
            "user_id": user["id"],
            "title": chat.get("title") or "",
            "chat": {"id": chat_id, "title": chat.get("title") or "", "history": {"messages": {}, "currentId": None}},
        }
        self.chat_owners[chat_id] = user["id"]
        return web.json_response({"id": chat_id, "title": chat.get("title") or "", "chat": {"id": chat_id}})

    async def completion(self, request: web.Request) -> web.Response:
        user = self._bearer_user(request)
        if not user:
            return web.json_response({"detail": "UNAUTHORIZED"}, status=401)
        self.completion_payloads.append(await request.json())
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        for frame in self.completion_frames:
            await response.write((frame + "\n\n").encode("utf-8"))
        return response

    async def list_runs(self, request: web.Request) -> web.Response:
        if not self._bearer_user(request):
            return web.json_response({"detail": "UNAUTHORIZED"}, status=401)
        chat_id = request.match_info["chat_id"]
        return web.json_response({"run_ids": self.runs.get(chat_id, [])})

    async def cancel_run(self, request: web.Request) -> web.Response:
        run_id = request.match_info["run_id"]
        self.canceled_runs.append(run_id)
        return web.json_response({"ok": True})

    async def upload_file(self, request: web.Request) -> web.Response:
        user = self._bearer_user(request)
        if not user:
            return web.json_response({"detail": "UNAUTHORIZED"}, status=401)
        multipart = await request.multipart()
        field = await multipart.next()
        data = await field.read()
        self.file_counter += 1
        file_id = f"file-{self.file_counter}"
        self.files[file_id] = {
            "id": file_id,
            "user_id": user["id"],
            "filename": field.filename,
            "data": data,
            "meta": {"name": field.filename, "content_type": field.headers.get("Content-Type"), "size": len(data)},
        }
        public = {k: v for k, v in self.files[file_id].items() if k != "data"}
        return web.json_response(public, status=201)

    async def file_meta(self, request: web.Request) -> web.Response:
        user = self._bearer_user(request)
        if not user:
            return web.json_response({"detail": "UNAUTHORIZED"}, status=401)
        file_id = request.match_info["file_id"]
        entry = self.files.get(file_id)
        if not entry or entry["user_id"] != user["id"]:
            return web.json_response({"detail": "NOT_FOUND"}, status=404)
        public = {k: v for k, v in entry.items() if k != "data"}
        return web.json_response(public)

    async def file_content(self, request: web.Request) -> web.Response:
        user = self._bearer_user(request)
        if not user:
            return web.json_response({"detail": "UNAUTHORIZED"}, status=401)
        file_id = request.match_info["file_id"]
        entry = self.files.get(file_id)
        if not entry or entry["user_id"] != user["id"]:
            return web.json_response({"detail": "NOT_FOUND"}, status=404)
        return web.Response(
            body=entry["data"],
            content_type=entry["meta"]["content_type"] or "application/octet-stream",
            headers={"Content-Disposition": f"attachment; filename={entry['filename']}"},
        )

    async def update_message(self, request: web.Request) -> web.Response:
        user = self._bearer_user(request)
        if not user:
            return web.json_response({"detail": "UNAUTHORIZED"}, status=401)
        chat_id = request.match_info["chat_id"]
        message_id = request.match_info["message_id"]
        detail = self.chat_details.get(chat_id)
        if not detail or self.chat_owners.get(chat_id) != user["id"]:
            return web.json_response({"detail": "NOT_FOUND"}, status=404)
        body = await request.json()
        history = detail["chat"].setdefault("history", {"messages": {}, "currentId": None})
        msg = history["messages"].get(message_id)
        if msg is not None:
            msg["content"] = body.get("content", msg["content"])
        return web.json_response(detail)

    async def delete_message(self, request: web.Request) -> web.Response:
        user = self._bearer_user(request)
        if not user:
            return web.json_response({"detail": "UNAUTHORIZED"}, status=401)
        chat_id = request.match_info["chat_id"]
        message_id = request.match_info["message_id"]
        detail = self.chat_details.get(chat_id)
        if not detail or self.chat_owners.get(chat_id) != user["id"]:
            return web.json_response({"detail": "NOT_FOUND"}, status=404)
        history = detail["chat"].setdefault("history", {"messages": {}, "currentId": None})
        history["messages"].pop(message_id, None)
        return web.json_response(True)