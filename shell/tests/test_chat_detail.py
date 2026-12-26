"""Offline tests for the read-only chat detail path (T-002 / D-006).

Run from ``shell/``:
    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import aiohttp
from aiohttp.test_utils import TestServer

from owu_shell.app import create_app
from owu_shell.config import Config
from owu_shell.upstream import normalize_chat

from tests.fake_openwebui import FakeOpenWebUI


class ChatDetailTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.fake = FakeOpenWebUI()
        self.fake_server = TestServer(self.fake.make_app())
        await self.fake_server.start_server()
        self.fake_url = str(self.fake_server.make_url("")).rstrip("/")
        cfg = Config(
            upstream=self.fake_url,
            listen_host="127.0.0.1",
            listen_port=0,
            data_dir=self.data_dir,
            admin_email=self.fake.admin_email,
            admin_password=self.fake.admin_password,
            cookie_secure=False,
        )
        self.shell_server = TestServer(create_app(cfg))
        await self.shell_server.start_server()
        self.base = str(self.shell_server.make_url("")).rstrip("/")
        self.sessions: list[aiohttp.ClientSession] = []

    async def asyncTearDown(self) -> None:
        for session in self.sessions:
            await session.close()
        await self.shell_server.close()
        await self.fake_server.close()
        self.tmp.cleanup()

    async def _session(self) -> aiohttp.ClientSession:
        session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
        self.sessions.append(session)
        return session

    async def _register(self, session: aiohttp.ClientSession, username: str, password: str):
        return await session.post(
            f"{self.base}/api/register",
            json={"username": username, "password": password},
        )

    async def test_own_chat_detail_restores_active_branch_in_order(self) -> None:
        session = await self._session()
        self.assertEqual((await self._register(session, "alice", "alice-pw")).status, 201)
        alice = self.fake.user_by_name("alice")
        messages = [
            {"id": "m1", "parentId": None, "role": "user", "content": "你好"},
            {"id": "m2", "parentId": "m1", "role": "assistant", "content": "分支 A"},
            {"id": "m3", "parentId": "m1", "role": "assistant", "content": "分支 B"},
            {"id": "m4", "parentId": "m3", "role": "user", "content": "继续 B"},
        ]
        history = {
            "messages": {msg["id"]: msg for msg in messages},
            "currentId": "m4",
        }
        chat_id = self.fake.seed_chat(
            alice["id"], "分支示例", "chat-branch", messages=messages, history=history
        )

        response = await session.get(f"{self.base}/api/chats/{chat_id}")
        self.assertEqual(response.status, 200)
        payload = await response.json()
        chat = payload["chat"]
        self.assertEqual(chat["id"], "chat-branch")
        self.assertEqual(chat["title"], "分支示例")
        self.assertEqual([msg["id"] for msg in chat["messages"]], ["m1", "m3", "m4"])
        self.assertEqual([msg["role"] for msg in chat["messages"]], ["user", "assistant", "user"])
        self.assertEqual([msg["content"] for msg in chat["messages"]], ["你好", "分支 B", "继续 B"])
        # Detail read went through Alice's upstream token, not the admin token.
        self.assertEqual(self.fake.detail_calls, [alice["id"]])

    async def test_empty_chat_returns_empty_message_list(self) -> None:
        session = await self._session()
        self.assertEqual((await self._register(session, "alice", "alice-pw")).status, 201)
        alice = self.fake.user_by_name("alice")
        chat_id = self.fake.seed_chat(alice["id"], "空对话", "chat-empty")

        response = await session.get(f"{self.base}/api/chats/{chat_id}")
        self.assertEqual(response.status, 200)
        chat = (await response.json())["chat"]
        self.assertEqual(chat["title"], "空对话")
        self.assertEqual(chat["messages"], [])

    async def test_cross_user_chat_detail_is_denied(self) -> None:
        alice_session = await self._session()
        self.assertEqual((await self._register(alice_session, "alice", "alice-pw")).status, 201)
        alice = self.fake.user_by_name("alice")
        chat_id = self.fake.seed_chat(
            alice["id"],
            "alice-secret",
            "chat-alice-secret",
            messages=[{"id": "m1", "role": "user", "content": "只有 Alice 能看"}],
        )

        bob_session = await self._session()
        self.assertEqual((await self._register(bob_session, "bob", "bob-pw")).status, 201)
        bob = self.fake.user_by_name("bob")

        response = await bob_session.get(f"{self.base}/api/chats/{chat_id}")
        self.assertEqual(response.status, 404)
        payload = await response.json()
        self.assertNotIn("只有 Alice 能看", str(payload))
        self.assertEqual(self.fake.detail_calls, [bob["id"]])
        self.assertNotIn("admin-1", self.fake.detail_calls)

        response = await alice_session.get(f"{self.base}/api/chats/{chat_id}")
        self.assertEqual(response.status, 200)

    async def test_unauthenticated_and_invalid_chat_id(self) -> None:
        anonymous = await self._session()
        response = await anonymous.get(f"{self.base}/api/chats/chat-any")
        self.assertEqual(response.status, 401)

        session = await self._session()
        self.assertEqual((await self._register(session, "alice", "alice-pw")).status, 201)
        response = await session.get(f"{self.base}/api/chats/not.a.valid.id")
        self.assertEqual(response.status, 404)
        self.assertEqual(self.fake.detail_calls, [])

    async def test_detail_upstream_401_normalizes_to_404_without_retry(self) -> None:
        alice_session = await self._session()
        self.assertEqual((await self._register(alice_session, "alice", "alice-pw")).status, 201)
        alice = self.fake.user_by_name("alice")
        chat_id = self.fake.seed_chat(
            alice["id"],
            "alice-secret",
            "chat-401",
            messages=[{"id": "m1", "role": "user", "content": "只有 Alice 能看"}],
        )

        bob_session = await self._session()
        self.assertEqual((await self._register(bob_session, "bob", "bob-pw")).status, 201)
        bob = self.fake.user_by_name("bob")
        # Real Open WebUI 0.14.3 answers 401 for a non-owner detail read.
        self.fake.detail_unauthorized = True

        response = await bob_session.get(f"{self.base}/api/chats/{chat_id}")
        self.assertEqual(response.status, 404)
        payload = await response.json()
        self.assertNotIn("只有 Alice 能看", str(payload))
        # The 401 must not trigger a token refresh + retry: one detail hit only.
        self.assertEqual(self.fake.detail_hits, 1)
        self.assertEqual(self.fake.detail_calls, [bob["id"]])
        self.assertNotIn("admin-1", self.fake.detail_calls)

    async def test_upstream_failure_is_reported_as_502(self) -> None:
        session = await self._session()
        self.assertEqual((await self._register(session, "alice", "alice-pw")).status, 201)
        alice = self.fake.user_by_name("alice")
        chat_id = self.fake.seed_chat(alice["id"], "坏掉的对话", "chat-broken")
        self.fake.fail_chat_detail = True

        response = await session.get(f"{self.base}/api/chats/{chat_id}")
        self.assertEqual(response.status, 502)
        payload = await response.json()
        self.assertIn("读取会话失败", payload["error"])

    async def test_missing_owner_in_upstream_payload_fails_closed(self) -> None:
        session = await self._session()
        self.assertEqual((await self._register(session, "alice", "alice-pw")).status, 201)
        alice = self.fake.user_by_name("alice")
        chat_id = self.fake.seed_chat(alice["id"], "无归属", "chat-no-owner")
        self.fake.chat_details[chat_id].pop("user_id")

        response = await session.get(f"{self.base}/api/chats/{chat_id}")
        self.assertEqual(response.status, 404)

    def test_normalize_chat_handles_dict_messages_list_content_and_branches(self) -> None:
        payload = {
            "id": "c1",
            "title": "T",
            "chat": {
                "messages": {
                    "m1": {
                        "id": "m1",
                        "parentId": None,
                        "role": "user",
                        "content": [{"type": "text", "text": "你好"}, {"type": "text", "text": "！"}],
                    },
                    "m2": {
                        "id": "m2",
                        "parentId": "m1",
                        "role": "assistant",
                        "content": "当前分支",
                    },
                    "m3": {
                        "id": "m3",
                        "parentId": "m1",
                        "role": "assistant",
                        "content": "旧分支",
                    },
                },
                "history": {"currentId": "m2"},
            },
        }
        chat = normalize_chat(payload)
        self.assertEqual(chat["id"], "c1")
        self.assertEqual(chat["title"], "T")
        self.assertEqual([m["id"] for m in chat["messages"]], ["m1", "m2"])
        self.assertEqual(chat["messages"][0]["content"], "你好！")
        self.assertEqual(chat["messages"][1]["role"], "assistant")

    def test_normalize_chat_without_history_keeps_upstream_list_order(self) -> None:
        payload = {
            "id": "c2",
            "chat": {
                "messages": [
                    {"id": "a", "role": "user", "content": "first"},
                    {"id": "b", "role": "assistant", "content": None},
                ]
            },
        }
        chat = normalize_chat(payload)
        self.assertEqual(chat["title"], "")
        self.assertEqual([m["id"] for m in chat["messages"]], ["a", "b"])
        self.assertEqual([m["content"] for m in chat["messages"]], ["first", ""])

    def test_normalize_chat_tolerates_json_string_chat_and_missing_current_branch(self) -> None:
        payload = {
            "id": "c3",
            "title": "string-chat",
            "chat": '{"messages": [{"id": "x", "role": "user", "content": "hi"}]}',
        }
        chat = normalize_chat(payload)
        self.assertEqual([m["id"] for m in chat["messages"]], ["x"])

        fallback = {
            "id": "c4",
            "chat": {
                "messages": [{"id": "a", "role": "user", "content": "first"}],
                "history": {"currentId": "missing", "messages": {}},
            },
        }
        chat = normalize_chat(fallback)
        self.assertEqual([m["id"] for m in chat["messages"]], ["a"])

    async def test_shell_rejects_other_owner_payload_even_if_upstream_returns_200(self) -> None:
        alice_session = await self._session()
        self.assertEqual((await self._register(alice_session, "alice", "alice-pw")).status, 201)
        alice = self.fake.user_by_name("alice")
        chat_id = self.fake.seed_chat(
            alice["id"],
            "alice-upstream-leak",
            "chat-leak-probe",
            messages=[{"id": "m1", "role": "user", "content": "Alice only body"}],
        )

        bob_session = await self._session()
        self.assertEqual((await self._register(bob_session, "bob", "bob-pw")).status, 201)
        bob = self.fake.user_by_name("bob")
        # Simulate a permissive upstream that returns Alice's payload to Bob.
        self.fake.skip_detail_owner_check = True

        response = await bob_session.get(f"{self.base}/api/chats/{chat_id}")
        self.assertEqual(response.status, 404)
        payload = await response.json()
        self.assertNotIn("Alice only body", str(payload))
        self.assertEqual(self.fake.detail_calls, [bob["id"]])

    async def test_detail_upstream_signin_failure_does_not_fallback_to_admin(self) -> None:
        session = await self._session()
        self.assertEqual((await self._register(session, "alice", "alice-pw")).status, 201)
        alice = self.fake.user_by_name("alice")
        chat_id = self.fake.seed_chat(alice["id"], "登录失效", "chat-login-fail")
        self.fake.reject_user_signin = True

        response = await session.get(f"{self.base}/api/chats/{chat_id}")
        self.assertEqual(response.status, 502)
        self.assertEqual(self.fake.detail_calls, [])

    async def test_static_page_has_readonly_chat_view_and_stale_response_guard(self) -> None:
        session = await self._session()
        response = await session.get(f"{self.base}/")
        self.assertEqual(response.status, 200)
        html = await response.text()
        self.assertIn('id="chat-view"', html)
        self.assertIn('id="message-list"', html)
        self.assertIn("返回列表", html)
        self.assertNotIn("点赞", html)
        self.assertNotIn("点踩", html)

        response = await session.get(f"{self.base}/assets/app.js")
        self.assertEqual(response.status, 200)
        script = await response.text()
        self.assertIn("AbortController", script)
        self.assertIn("detailSeq", script)
        self.assertIn("/api/chats/", script)

class NormalizeChatEdgeTests(unittest.TestCase):
    def test_broken_parent_chain_falls_back_without_dropping_messages(self) -> None:
        messages = [
            {"id": "m1", "parentId": None, "role": "user", "content": "one"},
            {"id": "m2", "parentId": "m1", "role": "assistant", "content": "two"},
            # m3 intentionally lacks parentId, so the m4->m3 chain is truncated.
            {"id": "m3", "role": "assistant", "content": "three"},
            {"id": "m4", "parentId": "m3", "role": "user", "content": "four"},
        ]
        payload = {
            "id": "broken",
            "chat": {"messages": messages, "history": {"currentId": "m4"}},
        }
        chat = normalize_chat(payload)
        self.assertEqual([m["id"] for m in chat["messages"]], ["m1", "m2", "m3", "m4"])

    def test_cycle_and_missing_parent_links_fall_back_to_upstream_order(self) -> None:
        cycle = {
            "id": "cycle",
            "chat": {
                "messages": [
                    {"id": "m1", "parentId": "m2", "role": "user", "content": "1"},
                    {"id": "m2", "parentId": "m1", "role": "assistant", "content": "2"},
                ],
                "history": {"currentId": "m1"},
            },
        }
        chat = normalize_chat(cycle)
        self.assertEqual([m["id"] for m in chat["messages"]], ["m1", "m2"])

        no_parent = {
            "id": "noparent",
            "chat": {
                "messages": [
                    {"id": "m1", "role": "user", "content": "1"},
                    {"id": "m2", "role": "assistant", "content": "2"},
                ],
                "history": {"currentId": "m2"},
            },
        }
        chat = normalize_chat(no_parent)
        self.assertEqual([m["id"] for m in chat["messages"]], ["m1", "m2"])

    def test_missing_ids_duplicate_ids_and_content_variants_do_not_crash(self) -> None:
        payload = {
            "id": "variants",
            "chat": {
                "messages": [
                    {"role": "user", "content": 1},
                    {"role": "assistant", "content": {"text": "nested"}},
                    {"id": "dup", "role": "user", "content": ["x", {"text": "y"}]},
                    {"id": "dup", "role": "assistant", "content": None},
                ]
            },
        }
        chat = normalize_chat(payload)
        self.assertEqual([m["id"] for m in chat["messages"]], ["m0", "m1", "dup", "dup"])
        self.assertEqual([m["content"] for m in chat["messages"]], ["1", "nested", "xy", ""])

    def test_empty_or_malformed_payloads_never_raise(self) -> None:
        self.assertEqual(normalize_chat({}), {"id": "", "title": "", "messages": []})
        for payload in (
            {"chat": {"messages": 5}},
            {"chat": {"messages": [], "history": ["not", "a", "dict"]}},
            {"chat": None, "messages": "bad"},
            {"id": 3, "title": None, "chat": "not-json"},
        ):
            chat = normalize_chat(payload)
            self.assertIn("messages", chat)
            self.assertIsInstance(chat["messages"], list)

if __name__ == "__main__":
    unittest.main()
