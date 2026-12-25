import asyncio
import unittest

from aiohttp.test_utils import TestClient, TestServer

from owu_remote.app import create_app
from owu_remote.config import Config
from owu_remote.store import Store

from helpers import (
    ORIGIN,
    ORIGIN_HEADERS,
    PUBLIC_HOST,
    Recorder,
    build_upstream,
    fresh_state_dir,
    make_config,
    start_gateway,
    GatewayIsolatedTest,
)
from virtual_authenticator import VirtualAuthenticator


class FailClosedTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.recorder = Recorder()
        self.upstream = TestServer(build_upstream(self.recorder))
        await self.upstream.start_server()
        self.state_dir = fresh_state_dir()
        self.cfg = Config.from_env(
            {
                "OWU_REMOTE_STATE_DIR": self.state_dir,
                "OWU_REMOTE_UPSTREAM": "http://127.0.0.1:18080",
            }
        )
        self.store = Store(self.cfg.state_dir)
        self.client = await start_gateway(self.cfg, self.store)

    async def asyncTearDown(self):
        await self.client.close()
        await self.upstream.close()
        self.store.close()

    async def test_healthz_reports_unconfigured(self):
        r = await self.client.get("/__owu_remote/healthz")
        self.assertEqual(r.status, 200)
        body = await r.json()
        self.assertFalse(body["configured"])
        self.assertEqual(body["service"], "owu-remote-gateway")

    async def test_auth_endpoints_503(self):
        r = await self.client.post(
            "/__owu_remote/auth/options", json={}, headers=ORIGIN_HEADERS
        )
        self.assertEqual(r.status, 503)

    async def test_proxy_503(self):
        r = await self.client.get("/api/v1/models")
        self.assertEqual(r.status, 503)


