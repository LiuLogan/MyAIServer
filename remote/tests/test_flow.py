"""End-to-end ceremony: enroll -> login -> proxy upstream -> logout -> 401;
enroll token lifecycle; CSRF/Origin checks; flow cookie binding; challenge
replay/expiry; bad signature; sign-count rollback and 0->0 allowance.
"""

from __future__ import annotations

import asyncio
import unittest

from harness import Harness, PUBLIC_ORIGIN, EVIL_ORIGIN, SELF
from va import VirtualAuthenticator


class FlowTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.harness = Harness(upstream_port=0)
        await self.harness.start()
        self.va = VirtualAuthenticator(
            rp_id=self.harness.cfg.rp_id, origin=PUBLIC_ORIGIN
        )

    async def asyncTearDown(self):
        await self.harness.stop()

    async def _auth_options(self, origin=PUBLIC_ORIGIN):
        return await self.harness.post(f"{SELF}/auth/options", {"next": "/"}, origin=origin)

    async def _enroll_ceremony(self, va, token=None, label="phone"):
        token = token if token is not None else self.harness.new_enroll_token()
        r = await self.harness.post(
            f"{SELF}/enroll/options", {"token": token, "label": label}
        )
        if r.status != 200:
            return r, None, None
        data = await r.json()
        credential = va.register(data["options"])
        v = await self.harness.post(
            f"{SELF}/enroll/verify",
            {"flow": data["flow"], "credential": credential, "token": token, "label": label},
        )
        return v, data, credential

    # -- full lifecycle ----------------------------------------------------

    async def test_full_flow_enroll_login_proxy_logout(self):
        r, _, _ = await self._enroll_ceremony(self.va)
        self.assertEqual(r.status, 200)

        r = await self.harness.get("/echo")
        self.assertEqual(r.status, 200)
        body = await r.json()
        self.assertEqual(body["host"], "owu-test.ts.net")

        r = await self.harness.post(f"{SELF}/logout", {})
        self.assertEqual(r.status, 200)

        r = await self.harness.get("/echo")
        self.assertEqual(r.status, 401)

    # -- enroll token lifecycle -------------------------------------------

    async def test_enroll_token_wrong_rejected(self):
        r = await self.harness.post(
            f"{SELF}/enroll/options", {"token": "not-a-valid-token", "label": "x"}
        )
        self.assertEqual(r.status, 403)

    async def test_enroll_token_one_time_reuse_rejected(self):
        token = self.harness.new_enroll_token()
        r, _, _ = await self._enroll_ceremony(self.va, token=token)
        self.assertEqual(r.status, 200)

        # Replaying the same token must fail at options time (already consumed).
        r2 = await self.harness.post(
            f"{SELF}/enroll/options", {"token": token, "label": "x"}
        )
        self.assertEqual(r2.status, 403)

    async def test_enroll_token_expired_rejected(self):
        harness = Harness(env_extra={"OWU_REMOTE_ENROLL_TTL": "1"}, upstream_port=0)
        await harness.start()
        try:
            token = harness.new_enroll_token()
            await asyncio.sleep(1.2)
            r = await harness.post(
                f"{SELF}/enroll/options", {"token": token, "label": "x"}
            )
            self.assertEqual(r.status, 403)
        finally:
            await harness.stop()

    # -- CSRF / Origin -----------------------------------------------------

    async def test_auth_options_missing_origin_403(self):
        r = await self._auth_options(origin=None)
        self.assertEqual(r.status, 403)

    async def test_auth_options_mismatch_origin_403(self):
        r = await self._auth_options(origin=EVIL_ORIGIN)
        self.assertEqual(r.status, 403)

    async def test_enroll_options_missing_origin_403(self):
        r = await self.harness.post(
            f"{SELF}/enroll/options", {"token": "x"}, origin=None
        )
        self.assertEqual(r.status, 403)

    async def test_logout_missing_origin_403(self):
        r = await self.harness.post(f"{SELF}/logout", {}, origin=None)
        self.assertEqual(r.status, 403)

    # -- flow cookie binding -----------------------------------------------

    async def test_flow_cookie_mismatch_rejected(self):
        r, _, _ = await self._enroll_ceremony(self.va)
        self.assertEqual(r.status, 200)
        r = await self._auth_options()
        self.assertEqual(r.status, 200)
        data = await r.json()
        # Drop the flow cookie issued by options; verify must reject.
        self.harness.clear_cookies()
        assertion = self.va.authenticate(data["options"])
        v = await self.harness.post(
            f"{SELF}/auth/verify",
            {"flow": data["flow"], "credential": assertion, "next": "/"},
        )
        self.assertIn(v.status, (401, 403))

    # -- challenge handling ------------------------------------------------

    async def test_challenge_replay_rejected(self):
        r, data, assertion = await self._enroll_ceremony(self.va)
        self.assertEqual(r.status, 200)

        r2 = await self._auth_options()
        self.assertEqual(r2.status, 200)
        data2 = await r2.json()
        assertion2 = self.va.authenticate(data2["options"])
        v = await self.harness.post(
            f"{SELF}/auth/verify",
            {"flow": data2["flow"], "credential": assertion2, "next": "/"},
        )
        self.assertEqual(v.status, 200)

        # Replay the consumed challenge/flow.
        v2 = await self.harness.post(
            f"{SELF}/auth/verify",
            {"flow": data2["flow"], "credential": assertion2, "next": "/"},
        )
        self.assertEqual(v2.status, 401)

    async def test_challenge_expired_rejected(self):
        harness = Harness(env_extra={"OWU_REMOTE_CHALLENGE_TTL": "1"}, upstream_port=0)
        await harness.start()
        try:
            va = VirtualAuthenticator(rp_id=harness.cfg.rp_id, origin=PUBLIC_ORIGIN)
            token = harness.new_enroll_token()
            er = await harness.post(f"{SELF}/enroll/options", {"token": token, "label": "x"})
            edata = await er.json()
            cred = va.register(edata["options"])
            ev = await harness.post(
                f"{SELF}/enroll/verify",
                {"flow": edata["flow"], "credential": cred, "token": token, "label": "x"},
            )
            self.assertEqual(ev.status, 200)

            r = await harness.post(f"{SELF}/auth/options", {"next": "/"})
            self.assertEqual(r.status, 200)
            data = await r.json()
            await asyncio.sleep(1.2)
            assertion = va.authenticate(data["options"])
            v = await harness.post(
                f"{SELF}/auth/verify",
                {"flow": data["flow"], "credential": assertion, "next": "/"},
            )
            self.assertEqual(v.status, 401)
        finally:
            await harness.stop()

    async def test_bad_signature_rejected(self):
        r, _, _ = await self._enroll_ceremony(self.va)
        self.assertEqual(r.status, 200)

        r = await self._auth_options()
        data = await r.json()
        assertion = self.va.authenticate(data["options"], tamper_signature=True)
        v = await self.harness.post(
            f"{SELF}/auth/verify",
            {"flow": data["flow"], "credential": assertion, "next": "/"},
        )
        self.assertEqual(v.status, 401)

    async def test_bad_origin_rejected(self):
        r, _, _ = await self._enroll_ceremony(self.va)
        self.assertEqual(r.status, 200)

        r = await self._auth_options()
        data = await r.json()
        assertion = self.va.authenticate(data["options"], bad_origin=EVIL_ORIGIN)
        v = await self.harness.post(
            f"{SELF}/auth/verify",
            {"flow": data["flow"], "credential": assertion, "next": "/"},
        )
        self.assertEqual(v.status, 401)

    # -- sign count --------------------------------------------------------

    async def test_sign_count_rollback_rejected(self):
        r, _, _ = await self._enroll_ceremony(self.va)
        self.assertEqual(r.status, 200)

        r, _ = await self.harness.login(self.va, count=1)
        self.assertEqual(r.status, 200)

        # Present the same counter again: monotonicity check must fail.
        r, _ = await self.harness.login(self.va, count=1)
        self.assertEqual(r.status, 401)

    async def test_sign_count_zero_to_zero_allowed(self):
        harness = Harness(upstream_port=0)
        await harness.start()
        try:
            va = VirtualAuthenticator(rp_id=harness.cfg.rp_id, origin=PUBLIC_ORIGIN)
            # enroll on the isolated harness
            token = harness.new_enroll_token()
            r = await harness.post(f"{SELF}/enroll/options", {"token": token, "label": "x"})
            self.assertEqual(r.status, 200)
            data = await r.json()
            cred = va.register(data["options"])
            ev = await harness.post(
                f"{SELF}/enroll/verify",
                {"flow": data["flow"], "credential": cred, "token": token, "label": "x"},
            )
            self.assertEqual(ev.status, 200)

            r, _ = await harness.login(va, count=0)
            self.assertEqual(r.status, 200)
        finally:
            await harness.stop()


if __name__ == "__main__":
    unittest.main()
