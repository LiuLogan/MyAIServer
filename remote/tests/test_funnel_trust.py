"""Funnel / proxy trust and request-validation gaps (offline black-box).

Scope: these tests drive the gateway through an aiohttp TestServer on an
ephemeral port against a recording mock upstream. They do not touch
production state, real network, deployment ports or system services.

Coverage focus (gaps not already exercised by test_proxy/test_ws/test_flow/
test_cookies/test_no_session/test_failclosed/test_policy and the gateway
unit suite):

* ``trust_proxy=false``: inbound XFF / X-Real-IP are ignored; the upstream and
  the failure-limiter bucket both see the direct loopback peer.
* ``trust_proxy=true``: a multi-hop XFF uses only the right-most hop; empty
  segments, blanks, a lone comma, invalid literals, zone ids, a missing header
  and duplicated XFF headers all fall back to the direct peer; the inbound
  X-Real-IP header is not propagated.
* Host / Origin validation: wrong Host and wrong/missing Origin are rejected
  on proxy GET, own-endpoint POST and WS handshakes; Funnel-style forwarded
  headers do not relax those checks.
* Cookie isolation: reserved gateway cookie names never reach the upstream and
  upstream Set-Cookie cannot clobber an active gateway session.
* WS: upstream handshake sees gateway-computed Host / proto / forwarded headers,
  and a forged inbound XFF does not reach the upstream.
"""

from __future__ import annotations

import json
import unittest

from aiohttp import WSServerHandshakeError
from aiohttp.test_utils import TestServer
from multidict import CIMultiDict

from harness import Harness, PUBLIC_ORIGIN, PUBLIC_HOST, EVIL_ORIGIN, SELF
from funnel_test_helpers import (
    make_recording_upstream,
    header,
    cookie_pairs,
    set_cookie_names,
)

EVIL_HOST = "evil.example"
PEER = "127.0.0.1"


class _FunnelBase(unittest.IsolatedAsyncioTestCase):
    """Recording-upstream harness with configurable trust_proxy / limiter."""

    trust_proxy: bool = False
    max_failures: int | None = None

    async def asyncSetUp(self):
        up_app, self.recorder = make_recording_upstream()
        self.upstream = TestServer(up_app)
        await self.upstream.start_server()
        extra: dict[str, str] = {
            "OWU_REMOTE_TRUST_PROXY": "1" if self.trust_proxy else "0",
        }
        if self.max_failures is not None:
            extra["OWU_REMOTE_MAX_FAILURES"] = str(self.max_failures)
            extra["OWU_REMOTE_FAILURE_WINDOW"] = "300"
        self.harness = Harness(env_extra=extra, upstream_port=self.upstream.port)
        await self.harness.start()

    async def asyncTearDown(self):
        await self.harness.stop()
        await self.upstream.close()

    async def _enroll_login(self) -> str:
        """Run enroll -> login ceremony; return the gateway session token."""
        from va import VirtualAuthenticator

        va = VirtualAuthenticator(rp_id=self.harness.cfg.rp_id, origin=PUBLIC_ORIGIN)
        token = self.harness.new_enroll_token()
        r = await self.harness.post(
            f"{SELF}/enroll/options", {"token": token, "label": "x"}
        )
        self.assertEqual(r.status, 200)
        data = await r.json()
        cred = va.register(data["options"])
        ev = await self.harness.post(
            f"{SELF}/enroll/verify",
            {
                "flow": data["flow"],
                "credential": cred,
                "token": token,
                "label": "x",
            },
        )
        self.assertEqual(ev.status, 200)
        r, _ = await self.harness.login(va)
        self.assertEqual(r.status, 200)
        return Harness.session_token(r)

    async def _post_failure(self, *, xff: str | None = None,
                            x_real_ip: str | None = None) -> int:
        headers: dict[str, str] = {}
        if xff is not None:
            headers["X-Forwarded-For"] = xff
        if x_real_ip is not None:
            headers["X-Real-IP"] = x_real_ip
        r = await self.harness.post(
            f"{SELF}/auth/verify",
            {"flow": "bogus-flow", "credential": {"id": "x", "rawId": "x"}},
            headers=headers,
        )
        return r.status


