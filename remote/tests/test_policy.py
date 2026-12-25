"""Path policy: banned routes and traversal/encoding bypasses answer 400/404,
both anonymous and after authentication. Allowed routes still require a session.
"""

from __future__ import annotations

import unittest
from yarl import URL

from harness import Harness, PUBLIC_ORIGIN
from va import VirtualAuthenticator

FORBIDDEN = [
    "/siwc",
    "/siwc/",
    "/api/v1/siwc",
    "/api/siwc",
    "/auth/callback",
    "/admin",
    "/admin/",
    "/api/v1/functions",
    "/s",
    "/s/abc",
    "/api/v1/shares",
    "/terminal",
    "/terminals",
    "/ws/terminal",
    "/ws/terminals",
    "/openai/config",
    "/openai/verify",
    "/ollama",
    "/api/v1/auths/admin",
    "/api/v1/terminals/config",
    "/api/v1/configs",
    "/api/v1/configs/machines",
    "/api/v1/auths/signup",
    "/api/v1/chats/share",
    "/api/v1/chats/abc/share",
    "/API/V1/CONFIGS/machines",
]

BYPASS = [
    "//admin",
    "/./admin",
    "/foo/../admin",
    "/%61dmin",
    "/admin%2f..",
    "/api/v1/configs%2fmachines",
    "/x/%2e%2e/admin",
    "/admin%5c..",
]

ALLOWED = ["/api/v1/chats/abc", "/api/v1/models"]


class PolicyTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.harness = Harness(upstream_port=0)
        await self.harness.start()

    async def asyncTearDown(self):
        await self.harness.stop()

    async def _raw_get(self, path: str):
        base = self.harness.client.make_url("/")
        url = URL(f"{base.scheme}://{base.host}:{base.port}{path}")
        return await self.harness.client.session.get(url, headers={"Accept": "application/json"})

    async def _expect_blocked(self, paths: list[str]) -> None:
        for path in paths:
            r = await self._raw_get(path)
            self.assertIn(
                r.status, (400, 404), f"{path} -> {r.status} (body={(await r.text())[:80]!r})"
            )

    async def test_forbidden_anonymous(self):
        await self._expect_blocked(FORBIDDEN)

    async def test_bypass_anonymous(self):
        await self._expect_blocked(BYPASS)

    async def test_forbidden_authenticated(self):
        va = VirtualAuthenticator(rp_id=self.harness.cfg.rp_id, origin=PUBLIC_ORIGIN)
        r, _ = await self.harness.enroll(va)
        self.assertEqual(r.status, 200, "setup enrollment failed")
        await self._expect_blocked(FORBIDDEN)
        await self._expect_blocked(BYPASS)

    async def test_allowed_routes_require_session(self):
        for path in ALLOWED:
            r = await self._raw_get(path)
            self.assertEqual(r.status, 401, f"{path} -> {r.status}")


if __name__ == "__main__":
    unittest.main()
