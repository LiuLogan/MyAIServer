"""Offline tests for the status self-check adapter, report and logs."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import aiohttp
from aiohttp.test_utils import TestServer

from owu_shell.app import create_app
from owu_shell.config import Config

from tests.fake_openwebui import FakeOpenWebUI


class StatusRouteTests(unittest.IsolatedAsyncioTestCase):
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

    async def test_status_returns_items_and_chinese_messages(self) -> None:
        await self.session.post(
            f"{self.base}/api/register", json={"username": "alice", "password": "alice-pw"}
        )
        response = await self.session.get(f"{self.base}/api/status")
        self.assertEqual(response.status, 200)
        body = await response.json()
        self.assertIn(body["overall"], ("ok", "warn", "error", "disabled"))
        ids = {item["id"] for item in body["items"]}
        self.assertIn("webui", ids)
        self.assertIn("shell", ids)
        for item in body["items"]:
            self.assertTrue(item["message"])
            self.assertTrue(item["impact"])
            self.assertTrue(item["fix"])
            self.assertTrue(item["verify"])

    async def test_report_and_logs(self) -> None:
        await self.session.post(
            f"{self.base}/api/register", json={"username": "alice", "password": "alice-pw"}
        )
        report = await self.session.get(f"{self.base}/api/status/report")
        self.assertEqual(report.status, 200)
        self.assertIn("整体状态", await report.text())

        logs = await self.session.get(f"{self.base}/api/status/logs/shell?lines=50")
        self.assertEqual(logs.status, 200)
        body = await logs.json()
        self.assertEqual(body["component"], "shell")
        self.assertIsInstance(body["lines"], list)

    async def test_unauthorized_is_401(self) -> None:
        anonymous = aiohttp.ClientSession()
        try:
            self.assertEqual((await anonymous.get(f"{self.base}/api/status")).status, 401)
        finally:
            await anonymous.close()


if __name__ == "__main__":
    unittest.main()
