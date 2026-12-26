"""Offline tests for Codex targets and fail-closed session block."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import aiohttp
from aiohttp.test_utils import TestServer

from owu_shell.app import create_app
from owu_shell.config import Config

from tests.fake_openwebui import FakeOpenWebUI


class CodexRouteTests(unittest.IsolatedAsyncioTestCase):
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

    async def test_targets_report_local_offline_and_cloud_disabled(self) -> None:
        await self.session.post(
            f"{self.base}/api/register", json={"username": "alice", "password": "alice-pw"}
        )
        response = await self.session.get(f"{self.base}/api/codex/targets")
        self.assertEqual(response.status, 200)
        body = await response.json()
        by_id = {t["id"]: t for t in body["targets"]}
        local = by_id["local"]
        self.assertTrue(local["configured"])
        self.assertFalse(local["online"])
        self.assertFalse(local["codex_logged_in"])
        cloud = by_id["cloud"]
        self.assertFalse(cloud["configured"])
        self.assertFalse(cloud["online"])

    async def test_sessions_fail_closed_with_503(self) -> None:
        await self.session.post(
            f"{self.base}/api/register", json={"username": "alice", "password": "alice-pw"}
        )
        for path, method in (
            ("/api/codex/sessions", "get"),
            ("/api/codex/sessions", "post"),
            ("/api/codex/sessions/sess-1", "get"),
            ("/api/codex/sessions/sess-1/messages", "post"),
            ("/api/codex/sessions/sess-1/stop", "post"),
        ):
            request = getattr(self.session, method)
            response = await request(f"{self.base}{path}", json={"content": "x"} if method == "post" else None)
            self.assertEqual(response.status, 503, path)

    async def test_unauthorized_targets_is_401(self) -> None:
        anonymous = aiohttp.ClientSession()
        try:
            self.assertEqual((await anonymous.get(f"{self.base}/api/codex/targets")).status, 401)
        finally:
            await anonymous.close()


if __name__ == "__main__":
    unittest.main()
