"""Failure limiter: after N failed login attempts the next answer is 429."""

from __future__ import annotations

import unittest

from harness import Harness, PUBLIC_ORIGIN, SELF


class RateLimitTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.harness = Harness(
            env_extra={"OWU_REMOTE_MAX_FAILURES": "3", "OWU_REMOTE_FAILURE_WINDOW": "300"},
            upstream_port=0,
        )
        await self.harness.start()

    async def asyncTearDown(self):
        await self.harness.stop()

    async def test_auth_verify_threshold_429(self):
        statuses = []
        for _ in range(4):
            r = await self.harness.post(
                f"{SELF}/auth/verify",
                {"flow": "bogus-flow", "credential": {"id": "x", "rawId": "x"}},
                origin=PUBLIC_ORIGIN,
            )
            statuses.append(r.status)
        self.assertEqual(statuses[:3], [401, 401, 401])
        self.assertEqual(statuses[3], 429)


if __name__ == "__main__":
    unittest.main()