class TrustProxyFalseTest(_FunnelBase):
    """Default: do not trust any inbound forwarding header."""

    trust_proxy = False
    max_failures = 3

    async def test_forged_xff_and_xreal_ip_ignored_to_upstream(self):
        token = await self._enroll_login()
        r = await self.harness.get(
            "/echo",
            cookie=f"owu_remote_session={token}",
            headers={
                "X-Forwarded-For": "203.0.113.9",
                "X-Real-IP": "203.0.113.9",
            },
        )
        self.assertEqual(r.status, 200)
        h = (await r.json())["headers"]
        self.assertEqual(header(h, "X-Forwarded-For"), PEER)
        self.assertEqual(header(h, "X-Real-IP"), PEER)
        self.assertNotIn("203.0.113.9", json.dumps(h, sort_keys=True))

    async def test_rate_limit_bucket_ignores_forged_xff(self):
        # Four bogus verifications with a different forged XFF each time. In
        # trust_proxy=false mode they must all land in the peer bucket, so the
        # 4th request is 429 even though the forged addresses differ.
        statuses = []
        for i in range(4):
            statuses.append(
                await self._post_failure(
                    xff=f"203.0.113.{10+i}", x_real_ip=f"203.0.113.{10+i}"
                )
            )
        self.assertEqual(statuses[:3], [401, 401, 401])
        self.assertEqual(statuses[3], 429)
        self.assertEqual(
            list(self.harness.app["limiter"]._events.keys()), [PEER]
        )


class TrustProxyTrueTest(_FunnelBase):
    """Behind a trusted hop: take the right-most XFF hop, validate it."""

    trust_proxy = True
    max_failures = 3

    async def test_rightmost_hop_is_upstream_client_ip(self):
        token = await self._enroll_login()
        r = await self.harness.get(
            "/echo",
            cookie=f"owu_remote_session={token}",
            headers={"X-Forwarded-For": "203.0.113.9, 198.51.100.7"},
        )
        self.assertEqual(r.status, 200)
        h = (await r.json())["headers"]
        self.assertEqual(header(h, "X-Forwarded-For"), "198.51.100.7")
        self.assertEqual(header(h, "X-Real-IP"), "198.51.100.7")
        # The spoofable left-most hop must not appear anywhere upstream.
        self.assertNotIn("203.0.113.9", json.dumps(h, sort_keys=True))

    async def test_xff_empty_garbage_and_missing_fall_back_to_peer(self):
        token = await self._enroll_login()
        cases = [
            ("blank", "   ", PEER),
            ("only-comma", ",", PEER),
            ("trailing-comma", "203.0.113.9,", PEER),
            ("middle-empty-then-valid", "203.0.113.9, , 198.51.100.7", "198.51.100.7"),
            ("invalid-literal", "not-an-ip", PEER),
            ("zone-id", "::1%eth0", PEER),
        ]
        for label, value, expected in cases:
            with self.subTest(case=label):
                r = await self.harness.get(
                    "/echo",
                    cookie=f"owu_remote_session={token}",
                    headers={"X-Forwarded-For": value},
                )
                self.assertEqual(r.status, 200)
                h = (await r.json())["headers"]
                self.assertEqual(header(h, "X-Forwarded-For"), expected)
                self.assertEqual(header(h, "X-Real-IP"), expected)

        # No XFF header at all: fall back to the direct peer.
        r = await self.harness.get("/echo", cookie=f"owu_remote_session={token}")
        self.assertEqual(r.status, 200)
        h = (await r.json())["headers"]
        self.assertEqual(header(h, "X-Forwarded-For"), PEER)
        self.assertEqual(header(h, "X-Real-IP"), PEER)

    async def test_duplicated_xff_headers_fall_back_to_peer(self):
        token = await self._enroll_login()
        headers = CIMultiDict(
            Origin=PUBLIC_ORIGIN, Cookie=f"owu_remote_session={token}"
        )
        headers.add("X-Forwarded-For", "203.0.113.9")
        headers.add("X-Forwarded-For", "198.51.100.7")
        r = await self.harness.client.get("/echo", headers=headers)
        self.assertEqual(r.status, 200)
        h = (await r.json())["headers"]
        self.assertEqual(header(h, "X-Forwarded-For"), PEER)
        self.assertEqual(header(h, "X-Real-IP"), PEER)

    async def test_rate_limit_bucket_key_uses_rightmost_hop(self):
        # Three failures attributed to right-most 198.51.100.7 -> 429 on the
        # 4th; a different right-most hop must still be a fresh bucket.
        for _ in range(3):
            self.assertEqual(
                await self._post_failure(xff="203.0.113.9, 198.51.100.7"), 401
            )
        self.assertEqual(
            await self._post_failure(xff="203.0.113.9, 198.51.100.7"), 429
        )
        self.assertEqual(
            await self._post_failure(xff="203.0.113.9, 198.51.100.8"), 401
        )
        keys = list(self.harness.app["limiter"]._events.keys())
        self.assertIn("198.51.100.7", keys)
        self.assertIn("198.51.100.8", keys)

    async def test_inbound_x_real_ip_is_not_propagated(self):
        token = await self._enroll_login()
        r = await self.harness.get(
            "/echo",
            cookie=f"owu_remote_session={token}",
            headers={
                "X-Real-IP": "198.51.100.50",
                "X-Forwarded-For": "203.0.113.9, 198.51.100.7",
            },
        )
        self.assertEqual(r.status, 200)
        h = (await r.json())["headers"]
        # Upstream X-Real-IP mirrors the validated client IP, not the inbound one.
        self.assertEqual(header(h, "X-Real-IP"), "198.51.100.7")
        self.assertNotIn("198.51.100.50", json.dumps(h, sort_keys=True))


