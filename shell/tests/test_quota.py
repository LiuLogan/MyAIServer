"""Offline tests for the read-only quota endpoint: owner-only 403 and degrade."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import aiohttp
from aiohttp.test_utils import TestServer

from owu_shell.app import create_app
from owu_shell.config import Config
from owu_shell.quota import fetch_quota
from owu_shell.store import Store, normalize_username

from tests.fake_openwebui import FakeOpenWebUI


class ResolveOwnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _insert(self, user_id: str, username: str) -> None:
        norm = normalize_username(username)
        self.store.insert_user(
            user_id=user_id,
            username=username,
            username_norm=norm,
            password_salt="00",
            password_hash="00",
            upstream_user_id=f"up-{user_id}",
            upstream_email=f"{user_id}@example.invalid",
        )

    def test_unconfigured_never_falls_back_to_earliest_user(self) -> None:
        self._insert("u1", "Alice")
        self._insert("u2", "bob")
        self.assertIsNone(self.store.resolve_owner_username(None))
        self.assertIsNone(self.store.resolve_owner_username(""))
        self.assertIsNone(self.store.resolve_owner_username("   "))

    def test_configured_existing_user_is_returned_canonically(self) -> None:
        self._insert("u1", "Alice")
        self.assertEqual(self.store.resolve_owner_username("alice"), "Alice")
        self.assertEqual(self.store.resolve_owner_username("  ALICE  "), "Alice")

    def test_configured_missing_user_returns_none(self) -> None:
        self._insert("u1", "Alice")
        self.assertIsNone(self.store.resolve_owner_username("ghost"))


class QuotaRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.auth_path = self.data_dir / "no-auth.json"
        self.fake = FakeOpenWebUI()
        self.fake_server = TestServer(self.fake.make_app())
        await self.fake_server.start_server()
        self.shell_server = None
        await self._start_shell(None)
        self.session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))

    async def asyncTearDown(self) -> None:
        await self.session.close()
        if self.shell_server is not None:
            await self.shell_server.close()
        await self.fake_server.close()
        self.tmp.cleanup()

    async def _start_shell(self, owner_username: str | None) -> None:
        if self.shell_server is not None:
            await self.shell_server.close()
        self.cfg = Config(
            upstream=str(self.fake_server.make_url("")).rstrip("/"),
            listen_host="127.0.0.1",
            listen_port=0,
            data_dir=self.data_dir,
            admin_email=self.fake.admin_email,
            admin_password=self.fake.admin_password,
            cookie_secure=False,
            owner_username=owner_username,
            codex_auth_path=self.auth_path,
            quota_url="https://example.invalid/usage",
        )
        self.shell_server = TestServer(create_app(self.cfg))
        await self.shell_server.start_server()
        self.base = str(self.shell_server.make_url("")).rstrip("/")

    async def _register(self, session: aiohttp.ClientSession, username: str) -> int:
        response = await session.post(
            f"{self.base}/api/register",
            json={"username": username, "password": f"{username}-pw"},
        )
        return response.status

    async def test_owner_visible_only_after_explicit_existing_config(self) -> None:
        self.assertEqual(await self._register(self.session, "alice"), 201)
        # 配置缺失时，最早注册用户也不能获得机主专属操作。
        self.assertEqual((await self.session.get(f"{self.base}/api/quota")).status, 403)

        bob = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
        try:
            self.assertEqual(await self._register(bob, "bob"), 201)
            await self._start_shell("alice")

            owner = await self.session.get(f"{self.base}/api/quota")
            self.assertEqual(owner.status, 200)
            body = await owner.json()
            self.assertFalse(body["ok"])
            self.assertIsNotNone(body["error"])

            forbidden = await bob.get(f"{self.base}/api/quota")
            self.assertEqual(forbidden.status, 403)
            payload = await forbidden.json()
            self.assertIn("机主", payload["error"])
        finally:
            await bob.close()

    async def test_invalid_config_denies_all_and_never_calls_quota(self) -> None:
        self.assertEqual(await self._register(self.session, "alice"), 201)
        await self._start_shell("ghost")
        with patch("owu_shell.app.quota.fetch_quota", new_callable=AsyncMock) as fetch:
            response = await self.session.get(f"{self.base}/api/quota")
            self.assertEqual(response.status, 403)
            self.assertIn("机主", (await response.json())["error"])
            fetch.assert_not_awaited()

    async def test_denied_quota_does_not_read_local_credentials(self) -> None:
        self.assertEqual(await self._register(self.session, "alice"), 201)
        bob = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
        try:
            self.assertEqual(await self._register(bob, "bob"), 201)
            await self._start_shell("alice")
            with patch("owu_shell.app.quota.fetch_quota", new_callable=AsyncMock) as fetch:
                self.assertEqual((await bob.get(f"{self.base}/api/quota")).status, 403)
                anonymous = aiohttp.ClientSession()
                try:
                    self.assertEqual((await anonymous.get(f"{self.base}/api/quota")).status, 401)
                finally:
                    await anonymous.close()
                fetch.assert_not_awaited()
        finally:
            await bob.close()

    async def test_configured_owner_name_cannot_be_claimed_by_new_registration(self) -> None:
        # 机主账号尚未创建时配置了预留用户名，新注册者不能靠抢注该名字拿到机主权限。
        await self._start_shell("alice")
        response = await self.session.post(
            f"{self.base}/api/register",
            json={"username": "alice", "password": "alice-pw"},
        )
        self.assertEqual(response.status, 403)
        payload = await response.json()
        self.assertIn("机主", payload["error"])
        self.assertEqual(self.fake.add_user_calls, 0)

        self.assertEqual(await self._register(self.session, "bob"), 201)
        self.assertEqual((await self.session.get(f"{self.base}/api/quota")).status, 403)

    async def test_fetch_quota_missing_auth_file_degrades_without_network(self) -> None:
        result = await fetch_quota(self.auth_path, "https://example.invalid/usage")
        self.assertFalse(result["ok"])
        self.assertIn("access_token", result["error"])

    async def test_unauthorized_is_401(self) -> None:
        anonymous = aiohttp.ClientSession()
        try:
            self.assertEqual((await anonymous.get(f"{self.base}/api/quota")).status, 401)
        finally:
            await anonymous.close()


if __name__ == "__main__":
    unittest.main()