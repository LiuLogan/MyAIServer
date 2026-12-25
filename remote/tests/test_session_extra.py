"""C3 extra session / limiter coverage.

Gaps left by ``test_cookies.py`` and ``test_ratelimit.py``:

- Idle activity refreshes ``last_seen_at`` but must not extend the absolute
  ``expires_at``; existing tests only sleep past one TTL without a second touch.
- An already-expired token must be rejected at the WebSocket handshake (existing
  401 WS test sends no cookie at all).
- Store-level TTL semantics with an injectable clock: touch semantics, idle
  expiry, absolute expiry, ``touch=False`` lookup.
- Limiter internals: sliding-window recovery after the window rolls past, and
  per-IP bucket isolation.
- Black-box: once a bucket is limited, even a correctly signed credential is
  still answered 429 inside the window.
"""

from __future__ import annotations

import asyncio
import shutil
import tempfile
import unittest

from aiohttp import WSServerHandshakeError

from harness import Harness, PUBLIC_ORIGIN, SELF
from c3_helpers import enroll_and_login
from owu_remote.store import Store
from owu_remote.ratelimit import FailureLimiter


class StoreSessionTtlTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="owu-c3-store-")
        self.now = 1000.0
        self.store = Store(self.tmp, clock=lambda: self.now)

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_touch_refreshes_last_seen_but_keeps_expires_at(self):
        self.store.create_session("tok", ttl=10)  # expires_at = 1010
        self.now = 1008.0
        sess = self.store.get_session("tok", idle=600)
        self.assertIsNotNone(sess)
        self.assertEqual(sess["last_seen_at"], 1008)
        self.assertEqual(sess["expires_at"], 1010)

    def test_idle_expiry_independent_of_absolute_ttl(self):
        self.store.create_session("tok", ttl=100)  # expires_at = 1100
        self.now = 1005.0
        self.assertIsNotNone(self.store.get_session("tok", idle=5))
        # Past idle gap (last_seen + idle = 1010) but before absolute expiry.
        self.now = 1011.0
        self.assertIsNone(self.store.get_session("tok", idle=5))

    def test_absolute_expiry_still_applies_after_touch(self):
        self.store.create_session("tok", ttl=10)
        self.now = 1008.0
        self.assertIsNotNone(self.store.get_session("tok", idle=600))
        self.now = 1011.0  # past expires_at = 1010, even with a generous idle
        self.assertIsNone(self.store.get_session("tok", idle=600))

    def test_touch_false_lookup_does_not_update_last_seen(self):
        self.store.create_session("tok", ttl=100)
        self.now = 1005.0
        sess = self.store.get_session("tok", idle=600, touch=False)
        self.assertIsNotNone(sess)
        self.assertEqual(sess["last_seen_at"], 1000)
        self.now = 1006.0
        sess = self.store.get_session("tok", idle=600, touch=False)
        self.assertEqual(sess["last_seen_at"], 1000)

    def test_unknown_token_is_none(self):
        self.assertIsNone(self.store.get_session("missing", idle=600))


class LimiterExtraTest(unittest.TestCase):
    def test_different_ip_buckets_are_isolated(self):
        now = 0.0
        limiter = FailureLimiter(2, 10, lambda: now)
        limiter.record("1.1.1.1")
        limiter.record("1.1.1.1")
        self.assertTrue(limiter.is_limited("1.1.1.1"))
        self.assertFalse(limiter.is_limited("2.2.2.2"))
        limiter.record("2.2.2.2")
        self.assertFalse(limiter.is_limited("2.2.2.2"))

    def test_bucket_recovers_after_window_rolls_past(self):
        now = 0.0
        limiter = FailureLimiter(2, 10, lambda: now)
        limiter.record("a")
        limiter.record("a")
        self.assertTrue(limiter.is_limited("a"))
        now = 11.0  # whole window has elapsed
        self.assertFalse(limiter.is_limited("a"))

    def test_old_events_pruned_but_recent_one_keeps_count(self):
        now = 0.0
        limiter = FailureLimiter(2, 10, lambda: now)
        limiter.record("a")
        limiter.record("a")
        now = 11.0
        limiter.record("a")  # one fresh event only
        self.assertFalse(limiter.is_limited("a"))


class SessionTtlBlackBoxTest(unittest.IsolatedAsyncioTestCase):
    async def test_idle_access_does_not_reset_absolute_ttl(self):
        harness = Harness(
            env_extra={
                "OWU_REMOTE_SESSION_TTL": "2",
                "OWU_REMOTE_SESSION_IDLE": "600",
            },
            upstream_port=0,
        )
        await harness.start()
        try:
            _, token = await enroll_and_login(harness)
            # Two authenticated touches inside the idle window.
            r = await harness.get("/echo", cookie=f"owu_remote_session={token}")
            self.assertEqual(r.status, 200)
            await asyncio.sleep(0.4)
            r = await harness.get("/echo", cookie=f"owu_remote_session={token}")
            self.assertEqual(r.status, 200)
            # Absolute TTL (2s from creation) must still elapse despite touches.
            await asyncio.sleep(1.8)
            r = await harness.get("/echo", cookie=f"owu_remote_session={token}")
            self.assertEqual(r.status, 401)
        finally:
            await harness.stop()

    async def test_expired_session_ws_handshake_401(self):
        harness = Harness(
            env_extra={"OWU_REMOTE_SESSION_TTL": "1"},
            upstream_port=0,
        )
        await harness.start()
        try:
            _, token = await enroll_and_login(harness)
            await asyncio.sleep(1.2)
            with self.assertRaises(WSServerHandshakeError) as ctx:
                await harness.ws_connect("/ws", cookie=f"owu_remote_session={token}")
            self.assertEqual(ctx.exception.status, 401)
        finally:
            await harness.stop()


class RatelimitBlackBoxTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.harness = Harness(
            env_extra={
                "OWU_REMOTE_MAX_FAILURES": "3",
                "OWU_REMOTE_FAILURE_WINDOW": "300",
            },
            upstream_port=0,
        )
        await self.harness.start()
        self.va, _ = await enroll_and_login(self.harness)

    async def asyncTearDown(self):
        await self.harness.stop()

    async def test_valid_credential_still_rejected_429_in_limited_window(self):
        for _ in range(3):
            r = await self.harness.post(
                f"{SELF}/auth/verify",
                {"flow": "bogus-flow", "credential": {"id": "x", "rawId": "x"}},
                origin=PUBLIC_ORIGIN,
            )
            self.assertEqual(r.status, 401)

        # A fresh challenge still issues, but the verify is gated by the limiter
        # before credential validation, so a correct assertion still gets 429.
        opts = await self.harness.post(f"{SELF}/auth/options", {"next": "/"})
        self.assertEqual(opts.status, 200)
        data = await opts.json()
        assertion = self.va.authenticate(data["options"])
        v = await self.harness.post(
            f"{SELF}/auth/verify",
            {"flow": data["flow"], "credential": assertion, "next": "/"},
        )
        self.assertEqual(v.status, 429)


if __name__ == "__main__":
    unittest.main()