class HostOriginValidationTest(_FunnelBase):
    """Host / Origin checks on proxy GET and own-endpoint POST."""

    async def test_wrong_host_header_rejected(self):
        token = await self._enroll_login()
        r = await self.harness.get(
            "/echo",
            cookie=f"owu_remote_session={token}",
            headers={"Host": EVIL_HOST},
        )
        self.assertEqual(r.status, 403)
        self.assertEqual(self.recorder["requests"], [])

    async def test_public_host_header_allowed(self):
        token = await self._enroll_login()
        r = await self.harness.get(
            "/echo",
            cookie=f"owu_remote_session={token}",
            headers={"Host": PUBLIC_HOST},
        )
        self.assertEqual(r.status, 200)
        h = (await r.json())["headers"]
        self.assertEqual(header(h, "Host"), PUBLIC_HOST)

    async def test_wrong_host_rejected_on_auth_options(self):
        r = await self.harness.post(
            f"{SELF}/auth/options",
            {"next": "/"},
            headers={"Host": EVIL_HOST},
        )
        self.assertEqual(r.status, 403)
        self.assertEqual(self.recorder["requests"], [])

    async def test_funnel_forwarded_headers_do_not_relax_validation(self):
        # Spoofed Host/Origin plus Funnel-style forwarded headers: the gateway
        # must still reject before touching the upstream.
        r = await self.harness.get(
            "/echo",
            headers={
                "Host": EVIL_HOST,
                "Origin": EVIL_ORIGIN,
                "X-Forwarded-Host": EVIL_HOST,
                "X-Forwarded-Proto": "http",
                "X-Forwarded-For": "203.0.113.9",
            },
        )
        self.assertEqual(r.status, 403)
        self.assertEqual(self.recorder["requests"], [])

        # A valid request carrying bogus inbound forwarded headers: upstream
        # receives the gateway-computed public values, never the inbound ones.
        token = await self._enroll_login()
        r = await self.harness.get(
            "/echo",
            cookie=f"owu_remote_session={token}",
            headers={
                "X-Forwarded-Host": EVIL_HOST,
                "X-Forwarded-Proto": "http",
                "X-Forwarded-For": "203.0.113.9",
                "X-Real-IP": "203.0.113.9",
            },
        )
        self.assertEqual(r.status, 200)
        h = (await r.json())["headers"]
        self.assertEqual(header(h, "X-Forwarded-Host"), PUBLIC_HOST)
        self.assertEqual(header(h, "X-Forwarded-Proto"), "https")
        self.assertEqual(header(h, "X-Forwarded-For"), PEER)
        self.assertEqual(header(h, "X-Real-IP"), PEER)
        self.assertNotIn(EVIL_HOST, json.dumps(h, sort_keys=True))
        self.assertNotIn("203.0.113.9", json.dumps(h, sort_keys=True))


