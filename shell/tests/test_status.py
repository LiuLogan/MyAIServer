"""Offline tests for the status self-check adapter, report and logs."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
from aiohttp.test_utils import TestServer

from owu_shell.app import create_app
from owu_shell.config import Config

from tests.fake_openwebui import FakeOpenWebUI


def _full_status_payload() -> dict:
    checked_at = "2026-12-26T00:00:00+00:00"
    return {
        "overall": "warn",
        "summary": "1 项待授权/待配置",
        "checked_at": checked_at,
        "refresh_seconds": 30,
        "items": [
            {
                "id": "webui",
                "name": "Open WebUI",
                "status": "ok",
                "message": "Open WebUI 容器健康",
                "impact": "暂无直接影响。",
                "fix": "无需处理。",
                "verify": "重新体检本项保持绿色。",
                "log_file": "logs/webui.log",
                "checked_at": checked_at,
                "details": {"version": "test"},
            },
            {
                "id": "shell",
                "name": "薄壳服务",
                "status": "ok",
                "message": "薄壳服务正在监听本机端口",
                "impact": "暂无直接影响。",
                "fix": "无需处理。",
                "verify": "重新体检本项保持绿色。",
                "log_file": "logs/shell.log",
                "checked_at": checked_at,
                "details": {},
            },
        ],
    }


class StatusRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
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

    async def test_owner_gets_full_status_check_report_and_logs(self) -> None:
        self.assertEqual(await self._register(self.session, "alice"), 201)
        await self._start_shell("alice")
        payload = _full_status_payload()
        with (
            patch(
                "owu_shell.app.status_adapter.collect_status",
                new_callable=AsyncMock,
                return_value=payload,
            ) as collect,
            patch(
                "owu_shell.app.status_adapter.build_report",
                new_callable=MagicMock,
                return_value="整体状态：待授权",
            ) as build_report,
            patch(
                "owu_shell.app.status_adapter.component_logs",
                new_callable=MagicMock,
                return_value={"component": "shell", "lines": ["line-1"]},
            ) as component_logs,
        ):
            response = await self.session.get(f"{self.base}/api/status")
            self.assertEqual(response.status, 200)
            body = await response.json()
            self.assertEqual(body["scope"], "owner")
            self.assertIn(body["overall"], ("ok", "warn", "error", "disabled"))
            ids = {item["id"] for item in body["items"]}
            self.assertIn("webui", ids)
            self.assertIn("shell", ids)
            for item in body["items"]:
                self.assertTrue(item["message"])
                self.assertTrue(item["impact"])
                self.assertTrue(item["fix"])
                self.assertTrue(item["verify"])
            self.assertEqual(collect.await_count, 1)
            self.assertIs(collect.await_args.kwargs.get("force"), False)

            checked = await self.session.post(f"{self.base}/api/status/check")
            self.assertEqual(checked.status, 200)
            self.assertEqual(collect.await_count, 2)
            self.assertIs(collect.await_args.kwargs.get("force"), True)

            report = await self.session.get(f"{self.base}/api/status/report")
            self.assertEqual(report.status, 200)
            self.assertIn("整体状态", await report.text())
            build_report.assert_called_once_with(payload)

            logs = await self.session.get(f"{self.base}/api/status/logs/shell?lines=50")
            self.assertEqual(logs.status, 200)
            log_body = await logs.json()
            self.assertEqual(log_body["component"], "shell")
            self.assertEqual(log_body["lines"], ["line-1"])
            component_logs.assert_called_once()
            self.assertEqual(component_logs.call_args.args[0], "shell")
            self.assertEqual(component_logs.call_args.args[1], 50)

    async def test_non_owner_gets_sanitized_basic_status_without_collector(self) -> None:
        self.assertEqual(await self._register(self.session, "alice"), 201)
        bob = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
        try:
            self.assertEqual(await self._register(bob, "bob"), 201)
            await self._start_shell("alice")
            with patch(
                "owu_shell.app.status_adapter.collect_status", new_callable=AsyncMock
            ) as collect:
                response = await bob.get(f"{self.base}/api/status")
                self.assertEqual(response.status, 200)
                body = await response.json()
                collect.assert_not_awaited()
            self.assertEqual(body["scope"], "basic")
            self.assertTrue(body["summary"])
            self.assertTrue(body["items"])
            safe_keys = {"id", "name", "status", "message", "checked_at"}
            for item in body["items"]:
                self.assertTrue(set(item).issubset(safe_keys))
                self.assertTrue(item["message"])
            serialized = json.dumps(body, ensure_ascii=False).lower()
            for forbidden in (
                "wsl",
                "docker",
                "secret",
                "admin",
                "127.0.0.1",
                "18080",
                "18081",
                "/opt",
                "password",
                "密码",
            ):
                self.assertNotIn(forbidden, serialized)
        finally:
            await bob.close()

    async def test_non_owner_privileged_routes_403_without_upstream(self) -> None:
        self.assertEqual(await self._register(self.session, "alice"), 201)
        bob = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
        try:
            self.assertEqual(await self._register(bob, "bob"), 201)
            await self._start_shell("alice")
            with (
                patch(
                    "owu_shell.app.status_adapter.collect_status", new_callable=AsyncMock
                ) as collect,
                patch("owu_shell.app.status_adapter.build_report") as build_report,
                patch("owu_shell.app.status_adapter.component_logs") as component_logs,
            ):
                for method, path, kwargs in (
                    ("post", "/api/status/check", {}),
                    ("get", "/api/status/report", {}),
                    ("get", "/api/status/logs/shell?lines=50", {}),
                ):
                    response = await getattr(bob, method)(f"{self.base}{path}", **kwargs)
                    self.assertEqual(response.status, 403, path)
                    payload = await response.json()
                    self.assertIn("机主", payload["error"])
                collect.assert_not_awaited()
                build_report.assert_not_called()
                component_logs.assert_not_called()
        finally:
            await bob.close()

    async def test_missing_owner_config_denies_privileged_routes(self) -> None:
        self.assertEqual(await self._register(self.session, "alice"), 201)
        with (
            patch(
                "owu_shell.app.status_adapter.collect_status", new_callable=AsyncMock
            ) as collect,
            patch("owu_shell.app.status_adapter.build_report") as build_report,
            patch("owu_shell.app.status_adapter.component_logs") as component_logs,
        ):
            status_response = await self.session.get(f"{self.base}/api/status")
            self.assertEqual(status_response.status, 200)
            body = await status_response.json()
            self.assertEqual(body["scope"], "basic")
            for path in ("/api/status/check", "/api/status/report", "/api/status/logs/shell"):
                method = "post" if path.endswith("/check") else "get"
                response = await getattr(self.session, method)(f"{self.base}{path}")
                self.assertEqual(response.status, 403, path)
            collect.assert_not_awaited()
            build_report.assert_not_called()
            component_logs.assert_not_called()

    async def test_invalid_owner_config_denies_privileged_routes(self) -> None:
        self.assertEqual(await self._register(self.session, "alice"), 201)
        await self._start_shell("ghost")
        with (
            patch(
                "owu_shell.app.status_adapter.collect_status", new_callable=AsyncMock
            ) as collect,
            patch("owu_shell.app.status_adapter.build_report") as build_report,
            patch("owu_shell.app.status_adapter.component_logs") as component_logs,
        ):
            status_response = await self.session.get(f"{self.base}/api/status")
            self.assertEqual(status_response.status, 200)
            self.assertEqual((await status_response.json())["scope"], "basic")
            for path in ("/api/status/check", "/api/status/report", "/api/status/logs/shell"):
                method = "post" if path.endswith("/check") else "get"
                response = await getattr(self.session, method)(f"{self.base}{path}")
                self.assertEqual(response.status, 403, path)
            collect.assert_not_awaited()
            build_report.assert_not_called()
            component_logs.assert_not_called()

    async def test_anonymous_status_routes_are_401(self) -> None:
        anonymous = aiohttp.ClientSession()
        try:
            with (
                patch(
                    "owu_shell.app.status_adapter.collect_status", new_callable=AsyncMock
                ) as collect,
                patch("owu_shell.app.status_adapter.build_report") as build_report,
                patch("owu_shell.app.status_adapter.component_logs") as component_logs,
            ):
                self.assertEqual(
                    (await anonymous.get(f"{self.base}/api/status")).status, 401
                )
                self.assertEqual(
                    (await anonymous.post(f"{self.base}/api/status/check")).status, 401
                )
                self.assertEqual(
                    (await anonymous.get(f"{self.base}/api/status/report")).status, 401
                )
                self.assertEqual(
                    (await anonymous.get(f"{self.base}/api/status/logs/shell")).status, 401
                )
                collect.assert_not_awaited()
                build_report.assert_not_called()
                component_logs.assert_not_called()
        finally:
            await anonymous.close()


if __name__ == "__main__":
    unittest.main()