"""Offline tests for Codex targets and fail-closed session block."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import aiohttp
from aiohttp.test_utils import TestServer

from owu_shell.app import create_app
from owu_shell.config import Config

from tests.fake_openwebui import FakeOpenWebUI


def _targets_payload() -> dict:
    return {
        "default_target": "local",
        "targets": [
            {
                "id": "local",
                "label": "本地电脑",
                "online": False,
                "configured": True,
                "codex_logged_in": False,
                "machine": "owu-terminal",
                "detail": "Open Terminal 暂不可达",
            },
            {
                "id": "cloud",
                "label": "云电脑",
                "online": False,
                "configured": False,
                "codex_logged_in": False,
                "machine": None,
                "detail": "未部署云电脑节点",
            },
        ],
    }


CODEX_ROUTES = (
    ("get", "/api/codex/targets", None),
    ("get", "/api/codex/sessions", None),
    ("post", "/api/codex/sessions", {"target": "local", "prompt": "x"}),
    ("get", "/api/codex/sessions/sess-1", None),
    ("post", "/api/codex/sessions/sess-1/messages", {"content": "x"}),
    ("post", "/api/codex/sessions/sess-1/stop", None),
)


class CodexRouteTests(unittest.IsolatedAsyncioTestCase):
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

    async def _assert_all_denied(
        self, session: aiohttp.ClientSession, expected_status: int, build_targets: AsyncMock
    ) -> None:
        for method, path, body in CODEX_ROUTES:
            kwargs = {"json": body} if body is not None else {}
            response = await getattr(session, method)(f"{self.base}{path}", **kwargs)
            self.assertEqual(response.status, expected_status, path)
            if expected_status == 403:
                payload = await response.json()
                self.assertIn("机主", payload["error"])
        build_targets.assert_not_awaited()

    async def test_owner_targets_report_local_offline_and_cloud_disabled(self) -> None:
        self.assertEqual(await self._register(self.session, "alice"), 201)
        await self._start_shell("alice")
        with patch(
            "owu_shell.codex._probe_machine",
            new_callable=AsyncMock,
            return_value=(False, "Open Terminal 暂不可达（未发布端口或离线）", False),
        ):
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

    async def test_owner_sessions_fail_closed_with_503(self) -> None:
        self.assertEqual(await self._register(self.session, "alice"), 201)
        await self._start_shell("alice")
        with patch(
            "owu_shell.codex.build_targets",
            new_callable=AsyncMock,
            return_value=_targets_payload(),
        ):
            for method, path, body in CODEX_ROUTES[1:]:
                kwargs = {"json": body} if body is not None else {}
                response = await getattr(self.session, method)(f"{self.base}{path}", **kwargs)
                self.assertEqual(response.status, 503, path)

    async def test_non_owner_denied_all_codex_routes_without_upstream(self) -> None:
        self.assertEqual(await self._register(self.session, "alice"), 201)
        bob = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
        try:
            self.assertEqual(await self._register(bob, "bob"), 201)
            await self._start_shell("alice")
            with patch(
                "owu_shell.codex.build_targets", new_callable=AsyncMock
            ) as build_targets:
                await self._assert_all_denied(bob, 403, build_targets)
        finally:
            await bob.close()

    async def test_missing_owner_config_denies_codex_routes(self) -> None:
        self.assertEqual(await self._register(self.session, "alice"), 201)
        with patch(
            "owu_shell.codex.build_targets", new_callable=AsyncMock
        ) as build_targets:
            await self._assert_all_denied(self.session, 403, build_targets)

    async def test_invalid_owner_config_denies_codex_routes(self) -> None:
        self.assertEqual(await self._register(self.session, "alice"), 201)
        await self._start_shell("ghost")
        with patch(
            "owu_shell.codex.build_targets", new_callable=AsyncMock
        ) as build_targets:
            await self._assert_all_denied(self.session, 403, build_targets)

    async def test_anonymous_codex_routes_are_401(self) -> None:
        anonymous = aiohttp.ClientSession()
        try:
            with patch(
                "owu_shell.codex.build_targets", new_callable=AsyncMock
            ) as build_targets:
                await self._assert_all_denied(anonymous, 401, build_targets)
        finally:
            await anonymous.close()


if __name__ == "__main__":
    unittest.main()