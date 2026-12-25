"""Reverse proxy: header forwarding, cookie isolation, streaming/SSE,
upstream Set-Cookie hardening, Location rewrite, body limit, unreachable upstream.
"""

from __future__ import annotations

import unittest

from harness import BaseGatewayTest, Harness, PUBLIC_ORIGIN, PUBLIC_HOST, EVIL_ORIGIN, SELF
from va import VirtualAuthenticator


class ProxyTest(BaseGatewayTest):
    async def test_headers_forwarded_to_upstream(self):
        _, token = await self.enroll_and_login()
        self.harness.clear_cookies()
        r = await self.harness.get(
            "/echo?x=1", cookie=f"owu_remote_session={token}; theme=light"
        )
        self.assertEqual(r.status, 200)
        data = await r.json()
        self.assertEqual(data["host"], PUBLIC_HOST)
        self.assertEqual(data["proto"], "https")
        self.assertEqual(data["xfh"], PUBLIC_HOST)
        # gateway session cookie must not leak upstream; other cookies survive.
        self.assertNotIn("owu_remote_session", data["cookie"] or "")
        self.assertIn("theme=light", data["cookie"] or "")

    async def test_sse_stream_complete(self):
        await self.enroll_and_login()
        r = await self.harness.get("/events")
        self.assertEqual(r.status, 200)
        body = await r.text()
        self.assertEqual(
            body,
            "data: chunk-0\n\ndata: chunk-1\n\ndata: chunk-2\n\n",
        )

    async def test_upstream_set_cookie_hardened_and_kept(self):
        await self.enroll_and_login()
        r = await self.harness.get("/cookies")
        self.assertEqual(r.status, 200)
        cookies = r.headers.getall("Set-Cookie")
        self.assertEqual(len(cookies), 2, cookies)
        names = sorted(c.split("=")[0] for c in cookies)
        self.assertEqual(names, ["session", "theme"])
        for cookie in cookies:
            self.assertIn("Secure", cookie, cookie)
            self.assertIn("SameSite=Lax", cookie, cookie)
        theme = [c for c in cookies if c.startswith("theme=")][0]
        self.assertIn("HttpOnly", theme)

    async def test_absolute_location_rewritten(self):
        await self.enroll_and_login()
        r = await self.harness.get("/redirect")
        self.assertEqual(r.status, 302)
        location = r.headers["Location"]
        self.assertEqual(location, f"{PUBLIC_ORIGIN}/redirected")

    async def test_origin_mismatch_forbidden(self):
        await self.enroll_and_login()
        r = await self.harness.get("/echo", origin=EVIL_ORIGIN)
        self.assertEqual(r.status, 403)

    async def test_body_too_large_413(self):
        harness = Harness(
            env_extra={"OWU_REMOTE_MAX_BODY": "64"},
            upstream_port=self.upstream_server.port,
        )
        await harness.start()
        try:
            va = VirtualAuthenticator(rp_id=harness.cfg.rp_id, origin=PUBLIC_ORIGIN)
            token = harness.new_enroll_token()
            r = await harness.post(f"{SELF}/enroll/options", {"token": token, "label": "x"})
            data = await r.json()
            cred = va.register(data["options"])
            ev = await harness.post(
                f"{SELF}/enroll/verify",
                {"flow": data["flow"], "credential": cred, "token": token, "label": "x"},
            )
            self.assertEqual(ev.status, 200)
            r, _ = await harness.login(va)
            self.assertEqual(r.status, 200)
            token = Harness.parse_set_cookies(r).get("owu_remote_session")

            big = b"x" * 128
            resp = await harness.client.post(
                "/echo",
                data=big,
                headers={"Origin": PUBLIC_ORIGIN, "Cookie": f"owu_remote_session={token}"},
            )
            self.assertEqual(resp.status, 413)
        finally:
            await harness.stop()

    async def test_upstream_unreachable_502(self):
        harness = Harness(
            env_extra={"OWU_REMOTE_UPSTREAM": "http://127.0.0.1:1"},
        )
        await harness.start()
        try:
            va = VirtualAuthenticator(rp_id=harness.cfg.rp_id, origin=PUBLIC_ORIGIN)
            token = harness.new_enroll_token()
            r = await harness.post(f"{SELF}/enroll/options", {"token": token, "label": "x"})
            data = await r.json()
            cred = va.register(data["options"])
            ev = await harness.post(
                f"{SELF}/enroll/verify",
                {"flow": data["flow"], "credential": cred, "token": token, "label": "x"},
            )
            self.assertEqual(ev.status, 200)
            r, _ = await harness.login(va)
            self.assertEqual(r.status, 200)

            r = await harness.get("/echo")
            self.assertEqual(r.status, 502)
        finally:
            await harness.stop()


if __name__ == "__main__":
    unittest.main()
