"""Offline tests for the read-only quota endpoint: owner-only 403 and degrade."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import aiohttp
from aiohttp.test_utils import TestServer

from owu_shell.app import create_app
from owu_shell.config import Config
from owu_shell.quota import fetch_quota

from tests.fake_openwebui import FakeOpenWebUI


class QuotaRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.auth_path = Path(self.tmp.name) / "no-auth.json"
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
            codex_auth_path=self.auth_path,
            quota_url="https://example.invalid/usage",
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

    async def test_owner_sees_degraded_quota_and_non_owner_is_403(self) -> None:
        await self.session.post(
            f"{self.base}/api/register", json={"username": "alice", "password": "alice-pw"}
        )
        owner = await self.session.get(f"{self.base}/api/quota")
        self.assertEqual(owner.status, 200)
        body = await owner.json()
        self.assertFalse(body["ok"])
        self.assertIsNotNone(body["error"])

        bob = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
        try:
            await bob.post(
                f"{self.base}/api/register", json={"username": "bob", "password": "bob-pw"}
            )
            forbidden = await bob.get(f"{self.base}/api/quota")
            self.assertEqual(forbidden.status, 403)
            payload = await forbidden.json()
            self.assertIn("机主", payload["error"])
        finally:
            await bob.close()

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
