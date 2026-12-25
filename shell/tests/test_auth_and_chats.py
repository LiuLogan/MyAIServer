"""Offline integration tests for the thin shell's first path.

Run from ``shell/``:
    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import aiohttp
from aiohttp.test_utils import TestServer

from owu_shell.app import COOKIE_MAX_AGE, COOKIE_NAME, create_app
from owu_shell.config import Config

from tests.fake_openwebui import FakeOpenWebUI


class ShellFirstPathTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.fake = FakeOpenWebUI()
        self.fake_server = TestServer(self.fake.make_app())
        await self.fake_server.start_server()
        self.fake_url = str(self.fake_server.make_url("")).rstrip("/")
        self.shell_server: TestServer | None = None
        self.base = ""
        self.sessions: list[aiohttp.ClientSession] = []
        await self._start_shell()

    async def asyncTearDown(self) -> None:
        for session in self.sessions:
            await session.close()
        if self.shell_server is not None:
            await self.shell_server.close()
        await self.fake_server.close()
        self.tmp.cleanup()

    async def _start_shell(self) -> None:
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

    async def _session(self) -> aiohttp.ClientSession:
        session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
        self.sessions.append(session)
        return session

    async def _register(self, session: aiohttp.ClientSession, username: str, password: str):
        return await session.post(
            f"{self.base}/api/register",
            json={"username": username, "password": password},
        )

    async def test_register_persists_cookie_and_isolates_chat_lists(self) -> None:
        alice = await self._session()
        response = await self._register(alice, "alice", "alice-pw")
        self.assertEqual(response.status, 201)
        self.assertIn(COOKIE_NAME, response.cookies)
        alice_user = self.fake.user_by_name("alice")
        self.fake.seed_chat(alice_user["id"], "alice-only", "chat-alice")

        response = await alice.get(f"{self.base}/api/chats")
        self.assertEqual(response.status, 200)
        payload = await response.json()
        self.assertEqual([chat["title"] for chat in payload["chats"]], ["alice-only"])

        bob = await self._session()
        response = await self._register(bob, "bob", "bob-pw")
        self.assertEqual(response.status, 201)
        bob_user = self.fake.user_by_name("bob")
        self.fake.seed_chat(bob_user["id"], "bob-only", "chat-bob")

        response = await bob.get(f"{self.base}/api/chats")
        payload = await response.json()
        self.assertEqual([chat["title"] for chat in payload["chats"]], ["bob-only"])

        # Alice's session is untouched by Bob's registration and still sees only her chat.
        response = await alice.get(f"{self.base}/api/me")
        self.assertEqual(response.status, 200)
        self.assertEqual((await response.json())["username"], "alice")
        response = await alice.get(f"{self.base}/api/chats")
        payload = await response.json()
        self.assertEqual([chat["title"] for chat in payload["chats"]], ["alice-only"])

    async def test_duplicate_username_wrong_password_and_login(self) -> None:
        alice = await self._session()
        self.assertEqual((await self._register(alice, "alice", "alice-pw")).status, 201)

        other = await self._session()
        duplicate = await self._register(other, "alice", "another-pw")
        self.assertEqual(duplicate.status, 409)
        self.assertEqual(len(self.fake.users), 1)

        wrong = await other.post(
            f"{self.base}/api/login",
            json={"username": "alice", "password": "wrong-pw"},
        )
        self.assertEqual(wrong.status, 401)

        right = await other.post(
            f"{self.base}/api/login",
            json={"username": "alice", "password": "alice-pw"},
        )
        self.assertEqual(right.status, 200)
        self.assertEqual((await right.json())["username"], "alice")

    async def test_cookie_is_long_lived_and_session_survives_restart(self) -> None:
        session = await self._session()
        response = await self._register(session, "alice", "alice-pw")
        set_cookie = response.headers.get("Set-Cookie", "")
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn(f"Max-Age={COOKIE_MAX_AGE}", set_cookie)
        self.assertIn("Path=/", set_cookie)
        cookie_value = response.cookies[COOKIE_NAME].value

        raw_db = (self.data_dir / "shell.db").read_bytes()
        self.assertNotIn(b"alice-pw", raw_db)

        assert self.shell_server is not None
        await self.shell_server.close()
        self.shell_server = None
        await self._start_shell()

        response = await session.get(
            f"{self.base}/api/me",
            headers={"Cookie": f"{COOKIE_NAME}={cookie_value}"},
        )
        self.assertEqual(response.status, 200)
        self.assertEqual((await response.json())["username"], "alice")

    async def test_unauthorized_and_logout(self) -> None:
        anonymous = await self._session()
        self.assertEqual((await anonymous.get(f"{self.base}/api/me")).status, 401)
        self.assertEqual((await anonymous.get(f"{self.base}/api/chats")).status, 401)

        session = await self._session()
        response = await self._register(session, "alice", "alice-pw")
        cookie_value = response.cookies[COOKIE_NAME].value
        self.assertEqual((await session.get(f"{self.base}/api/chats")).status, 200)

        self.assertEqual((await session.post(f"{self.base}/api/logout")).status, 200)
        # Even if an old cookie is replayed, the server-side session is gone.
        response = await session.get(
            f"{self.base}/api/me",
            headers={"Cookie": f"{COOKIE_NAME}={cookie_value}"},
        )
        self.assertEqual(response.status, 401)

    async def test_static_page_is_served_without_greeting_decor(self) -> None:
        session = await self._session()
        response = await session.get(f"{self.base}/")
        self.assertEqual(response.status, 200)
        html = await response.text()
        self.assertIn("OwuMobile", html)
        self.assertIn("default-src 'self'", response.headers.get("Content-Security-Policy", ""))
        self.assertNotIn("点赞", html)
        self.assertNotIn("点踩", html)


if __name__ == "__main__":
    unittest.main()