"""Offline tests for send stream, status, stop, ownership, edit and delete."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import aiohttp
from aiohttp.test_utils import TestServer

from owu_shell.app import create_app
from owu_shell.config import Config

from tests.fake_openwebui import FakeOpenWebUI


def _parse_sse(text: str) -> list[dict]:
    events: list[dict] = []
    for block in text.split("\n\n"):
        for line in block.split("\n"):
            line = line.strip()
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    return events


class MessagesRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.fake = FakeOpenWebUI()
        self.fake_server = TestServer(self.fake.make_app())
        await self.fake_server.start_server()
        self.cfg = Config(
            upstream=str(self.fake_server.make_url("")).rstrip("/"),
            listen_host="127.0.0.1",
            listen_port=0,
            data_dir=Path(self.tmp.name),
            admin_email=self.fake.admin_email,
            admin_password=self.fake.admin_password,
            cookie_secure=False,
        )
        self.shell_server = TestServer(create_app(self.cfg))
        await self.shell_server.start_server()
        self.base = str(self.shell_server.make_url("")).rstrip("/")
        self.session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))

    async def asyncTearDown(self) -> None:
        await self.session.close()
        await self.shell_server.close()
        await self.fake_server.close()
        self.tmp.cleanup()

    async def _register(self, username: str, password: str) -> aiohttp.ClientResponse:
        return await self.session.post(
            f"{self.base}/api/register", json={"username": username, "password": password}
        )

    def _seed(self, user_id: str, chat_id: str) -> None:
        history = {
            "currentId": "m1",
            "messages": {
                "m1": {
                    "id": "m1",
                    "role": "user",
                    "content": "开场",
                    "parentId": None,
                    "timestamp": 1_700_000_000,
                }
            },
        }
        self.fake.seed_chat(user_id, "会话", chat_id, history=history)

    async def test_send_stream_emits_start_content_reasoning_snapshot_done(self) -> None:
        await self._register("alice", "alice-pw")
        alice = self.fake.user_by_name("alice")
        self._seed(alice["id"], "chat-alice")

        response = await self.session.post(
            f"{self.base}/api/chats/chat-alice/messages",
            json={
                "content": "你好",
                "model": "gpt-5.6-luna",
                "reasoning_level": "medium",
            },
        )
        self.assertEqual(response.status, 200)
        events = _parse_sse(await response.text())
        types = [e["type"] for e in events]
        self.assertEqual(types[0], "start")
        self.assertIn("content", types)
        self.assertIn("reasoning", types)
        self.assertIn("snapshot", types)
        self.assertEqual(types[-1], "done")

        content = "".join(e["delta"] for e in events if e["type"] == "content")
        self.assertEqual(content, "你好！")
        reasoning = "".join(e["delta"] for e in events if e["type"] == "reasoning")
        self.assertEqual(reasoning, "正在思考")

        payload = self.fake.completion_payloads[0]
        self.assertEqual(payload["model"], "gpt-5.6-luna")
        self.assertEqual(payload["reasoning_effort"], "medium")
        self.assertEqual(payload["chat_id"], "chat-alice")

    async def test_cross_user_chat_is_404(self) -> None:
        await self._register("alice", "alice-pw")
        alice = self.fake.user_by_name("alice")
        self._seed(alice["id"], "chat-alice")

        bob_session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
        try:
            await bob_session.post(
                f"{self.base}/api/register", json={"username": "bob", "password": "bob-pw"}
            )
            detail = await bob_session.get(f"{self.base}/api/chats/chat-alice")
            self.assertEqual(detail.status, 404)
            send = await bob_session.post(
                f"{self.base}/api/chats/chat-alice/messages", json={"content": "偷访"}
            )
            self.assertEqual(send.status, 404)
        finally:
            await bob_session.close()

    async def test_unauthorized_send_is_401(self) -> None:
        anonymous = aiohttp.ClientSession()
        try:
            response = await anonymous.post(
                f"{self.base}/api/chats/chat-x/messages", json={"content": "x"}
            )
            self.assertEqual(response.status, 401)
        finally:
            await anonymous.close()

    async def test_status_idle_and_attachment_ownership(self) -> None:
        await self._register("alice", "alice-pw")
        alice = self.fake.user_by_name("alice")
        self._seed(alice["id"], "chat-alice")

        status = await self.session.get(f"{self.base}/api/chats/chat-alice/status")
        self.assertEqual(status.status, 200)
        body = await status.json()
        self.assertEqual(body["state"], "idle")
        self.assertTrue(body["saved"])

        form = aiohttp.FormData()
        form.add_field("file", b"hello", filename="a.txt", content_type="text/plain")
        upload = await self.session.post(f"{self.base}/api/files", data=form)
        self.assertEqual(upload.status, 201)
        file_id = (await upload.json())["file"]["id"]

        bob_session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
        try:
            await bob_session.post(
                f"{self.base}/api/register", json={"username": "bob", "password": "bob-pw"}
            )
            leak = await bob_session.post(
                f"{self.base}/api/chats/chat-alice/messages",
                json={"content": "带附件", "attachment_ids": [file_id]},
            )
            self.assertEqual(leak.status, 404)
        finally:
            await bob_session.close()

    async def test_edit_and_delete_message(self) -> None:
        await self._register("alice", "alice-pw")
        alice = self.fake.user_by_name("alice")
        self._seed(alice["id"], "chat-alice")

        edit = await self.session.post(
            f"{self.base}/api/chats/chat-alice/messages/m1", json={"content": "改后内容"}
        )
        self.assertEqual(edit.status, 200)
        detail = await self.session.get(f"{self.base}/api/chats/chat-alice")
        messages = (await detail.json())["chat"]["messages"]
        self.assertEqual(messages[0]["content"], "改后内容")

        delete = await self.session.delete(f"{self.base}/api/chats/chat-alice/messages/m1")
        self.assertEqual(delete.status, 200)
        detail = await self.session.get(f"{self.base}/api/chats/chat-alice")
        self.assertEqual((await detail.json())["chat"]["messages"], [])

    async def test_stop_chat(self) -> None:
        await self._register("alice", "alice-pw")
        alice = self.fake.user_by_name("alice")
        self._seed(alice["id"], "chat-alice")
        self.fake.runs["chat-alice"] = ["run-1"]

        response = await self.session.post(f"{self.base}/api/chats/chat-alice/stop")
        self.assertEqual(response.status, 200)
        self.assertEqual(self.fake.canceled_runs, ["run-1"])


if __name__ == "__main__":
    unittest.main()
