import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from multidict import CIMultiDict
from owu_remote.app import _client_ip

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
    async def test_only_socketio_maps_validated_origin(self):
        await self.enroll_new()
        for path, origin in (("/ws/socket.io/?transport=polling", self.cfg.upstream),
                             ("/ws/socket.io", self.cfg.upstream), ("/api/v1/models", ORIGIN)):
            r = await self.client.get(path, headers=ORIGIN_HEADERS)
            self.assertEqual(r.status, 200)
            self.assertEqual(self.recorder.requests[-1]["headers"]["Origin"], origin)
        for values in (["https://other.test"], [ORIGIN, ORIGIN]):
            headers = CIMultiDict(("Origin", v) for v in values)
            self.assertEqual((await self.client.get("/ws/socket.io/", headers=headers)).status, 403)

    async def test_strip_injected_identity_and_connection_headers(self):
        await self.enroll_new()
        r = await self.client.get("/api/v1/models", headers={
            "Forwarded": "for=example.invalid",
            "X-Forwarded-For": "192.0.2.20",
            "X-Forwarded-Email": "spoof@example.invalid",
            "X-Real-IP": "192.0.2.1",
            "X-Auth-Request-Email": "spoof@example.invalid",
            "Connection": "X-Hop",
            "X-Hop": "discard",
        })
        self.assertEqual(r.status, 200)
        h = self.recorder.requests[-1]["headers"]
        for key in ("Forwarded", "X-Auth-Request-Email", "X-Forwarded-Email", "X-Hop"):
            self.assertNotIn(key, h)
        self.assertEqual(h["X-Forwarded-For"], "127.0.0.1")
        self.assertEqual(h["X-Real-IP"], "127.0.0.1")

    async def test_session_lookup_does_not_lock_admin(self):
        await self.enroll_new()
        self.assertEqual((await self.client.get("/")).status, 200)
        admin = Store(self.cfg.state_dir)
        try:
            self.assertEqual(admin.revoke_all_sessions(), 1)
        finally:
            admin.close()
        self.assertEqual((await self.client.get("/")).status, 401)

    async def test_authenticated_post_requires_origin(self):
        await self.enroll_new()
        r = await self.client.post("/api/chat/completions", data=b"test")
        self.assertEqual(r.status, 403)
        self.assertFalse(self.recorder.requests)
        r = await self.client.post("/api/chat/completions", data=b"test", headers=ORIGIN_HEADERS)
        self.assertEqual(await r.read(), b"test")

    async def test_gateway_cookie_names_reserved(self):
        await self.enroll_new()
        r = await self.client.get("/set-cookie")
        self.assertEqual(len(r.headers.getall("Set-Cookie")), 2)
        self.assertFalse(any("owu_remote" in c for c in r.headers.getall("Set-Cookie")))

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
                headers={"Accept": "application/json", **ORIGIN_HEADERS},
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


class TrustedHopTest(unittest.TestCase):
    def test_only_trust_valid_single_header_from_loopback(self):
        for peer, trust, forwarded, expected in (
            ("127.0.0.1", False, ["192.0.2.1"], "127.0.0.1"),
            ("192.0.2.2", True, ["192.0.2.1"], "192.0.2.2"),
            ("127.0.0.1", True, ["192.0.2.1, 198.51.100.2"], "198.51.100.2"),
            ("::1", True, ["2001:db8::0001"], "2001:db8::1"),
            ("127.0.0.1", True, ["192.0.2.1", "198.51.100.2"], "127.0.0.1"),
            ("127.0.0.1", True, ["192.0.2.1, "], "127.0.0.1"),
            ("127.0.0.1", True, ["invalid"], "127.0.0.1"),
            ("127.0.0.1", True, ["::1%bad"], "127.0.0.1"),
        ):
            with self.subTest(peer=peer, forwarded=forwarded):
                req = SimpleNamespace(
                    app={"cfg": SimpleNamespace(trust_proxy=trust)},
                    remote=peer,
                    transport=Mock(get_extra_info=Mock(return_value=(peer, 18443))),
                    headers=CIMultiDict(("X-Forwarded-For", x) for x in forwarded),
                )
                self.assertEqual(_client_ip(req), expected)


if __name__ == "__main__":
    unittest.main()
