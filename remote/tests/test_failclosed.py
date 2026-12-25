"""Fail-closed mode: no public origin configured -> healthz reports configured=false,
every other endpoint and every proxy path returns 503.
"""

from __future__ import annotations

import unittest

from harness import Harness, SELF


class FailClosedTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.up = None
        self.harness = Harness(
            env_extra={"OWU_REMOTE_PUBLIC_ORIGIN": ""}, upstream_port=0
        )
        await self.harness.start()

    async def asyncTearDown(self):
        await self.harness.stop()

    async def test_healthz_reports_not_configured(self):
        r = await self.harness.get(f"{SELF}/healthz", origin=None)
        self.assertEqual(r.status, 200)
        body = await r.json()
        self.assertTrue(body["ok"])
        self.assertFalse(body["configured"])

    async def test_login_page_503(self):
        r = await self.harness.get(f"{SELF}/login")
        self.assertEqual(r.status, 503)

    async def test_auth_options_503(self):
        r = await self.harness.post(f"{SELF}/auth/options", {})
        self.assertEqual(r.status, 503)

    async def test_auth_verify_503(self):
        r = await self.harness.post(f"{SELF}/auth/verify", {})
        self.assertEqual(r.status, 503)

    async def test_enroll_options_503(self):
        r = await self.harness.post(f"{SELF}/enroll/options", {})
        self.assertEqual(r.status, 503)

    async def test_proxy_path_503(self):
        r = await self.harness.get("/api/v1/models", headers={"Accept": "application/json"})
        self.assertEqual(r.status, 503)

    async def test_forbidden_path_still_blocked_before_503(self):
        # Policy must be evaluated before the configured guard: banned paths
        # answer 400/404 even in fail-closed mode.
        r = await self.harness.get("/admin", headers={"Accept": "application/json"})
        self.assertIn(r.status, (400, 404))


if __name__ == "__main__":
    unittest.main()
