"""Session/flow cookie attributes, TTL and idle expiry, per-session logout and
logout-all revocation scope.
"""

from __future__ import annotations

import asyncio
import unittest

from harness import Harness, PUBLIC_ORIGIN, SELF
from va import VirtualAuthenticator


def _cookie(raw: str) -> dict[str, object]:
    parts = [p.strip() for p in raw.split(";")]
    out: dict[str, object] = {"name_value": parts[0]}
    for p in parts[1:]:
        if "=" in p:
            k, v = p.split("=", 1)
            out[k.lower()] = v
        else:
            out[p.lower()] = True
    return out


class CookieTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.harness = Harness(upstream_port=0)
        await self.harness.start()
        self.va = VirtualAuthenticator(
            rp_id=self.harness.cfg.rp_id, origin=PUBLIC_ORIGIN
        )

    async def asyncTearDown(self):
        await self.harness.stop()

    async def _enroll(self, va=None):
        va = va or self.va
        token = self.harness.new_enroll_token()
        r = await self.harness.post(f"{SELF}/enroll/options", {"token": token, "label": "x"})
        self.assertEqual(r.status, 200)
        data = await r.json()
        cred = va.register(data["options"])
        ev = await self.harness.post(
            f"{SELF}/enroll/verify",
            {"flow": data["flow"], "credential": cred, "token": token, "label": "x"},
        )
        return ev

    async def test_session_cookie_attributes(self):
        ev = await self._enroll()
        self.assertEqual(ev.status, 200)
        session = [
            c for c in ev.headers.getall("Set-Cookie", [])
            if c.startswith("owu_remote_session=")
        ]
        self.assertEqual(len(session), 1)
        attrs = _cookie(session[0])
        self.assertTrue(attrs.get("httponly"))
        self.assertEqual(attrs.get("samesite"), "Lax")
        self.assertEqual(attrs.get("path"), "/")
        self.assertTrue(attrs.get("secure"))

    async def test_flow_cookie_attributes(self):
        token = self.harness.new_enroll_token()
        r = await self.harness.post(f"{SELF}/enroll/options", {"token": token, "label": "x"})
        self.assertEqual(r.status, 200)
        flow = [
            c for c in r.headers.getall("Set-Cookie", [])
            if c.startswith("owu_remote_flow=")
        ]
        self.assertEqual(len(flow), 1)
        attrs = _cookie(flow[0])
        self.assertTrue(attrs.get("httponly"))
        self.assertEqual(attrs.get("samesite"), "Lax")
        self.assertEqual(attrs.get("path"), "/__owu_remote")
        self.assertTrue(attrs.get("secure"))
        self.assertIn("max-age", attrs)

    async def test_session_ttl_expiry(self):
        harness = Harness(
            env_extra={"OWU_REMOTE_SESSION_TTL": "1", "OWU_REMOTE_SESSION_IDLE": "600"},
            upstream_port=0,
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
            await asyncio.sleep(1.2)
            r = await harness.get("/echo")
            self.assertEqual(r.status, 401)
        finally:
            await harness.stop()

    async def test_session_idle_expiry(self):
        harness = Harness(
            env_extra={"OWU_REMOTE_SESSION_TTL": "600", "OWU_REMOTE_SESSION_IDLE": "1"},
            upstream_port=0,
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
            await asyncio.sleep(1.2)
            r = await harness.get("/echo")
            self.assertEqual(r.status, 401)
        finally:
            await harness.stop()

    async def test_logout_revokes_only_current_session(self):
        ev = await self._enroll()
        self.assertEqual(ev.status, 200)

        r1, _ = await self.harness.login(self.va)
        token_a = Harness.session_token(r1)
        self.assertIsNotNone(token_a)
        r2, _ = await self.harness.login(self.va)
        token_b = Harness.session_token(r2)
        self.assertIsNotNone(token_b)
        self.assertNotEqual(token_a, token_b)

        r = await self.harness.post(
            f"{SELF}/logout", {}, cookie=f"owu_remote_session={token_a}"
        )
        self.assertEqual(r.status, 200)

        r = await self.harness.get("/echo", cookie=f"owu_remote_session={token_b}")
        self.assertEqual(r.status, 200, "other session must survive logout of A")
        r = await self.harness.get("/echo", cookie=f"owu_remote_session={token_a}")
        self.assertEqual(r.status, 401, "session A must be revoked")

    async def test_logout_all_revokes_every_session(self):
        ev = await self._enroll()
        self.assertEqual(ev.status, 200)
        r1, _ = await self.harness.login(self.va)
        token_a = Harness.session_token(r1)
        r2, _ = await self.harness.login(self.va)
        token_b = Harness.session_token(r2)

        r = await self.harness.post(f"{SELF}/logout-all", {}, cookie=f"owu_remote_session={token_b}")
        self.assertEqual(r.status, 200)

        for token in (token_a, token_b):
            r = await self.harness.get("/echo", cookie=f"owu_remote_session={token}")
            self.assertEqual(r.status, 401, f"session {token[:8]} must be revoked")


if __name__ == "__main__":
    unittest.main()
