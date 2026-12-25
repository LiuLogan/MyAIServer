import unittest

from owu_remote.config import Config
from owu_remote.store import Store

from helpers import (
    ORIGIN,
    ORIGIN_HEADERS,
    PUBLIC_HOST,
    GatewayIsolatedTest,
    enroll_passkey,
    fresh_state_dir,
    inject_session,
    make_config,
    start_gateway,
)
from virtual_authenticator import VirtualAuthenticator


class ProxyTest(GatewayIsolatedTest):
    async def test_upstream_headers(self):
        await self.enroll_new()
        await self.client.get(
            "/api/v1/models", headers={"Accept": "application/json"}
        )
        last = self.recorder.requests[-1]
        self.assertEqual(last["headers"]["Host"], PUBLIC_HOST)
        self.assertEqual(last["headers"]["X-Forwarded-Proto"], "https")
        self.assertEqual(last["headers"]["X-Forwarded-Host"], PUBLIC_HOST)
        cookie = last["headers"].get("Cookie", "")
        self.assertNotIn("owu_remote_session", cookie)
        self.assertNotIn("owu_remote_flow", cookie)

    async def test_streaming_sse_body_complete(self):
        await self.enroll_new()
        r = await self.client.get("/sse")
        self.assertEqual(r.status, 200)
        body = await r.text()
        for i in range(3):
            self.assertIn(f"chunk-{i}", body)

    async def test_upstream_set_cookie_hardened(self):
        await self.enroll_new()
        r = await self.client.get("/set-cookie")
        cookies = r.headers.getall("Set-Cookie")
        self.assertEqual(len(cookies), 2)
        for cookie in cookies:
            self.assertIn("Secure", cookie)
            self.assertIn("SameSite=Lax", cookie)

    async def test_location_rewritten_to_public_origin(self):
        await self.enroll_new()
        r = await self.client.get("/redirect", allow_redirects=False)
        self.assertEqual(r.status, 302)
        self.assertEqual(r.headers["Location"], ORIGIN + "/somewhere")

    async def test_origin_mismatch_rejected(self):
        r = await self.client.get(
            "/api/v1/models", headers={"Origin": "https://evil.example"}
        )
        self.assertEqual(r.status, 403)

    async def test_body_too_large(self):
        cfg = make_config(
            str(self.upstream.make_url("/")).rstrip("/"),
            fresh_state_dir(),
            {"OWU_REMOTE_MAX_BODY": "100"},
        )
        store = Store(cfg.state_dir)
        client = await start_gateway(cfg, store)
        try:
            va = VirtualAuthenticator(PUBLIC_HOST, ORIGIN, True)
            token = store.create_enroll_token(cfg.enroll_ttl)
            await enroll_passkey(client, va, token)
            r = await client.post(
                "/api/chat/completions",
                data=b"x" * 200,
                headers={"Accept": "application/json"},
            )
            self.assertEqual(r.status, 413)
        finally:
            await client.close()
            store.close()

    async def test_upstream_unreachable_502(self):
        cfg = Config.from_env(
            {
                "OWU_REMOTE_PUBLIC_ORIGIN": ORIGIN,
                "OWU_REMOTE_UPSTREAM": "http://127.0.0.1:1",
                "OWU_REMOTE_STATE_DIR": fresh_state_dir(),
                "OWU_REMOTE_COOKIE_SECURE": "0",
            }
        )
        store = Store(cfg.state_dir)
        client = await start_gateway(cfg, store)
        try:
            inject_session(client, store, cfg)
            r = await client.get(
                "/api/v1/models", headers={"Accept": "application/json"}
            )
            self.assertEqual(r.status, 502)
        finally:
            await client.close()
            store.close()

    async def test_unauthenticated_html_redirects_to_login(self):
        r = await self.client.get(
            "/", headers={"Accept": "text/html"}, allow_redirects=False
        )
        self.assertEqual(r.status, 302)
        self.assertTrue(r.headers["Location"].startswith("/__owu_remote/login?next="))

    async def test_unauthenticated_api_401(self):
        r = await self.client.get(
            "/api/v1/models", headers={"Accept": "application/json"}
        )
        self.assertEqual(r.status, 401)
        body = await r.json()
        self.assertEqual(body["detail"], "authentication required")


if __name__ == "__main__":
    unittest.main()