class CeremonyTest(GatewayIsolatedTest):
    async def test_full_enroll_login_access_logout(self):
        token = self.store.create_enroll_token(self.cfg.enroll_ttl)
        r, _ = await self.enroll(token)
        self.assertEqual(r.status, 200)

        r = await self.client.get(
            "/api/v1/models", headers={"Accept": "application/json"}
        )
        self.assertEqual(r.status, 200)

        r = await self.login()
        self.assertEqual(r.status, 200)

        r = await self.client.post("/__owu_remote/logout", headers=ORIGIN_HEADERS)
        self.assertEqual(r.status, 200)

        r = await self.client.get(
            "/api/v1/models", headers={"Accept": "application/json"}
        )
        self.assertEqual(r.status, 401)

    async def test_enroll_token_one_time(self):
        token = self.store.create_enroll_token(self.cfg.enroll_ttl)
        r, _ = await self.enroll(token)
        self.assertEqual(r.status, 200)

        r = await self.client.post(
            "/__owu_remote/enroll/options",
            json={"token": token},
            headers=ORIGIN_HEADERS,
        )
        self.assertEqual(r.status, 403)

    async def test_bad_enroll_token(self):
        r = await self.client.post(
            "/__owu_remote/enroll/options",
            json={"token": "not-a-real-token"},
            headers=ORIGIN_HEADERS,
        )
        self.assertEqual(r.status, 403)

    async def test_cross_origin_post_rejected(self):
        r = await self.client.post(
            "/__owu_remote/auth/options",
            json={},
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(r.status, 403)

    async def test_missing_origin_post_rejected(self):
        r = await self.client.post("/__owu_remote/auth/options", json={})
        self.assertEqual(r.status, 403)

    async def test_flow_cookie_mismatch(self):
        token = self.store.create_enroll_token(self.cfg.enroll_ttl)
        await self.enroll(token)

        r = await self.client.post(
            "/__owu_remote/auth/options", json={}, headers=ORIGIN_HEADERS
        )
        self.assertEqual(r.status, 200)
        r = await self.client.post(
            "/__owu_remote/auth/verify",
            json={"flow": "tampered-flow", "credential": {}},
            headers=ORIGIN_HEADERS,
        )
        self.assertEqual(r.status, 401)

    async def test_challenge_replay_rejected(self):
        token = self.store.create_enroll_token(self.cfg.enroll_ttl)
        await self.enroll(token)

        r = await self.client.post(
            "/__owu_remote/auth/options", json={}, headers=ORIGIN_HEADERS
        )
        body = await r.json()
        assertion = self.va.get(body["options"])
        payload = {"flow": body["flow"], "credential": assertion}

        r = await self.client.post(
            "/__owu_remote/auth/verify", json=payload, headers=ORIGIN_HEADERS
        )
        self.assertEqual(r.status, 200)

        r = await self.client.post(
            "/__owu_remote/auth/verify", json=payload, headers=ORIGIN_HEADERS
        )
        self.assertEqual(r.status, 401)

    async def test_wrong_signature_rejected(self):
        token = self.store.create_enroll_token(self.cfg.enroll_ttl)
        await self.enroll(token)

        r = await self.client.post(
            "/__owu_remote/auth/options", json={}, headers=ORIGIN_HEADERS
        )
        body = await r.json()
        assertion = self.va.get(body["options"])
        assertion["response"]["signature"] = "Zm9vZm9vZm9v"
        r = await self.client.post(
            "/__owu_remote/auth/verify",
            json={"flow": body["flow"], "credential": assertion},
            headers=ORIGIN_HEADERS,
        )
        self.assertEqual(r.status, 401)

    async def test_sign_count_zero_to_zero_allowed(self):
        token = self.store.create_enroll_token(self.cfg.enroll_ttl)
        await self.enroll(token)

        r = await self.client.post(
            "/__owu_remote/auth/options", json={}, headers=ORIGIN_HEADERS
        )
        body = await r.json()
        assertion = self.va.get(body["options"], count=0)
        r = await self.client.post(
            "/__owu_remote/auth/verify",
            json={"flow": body["flow"], "credential": assertion},
            headers=ORIGIN_HEADERS,
        )
        self.assertEqual(r.status, 200)

    async def test_logout_revokes_current_only(self):
        token = self.store.create_enroll_token(self.cfg.enroll_ttl)
        await self.enroll(token)

        other = await start_gateway(self.cfg, self.store)
        try:
            r = await other.post(
                "/__owu_remote/auth/options", json={}, headers=ORIGIN_HEADERS
            )
            body = await r.json()
            assertion = self.va.get(body["options"])
            r = await other.post(
                "/__owu_remote/auth/verify",
                json={"flow": body["flow"], "credential": assertion},
                headers=ORIGIN_HEADERS,
            )
            self.assertEqual(r.status, 200)

            await self.client.post("/__owu_remote/logout", headers=ORIGIN_HEADERS)
            r = await other.get(
                "/api/v1/models", headers={"Accept": "application/json"}
            )
            self.assertEqual(r.status, 200)

            await other.post("/__owu_remote/logout-all", headers=ORIGIN_HEADERS)
            r = await other.get(
                "/api/v1/models", headers={"Accept": "application/json"}
            )
            self.assertEqual(r.status, 401)
        finally:
            await other.close()

    async def test_session_absolute_expiry(self):
        cfg = make_config(
            str(self.upstream.make_url("/")).rstrip("/"),
            fresh_state_dir(),
            {"OWU_REMOTE_SESSION_TTL": "1", "OWU_REMOTE_SESSION_IDLE": "3600"},
        )
        store = Store(cfg.state_dir)
        client = await start_gateway(cfg, store)
        try:
            token = store.create_enroll_token(cfg.enroll_ttl)
            r, _ = await enroll_in(client, self.va, token)
            self.assertEqual(r.status, 200)
            await asyncio.sleep(1.3)
            r = await client.get(
                "/api/v1/models", headers={"Accept": "application/json"}
            )
            self.assertEqual(r.status, 401)
        finally:
            await client.close()
            store.close()

    async def test_session_idle_expiry(self):
        cfg = make_config(
            str(self.upstream.make_url("/")).rstrip("/"),
            fresh_state_dir(),
            {"OWU_REMOTE_SESSION_TTL": "3600", "OWU_REMOTE_SESSION_IDLE": "1"},
        )
        store = Store(cfg.state_dir)
        client = await start_gateway(cfg, store)
        try:
            token = store.create_enroll_token(cfg.enroll_ttl)
            r, _ = await enroll_in(client, self.va, token)
            self.assertEqual(r.status, 200)
            await asyncio.sleep(1.3)
            r = await client.get(
                "/api/v1/models", headers={"Accept": "application/json"}
            )
            self.assertEqual(r.status, 401)
        finally:
            await client.close()
            store.close()

    async def test_cookie_attributes(self):
        token = self.store.create_enroll_token(self.cfg.enroll_ttl)
        r, _ = await self.enroll(token)
        cookies = r.headers.getall("Set-Cookie")
        session = next(c for c in cookies if c.startswith("owu_remote_session="))
        self.assertIn("HttpOnly", session)
        self.assertIn("SameSite=Lax", session)
        self.assertIn("Path=/", session)
        self.assertTrue(any(c.startswith("owu_remote_flow=") for c in cookies))

    async def test_rate_limit(self):
        cfg = make_config(
            str(self.upstream.make_url("/")).rstrip("/"),
            fresh_state_dir(),
            {"OWU_REMOTE_MAX_FAILURES": "3", "OWU_REMOTE_FAILURE_WINDOW": "300"},
        )
        store = Store(cfg.state_dir)
        client = await start_gateway(cfg, store)
        try:
            for _ in range(3):
                r = await client.post(
                    "/__owu_remote/auth/verify",
                    json={"flow": "x", "credential": {}},
                    headers=ORIGIN_HEADERS,
                )
                self.assertEqual(r.status, 401)
            r = await client.post(
                "/__owu_remote/auth/verify",
                json={"flow": "x", "credential": {}},
                headers=ORIGIN_HEADERS,
            )
            self.assertEqual(r.status, 429)
        finally:
            await client.close()
            store.close()


async def enroll_in(client: TestClient, va, token: str, label: str = "phone"):
    from helpers import enroll_passkey

    return await enroll_passkey(client, va, token, label)


if __name__ == "__main__":
    unittest.main()