class CookieIsolationTest(_FunnelBase):
    """Reserved gateway cookie names never reach the upstream."""

    async def test_reserved_cookie_names_stripped_upstream(self):
        token = await self._enroll_login()
        r = await self.harness.get(
            "/echo",
            cookie=(
                f"owu_remote_session={token}; owu_remote_flow=flow-abc123; "
                "theme=light; upstream_pref=on"
            ),
        )
        self.assertEqual(r.status, 200)
        h = (await r.json())["headers"]
        pairs = cookie_pairs(header(h, "Cookie"))
        self.assertNotIn("owu_remote_session", pairs)
        self.assertNotIn("owu_remote_flow", pairs)
        self.assertEqual(pairs.get("theme"), "light")
        self.assertEqual(pairs.get("upstream_pref"), "on")

    async def test_upstream_set_cookie_cannot_clobber_gateway_session(self):
        token = await self._enroll_login()
        r = await self.harness.get(
            "/cookies", cookie=f"owu_remote_session={token}"
        )
        self.assertEqual(r.status, 200)
        names = set_cookie_names(r)
        self.assertNotIn("owu_remote_session", names)
        self.assertNotIn("owu_remote_flow", names)
        self.assertIn("session", names)
        self.assertIn("theme", names)

        # The original gateway session is still accepted after the upstream
        # attempted to overwrite the reserved cookie names.
        r2 = await self.harness.get(
            "/echo", cookie=f"owu_remote_session={token}"
        )
        self.assertEqual(r2.status, 200)
        # The harness cookie jar did not adopt the attacker Set-Cookie.
        self.assertEqual(self.harness._cookies.get("owu_remote_session"), token)


class WsTrustTest(_FunnelBase):
    """WS handshake validation and upstream header mapping."""

    async def test_ws_missing_origin_rejected_403(self):
        await self._enroll_login()
        with self.assertRaises(WSServerHandshakeError) as ctx:
            await self.harness.ws_connect("/ws", origin=None)
        self.assertEqual(ctx.exception.status, 403)

    async def test_ws_wrong_host_rejected_403(self):
        await self._enroll_login()
        with self.assertRaises(WSServerHandshakeError) as ctx:
            await self.harness.ws_connect("/ws", headers={"Host": EVIL_HOST})
        self.assertEqual(ctx.exception.status, 403)

    async def test_ws_upstream_handshake_mapped_headers(self):
        await self._enroll_login()
        ws = await self.harness.ws_connect("/ws")
        await ws.send_str("hello-ws")
        msg = await ws.receive()
        self.assertEqual(msg.data, "hello-ws")

        h = self.recorder["ws_handshake"]
        self.assertIsNotNone(h)
        self.assertEqual(header(h, "Host"), PUBLIC_HOST)
        self.assertEqual(header(h, "X-Forwarded-Proto"), "https")
        self.assertEqual(header(h, "X-Forwarded-Host"), PUBLIC_HOST)
        self.assertEqual(header(h, "X-Forwarded-For"), PEER)
        self.assertEqual(header(h, "X-Real-IP"), PEER)
        await ws.close()

    async def test_ws_forged_xff_not_forwarded(self):
        await self._enroll_login()
        ws = await self.harness.ws_connect(
            "/ws",
            headers={
                "X-Forwarded-For": "203.0.113.9",
                "X-Real-IP": "203.0.113.9",
            },
        )
        await ws.send_str("ping-ws")
        msg = await ws.receive()
        self.assertEqual(msg.data, "ping-ws")

        h = self.recorder["ws_handshake"]
        self.assertEqual(header(h, "X-Forwarded-For"), PEER)
        self.assertEqual(header(h, "X-Real-IP"), PEER)
        self.assertNotIn("203.0.113.9", json.dumps(h, sort_keys=True))
        await ws.close()


if __name__ == "__main__":
    unittest.main()
