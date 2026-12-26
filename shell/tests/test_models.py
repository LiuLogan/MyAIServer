"""Offline tests for the /api/models route and reasoning-level merging."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

import aiohttp
from aiohttp.test_utils import TestServer

from owu_shell.app import COOKIE_NAME, create_app
from owu_shell.config import Config

from tests.fake_openwebui import FakeOpenWebUI


class ModelsRouteTests(unittest.IsolatedAsyncioTestCase):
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

    async def test_models_merge_levels_and_strip_prefix(self) -> None:
        await self._register("alice", "alice-pw")
        response = await self.session.get(f"{self.base}/api/models")
        self.assertEqual(response.status, 200)
        payload = await response.json()
        models = {m["id"]: m for m in payload["models"]}
        self.assertEqual(set(models), {"gpt-5.6-luna", "gpt-6.3-astra"})

        luna = models["gpt-5.6-luna"]
        self.assertEqual(luna["display_name"], "GPT-5.6-Luna")
        self.assertEqual(luna["reasoning_levels"], ["low", "medium"])
        self.assertEqual(luna["default_reasoning_level"], "low")

        astra = models["gpt-6.3-astra"]
        self.assertEqual(astra["display_name"], "GPT-6.3-Astra")
        self.assertEqual(astra["reasoning_levels"], ["low", "medium", "high", "xhigh", "max"])
        self.assertEqual(payload["default_model"], "gpt-5.6-luna")

    async def test_models_require_login(self) -> None:
        anonymous = aiohttp.ClientSession()
        try:
            response = await anonymous.get(f"{self.base}/api/models")
            self.assertEqual(response.status, 401)
        finally:
            await anonymous.close()


if __name__ == "__main__":
    unittest.main()
