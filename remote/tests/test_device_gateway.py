"""Black-box acceptance tests for invite-mode device login.

Run from ``remote/tests`` (same convention as the other black-box tests):

    PYTHONPATH=../gateway /opt/owu-remote/venv/bin/python -m unittest \
        test_device_gateway -v

All tests use the temporary synthetic harness and a local fake/synthetic
``device_signin.sign_in`` implementation; no real service, account, network or
credential is touched.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import sqlite3
import sys
import unittest
from unittest import mock

from aiohttp import WSServerHandshakeError

from harness import EVIL_ORIGIN, Harness, PUBLIC_ORIGIN, SELF
from va import VirtualAuthenticator
from owu_remote import device_gateway as dg


NATIVE_COOKIE = (
    "owui_native=guest-native-1; Path=/; HttpOnly; Secure; SameSite=Lax"
)


class FakeDeviceSignIn:
    """Controllable local stand-in for ``owu_remote.device_signin.sign_in``."""

    def __init__(self, valid=None, cookies=None):
        self.valid = dict(valid or {})
        self.cookies = list([NATIVE_COOKIE] if cookies is None else cookies)
        self.delay = 0.0
        self.calls = []

    async def __call__(self, request, account, password):
        self.calls.append((account, password))
        if self.delay:
            await asyncio.sleep(self.delay)
        if account in self.valid and self.valid[account] == password:
            return list(self.cookies)
        return []


def install_fake_sign_in(case: unittest.TestCase, fake: FakeDeviceSignIn) -> None:
    """Patch ``device_signin.sign_in`` wherever the app may hold a reference."""
    import owu_remote.device_signin as device_signin

    original = device_signin.sign_in
    patchers = [mock.patch.object(device_signin, "sign_in", fake)]
    for mod_name, mod in list(sys.modules.items()):
        if mod is None or mod is device_signin or not mod_name.startswith("owu_remote"):
            continue
        for attr, value in list(vars(mod).items()):
            if value is original:
                patchers.append(mock.patch.object(mod, attr, fake))
    for patcher in patchers:
        patcher.start()
        case.addCleanup(patcher.stop)


def cookie_flags(raw: str) -> set[str]:
    return {part.strip().lower() for part in raw.split(";")[1:] if part.strip()}


def cookie_name(raw: str) -> str:
    return raw.split(";", 1)[0].split("=", 1)[0].strip()


class InviteGatewayTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.account = "alice@example.test"
        self.password = "synthetic-pass-1"
        self.harness = Harness(
            env_extra={
                "OWU_REMOTE_AUTH_MODE": "invite",
                "OWU_REMOTE_LOG_LEVEL": "WARNING",
            },
            upstream_port=0,
        )
        await self.harness.start()
        self.assertEqual(getattr(self.harness.cfg, "auth_mode", None), "invite")
        self.fake = FakeDeviceSignIn({self.account: self.password})
        install_fake_sign_in(self, self.fake)

    async def asyncTearDown(self):
        self.harness.clear_cookies()
        await self.harness.stop()

    # -- helpers -----------------------------------------------------------

    def _make_invite(self, ttl=600):
        code = self.harness.store.create_device_invite(ttl=ttl)
        self.assertIsInstance(code, str)
        self.assertTrue(code)
        return code

    async def _device_login(
        self,
        *,
        account=None,
        password=None,
        code=None,
        origin=PUBLIC_ORIGIN,
        omit=(),
        cookie=None,
    ):
        payload = {}
        if "account" not in omit:
            payload["account"] = self.account if account is None else account
        if "password" not in omit:
            payload["password"] = self.password if password is None else password
        if "code" not in omit and code is not None:
            payload["code"] = code
        return await self.harness.post(
            f"{SELF}/device/login", payload, origin=origin, cookie=cookie
        )

    def _assert_rejected(self, resp, context=""):
        self.assertIn(
            resp.status,
            (400, 401, 403, 409),
            f"{context}: unexpected status {resp.status}",
        )
        self.assertFalse(
            Harness.session_token(resp),
            f"{context}: failed login must not set a session cookie",
        )

    async def _assert_logged_in(self, resp):
        self.assertEqual(resp.status, 200)
        token = Harness.session_token(resp)
        self.assertTrue(token)
        self.harness.clear_cookies()
        r = await self.harness.get(
            "/echo",
            cookie=f"owu_remote_session={token}",
            headers={"Accept": "application/json"},
        )
        self.assertEqual(r.status, 200)
        return token

    def _assert_entry_disabled(self, resp, context=""):
        self.assertGreaterEqual(
            resp.status, 400, f"{context}: old passkey entry must be rejected"
        )
        self.assertLess(
            resp.status, 500, f"{context}: old passkey entry must not error"
        )
        self.assertFalse(
            Harness.parse_set_cookies(resp).get("owu_remote_flow"),
            f"{context}: must not issue passkey flow cookie",
        )
        self.assertFalse(
            Harness.session_token(resp),
            f"{context}: must not issue session cookie",
        )

    # -- tests -------------------------------------------------------------

    async def test_login_page_is_device_form(self):
        r = await self.harness.get(f"{SELF}/login")
        self.assertEqual(r.status, 200)
        text = await r.text()
        self.assertIn("LocalGPT", text)
        self.assertIn("/__owu_remote/device/login", text)
        self.assertIn('name="account"', text)
        self.assertIn('name="password"', text)
        self.assertIn('name="code"', text)
        self.assertIn('id="login-step-credentials"', text)
        self.assertIn('id="login-step-invite" class="step" hidden', text)
        self.assertNotIn("Passkey", text)
        self.assertNotIn("auth/options", text)
        self.assertIn("default-src 'none'", r.headers.get("Content-Security-Policy", ""))

    async def test_wrong_password_does_not_consume_invite(self):
        code = self._make_invite()
        r = await self._device_login(password="wrong-synthetic-password", code=code)
        self._assert_rejected(r, "wrong password")
        self.assertEqual(r.status, 401)
        self.assertEqual((await r.json()).get("detail"), "authentication failed")
        self.assertEqual(r.headers.getall("Set-Cookie", []), [])
        self.assertEqual(len(self.fake.calls), 1)
        self.assertIsNone(Harness.session_token(r))

        r = await self._device_login(password=self.password, code=code)
        await self._assert_logged_in(r)

    async def test_missing_code_requires_invite_without_failure_count(self):
        # Old native account with the right password but no invite code on a
        # browser without device trust: generic 403 invite_required, no cookies,
        # no failure recorded (repeated attempts never 429), no invite consumed.
        self.harness.clear_cookies()
        max_failures = int(self.harness.cfg.max_failures)
        for i in range(max_failures + 1):
            r = await self._device_login()  # no invite code supplied
            self.assertEqual(r.status, 403, f"attempt {i}: expected invite_required")
            self.assertEqual((await r.json()).get("detail"), "invite_required")
            self.assertEqual(
                r.headers.getall("Set-Cookie", []),
                [],
                f"attempt {i}: invite_required must not set any cookie",
            )
            self._assert_rejected(r, "missing code")
        limiter = self.harness.app["device_limiter"]
        for key in dg.rate_limit_keys(self.account):
            self.assertFalse(limiter.is_limited(key), f"invite_required counted as failure: {key}")
        self.assertFalse(limiter.is_limited("device:global"))
        self.assertTrue(len(self.fake.calls) >= max_failures + 1)

        r = await self._device_login(code="")
        self.assertEqual(r.status, 403)
        self.assertEqual((await r.json()).get("detail"), "invite_required")

        code = self._make_invite()
        r = await self._device_login(code=code, omit=("password",))
        self.assertEqual(r.status, 400)
        self._assert_rejected(r, "missing password")

        # Missing code / missing password attempts did not burn the invite.
        r = await self._device_login(password=self.password, code=code)
        await self._assert_logged_in(r)

    async def test_device_trust_is_hashed_scoped_and_rotated(self):
        self.harness.clear_cookies()
        code1 = self._make_invite()
        r = await self._device_login(code=code1)
        self.assertEqual(r.status, 200)
        cookies1 = Harness.parse_set_cookies(r)
        device1 = cookies1.get("owu_device")
        self.assertTrue(device1)
        self.assertTrue(cookies1.get("owu_remote_session"))
        raw = [x for x in r.headers.getall("Set-Cookie", []) if cookie_name(x) == "owu_device"]
        self.assertEqual(len(raw), 1)
        attrs = cookie_flags(raw[0])
        self.assertIn("httponly", attrs)
        self.assertIn("secure", attrs)
        self.assertIn("samesite=lax", attrs)
        self.assertIn("max-age=15552000", attrs)
        self.assertIn("path=/", attrs)

        # Only token/account hashes are stored, never plaintext values.
        conn = sqlite3.connect(os.path.join(self.harness.tmp, "state.db"))
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute("SELECT * FROM device_trust").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(
                set(rows[0].keys()),
                {"token_hash", "account_hash", "created_at", "last_used_at", "expires_at"},
            )
            self.assertEqual(rows[0]["token_hash"], hashlib.sha256(device1.encode()).hexdigest())
            self.assertEqual(
                rows[0]["account_hash"],
                hashlib.sha256(self.account.encode()).hexdigest(),
            )
            for value in tuple(rows[0]):
                self.assertNotIn(device1, "" if value is None else str(value))
                self.assertNotIn(self.account, "" if value is None else str(value))
        finally:
            conn.close()

        # Upstream must not receive the gateway-only device cookie.
        echo = await self.harness.get(
            "/echo", headers={"Accept": "application/json"}
        )
        self.assertEqual(echo.status, 200)
        echo_body = await echo.json()
        upstream_cookie = echo_body.get("cookie") or ""
        self.assertNotIn("owu_device", upstream_cookie)
        self.assertNotIn("owu_remote_session", upstream_cookie)
        self.assertIn("owui_native", upstream_cookie)

        # Logout revokes the session but keeps device trust for this browser.
        logout = await self.harness.post(f"{SELF}/logout", {})
        self.assertEqual(logout.status, 200)
        self.assertNotIn("owu_remote_session", self.harness._cookies)
        self.assertEqual(self.harness._cookies.get("owu_device"), device1)

        # Same browser + no code: password alone works, rotates the device token,
        # and even an unconsumed code supplied by mistake is ignored.
        code_unused = self._make_invite()
        r = await self._device_login()
        self.assertEqual(r.status, 200)
        cookies2 = Harness.parse_set_cookies(r)
        device2 = cookies2.get("owu_device")
        self.assertTrue(device2)
        self.assertNotEqual(device2, device1)
        self.assertIsNotNone(self.harness.store.peek_device_invite(code_unused))
        # Old rotated token no longer verifies.
        self.assertIs(self.harness.store.device_trust_valid(self.account, device1), False)
        self.assertIs(self.harness.store.device_trust_valid(self.account, device2), True)

        r = await self._device_login(code=code_unused)
        self.assertEqual(r.status, 200)
        self.assertIsNotNone(self.harness.store.peek_device_invite(code_unused))

        # Another browser (no device cookie / cleared cookies) needs a code again.
        self.harness.clear_cookies()
        r = await self._device_login()
        self.assertEqual(r.status, 403)
        self.assertEqual((await r.json()).get("detail"), "invite_required")
        self.assertEqual(r.headers.getall("Set-Cookie", []), [])

        # Replaying the already-consumed code from the new browser fails.
        r = await self._device_login(code=code1)
        self.assertEqual(r.status, 401)
        self.assertEqual((await r.json()).get("detail"), "invite_invalid")
        self._assert_rejected(r, "replayed invite")
        self.assertEqual(r.headers.getall("Set-Cookie", []), [])

        # A fresh code works on the new browser and binds its own device token.
        code_new = self._make_invite()
        r = await self._device_login(code=code_new)
        self.assertEqual(r.status, 200)
        self.assertTrue(Harness.parse_set_cookies(r).get("owu_device"))
        self.assertIsNone(self.harness.store.peek_device_invite(code_new))

        # Another account's device cookie cannot bypass the invite requirement.
        bob = "bob@example.test"
        bob_password = "synthetic-pass-bob"
        self.fake.valid[bob] = bob_password
        self.harness.clear_cookies()
        bob_code = self._make_invite()
        login = await self._device_login(account=bob, password=bob_password, code=bob_code)
        self.assertEqual(login.status, 200)
        bob_device = Harness.parse_set_cookies(login).get("owu_device")
        self.assertTrue(bob_device)
        # Logout bob's session; bob's device cookie remains in this browser, but
        # it must not authorize alice's account.
        await self.harness.post(f"{SELF}/logout", {})
        self.assertEqual(self.harness._cookies.get("owu_device"), bob_device)
        r = await self._device_login()
        self.assertEqual(r.status, 403)
        self.assertEqual((await r.json()).get("detail"), "invite_required")
        self.assertEqual(r.headers.getall("Set-Cookie", []), [])

        # Forged device token is treated as no trust.
        r = await self._device_login(cookie="owu_device=forged-token")
        self.assertEqual(r.status, 403)
        self.assertEqual((await r.json()).get("detail"), "invite_required")
        self.assertEqual(r.headers.getall("Set-Cookie", []), [])

    async def test_newly_registered_account_needs_invite_on_new_device(self):
        # Seed a normal registered account (device_users mapping + native alias)
        # without creating a device trust cookie for the test browser.
        username = "测试账号甲"
        user_password = "synthetic-new-pass-1"
        native_email = dg.native_email_for_username(username)
        self.fake.valid[native_email] = user_password
        seed_code = self._make_invite()
        self.assertIs(
            self.harness.store.complete_device_registration(
                username, native_email, seed_code, "seed-session-token", 600
            ),
            True,
        )
        self.harness.clear_cookies()

        # New device / incognito: password is right, but no device trust yet.
        r = await self._device_login(account=username, password=user_password)
        self.assertEqual(r.status, 403)
        self.assertEqual((await r.json()).get("detail"), "invite_required")
        self.assertEqual(r.headers.getall("Set-Cookie", []), [])

        # Same rule when this account logs in with its native email alias.
        r = await self._device_login(account=native_email, password=user_password)
        self.assertEqual(r.status, 403)
        self.assertEqual((await r.json()).get("detail"), "invite_required")

        code = self._make_invite()
        r = await self._device_login(account=username, password=user_password, code=code)
        self.assertEqual(r.status, 200)
        cookies = Harness.parse_set_cookies(r)
        self.assertTrue(cookies.get("owu_remote_session"))
        self.assertTrue(cookies.get("owu_device"))
        self.assertIsNone(self.harness.store.peek_device_invite(code))
        # Session works against upstream.
        echo = await self.harness.get("/echo", headers={"Accept": "application/json"})
        self.assertEqual(echo.status, 200)

        # Logout then same device/browser: password alone is enough.
        logout = await self.harness.post(f"{SELF}/logout", {})
        self.assertEqual(logout.status, 200)
        r = await self._device_login(account=username, password=user_password)
        self.assertEqual(r.status, 200)
        self.assertTrue(Harness.parse_set_cookies(r).get("owu_remote_session"))

        # Cleared cookies / new browser: needs invite again.
        self.harness.clear_cookies()
        r = await self._device_login(account=username, password=user_password)
        self.assertEqual(r.status, 403)
        self.assertEqual((await r.json()).get("detail"), "invite_required")

    async def test_expired_invite_rejected(self):
        code = self._make_invite(ttl=1)
        await asyncio.sleep(1.2)
        r = await self._device_login(code=code)
        self._assert_rejected(r, "expired invite")

        fresh = self._make_invite()
        r = await self._device_login(code=fresh)
        await self._assert_logged_in(r)

    async def test_universal_code_works_for_any_ordinary_account_once(self):
        bob = "bob@example.test"
        bob_password = "synthetic-pass-bob"
        self.fake.valid[bob] = bob_password
        code = self._make_invite()

        # Wrong password for another account does not consume the invite.
        r = await self._device_login(
            account=bob, password="wrong-synthetic-password", code=code
        )
        self._assert_rejected(r, "wrong password for bob")

        # Any ordinary account can pair its own password with the universal code.
        r = await self._device_login(
            account=bob, password=bob_password, code=code
        )
        await self._assert_logged_in(r)

        # Once consumed by bob, alice cannot reuse the same code.
        self.harness.clear_cookies()
        r = await self._device_login(code=code)
        self._assert_rejected(r, "reused universal code")

    async def test_concurrent_invite_use_has_single_winner(self):
        code = self._make_invite()
        self.fake.delay = 0.15
        r1, r2 = await asyncio.gather(
            self._device_login(code=code),
            self._device_login(code=code),
        )
        responses = [r1, r2]
        successes = [r for r in responses if r.status == 200]
        failures = [r for r in responses if r.status != 200]
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(failures), 1)
        self._assert_rejected(failures[0], "concurrent loser")
        token = Harness.session_token(successes[0])
        self.assertTrue(token)
        self.harness.clear_cookies()
        r = await self.harness.get("/echo", cookie=f"owu_remote_session={token}")
        self.assertEqual(r.status, 200)

    async def test_replayed_invite_rejected(self):
        code = self._make_invite()
        r = await self._device_login(code=code)
        token = await self._assert_logged_in(r)

        r2 = await self._device_login(code=code)
        self._assert_rejected(r2, "replayed invite")

        self.harness.clear_cookies()
        r = await self.harness.get("/echo", cookie=f"owu_remote_session={token}")
        self.assertEqual(r.status, 200)

    async def test_forged_origin_rejected(self):
        code = self._make_invite()
        before = len(self.fake.calls)

        r = await self._device_login(code=code, origin=EVIL_ORIGIN)
        self.assertEqual(r.status, 403)
        self.assertFalse(Harness.session_token(r))
        self.assertEqual(len(self.fake.calls), before)

        r = await self._device_login(code=code, origin=None)
        self.assertEqual(r.status, 403)
        self.assertFalse(Harness.session_token(r))
        self.assertEqual(len(self.fake.calls), before)

        r = await self.harness.get(f"{SELF}/login", origin=EVIL_ORIGIN)
        self.assertEqual(r.status, 403)

        # The forged requests must not consume the invite.
        r = await self._device_login(code=code)
        token = await self._assert_logged_in(r)

        self.harness.clear_cookies()
        r = await self.harness.post(
            f"{SELF}/logout",
            {},
            origin=EVIL_ORIGIN,
            cookie=f"owu_remote_session={token}",
        )
        self.assertEqual(r.status, 403)
        r = await self.harness.get(
            "/echo", cookie=f"owu_remote_session={token}"
        )
        self.assertEqual(r.status, 200)

        with self.assertRaises(WSServerHandshakeError) as ctx:
            await self.harness.ws_connect(
                "/ws",
                cookie=f"owu_remote_session={token}",
                origin=EVIL_ORIGIN,
            )
        self.assertEqual(ctx.exception.status, 403)

    async def test_cookie_isolation_and_native_cookie_relay(self):
        code = self._make_invite()
        r = await self._device_login(code=code)
        self.assertEqual(r.status, 200)
        set_cookies = r.headers.getall("Set-Cookie", [])

        session_raws = [
            c for c in set_cookies if cookie_name(c) == "owu_remote_session"
        ]
        self.assertEqual(len(session_raws), 1)
        flags = cookie_flags(session_raws[0])
        self.assertIn("httponly", flags)
        self.assertIn("samesite=lax", flags)
        self.assertIn("path=/", flags)
        self.assertIn("secure", flags)

        native_raws = [c for c in set_cookies if cookie_name(c) == "owui_native"]
        self.assertEqual(len(native_raws), 1)
        self.assertEqual(
            native_raws[0].split(";", 1)[0].split("=", 1)[1],
            "guest-native-1",
        )

        token = Harness.session_token(r)
        self.assertTrue(token)

        # Browser carries both cookies to the gateway; upstream receives the
        # native cookie but never the gateway session cookie.
        self.harness.clear_cookies()
        r = await self.harness.get(
            "/echo",
            cookie=f"owu_remote_session={token}; owui_native=guest-native-1",
            headers={"Accept": "application/json"},
        )
        self.assertEqual(r.status, 200)
        echo = await r.json()
        upstream_cookie = echo.get("cookie") or ""
        self.assertIn("owui_native=guest-native-1", upstream_cookie)
        self.assertFalse(
            "owu_remote_session" in upstream_cookie or token in upstream_cookie
        )

        # A native upstream cookie alone must never satisfy the gateway.
        self.harness.clear_cookies()
        r = await self.harness.get(
            "/echo", cookie="owui_native=guest-native-1"
        )
        self.assertEqual(r.status, 401)

        # Upstream response cookies are relayed but cannot set/override the
        # gateway's reserved session cookie.
        self.harness.clear_cookies()
        r = await self.harness.get(
            "/cookies", cookie=f"owu_remote_session={token}"
        )
        self.assertEqual(r.status, 200)
        relayed = set(Harness.parse_set_cookies(r).keys())
        self.assertIn("session", relayed)
        self.assertIn("theme", relayed)
        self.assertNotIn("owu_remote_session", relayed)

    async def test_anonymous_api_and_ws_rejected(self):
        self.harness.clear_cookies()
        r = await self.harness.get(
            "/api/v1/models", headers={"Accept": "application/json"}
        )
        self.assertEqual(r.status, 401)

        r = await self.harness.post(
            "/api/v1/chat/completions", {}, origin=None
        )
        self.assertEqual(r.status, 401)

        r = await self.harness.get(
            "/echo", headers={"Accept": "text/html"}
        )
        self.assertEqual(r.status, 302)
        self.assertTrue(
            r.headers.get("Location", "").startswith(f"{SELF}/login?next=")
        )

        with self.assertRaises(WSServerHandshakeError) as ctx:
            await self.harness.ws_connect("/ws")
        self.assertEqual(ctx.exception.status, 401)

        with self.assertRaises(WSServerHandshakeError) as ctx:
            await self.harness.ws_connect(
                "/ws", cookie="owu_remote_session=not-a-valid-session"
            )
        self.assertEqual(ctx.exception.status, 401)

    async def test_logout_revokes_session(self):
        code = self._make_invite()
        r = await self._device_login(code=code)
        token = await self._assert_logged_in(r)

        self.harness.clear_cookies()
        r = await self.harness.post(
            f"{SELF}/logout", {}, cookie=f"owu_remote_session={token}"
        )
        self.assertEqual(r.status, 200)
        cleared = [
            c
            for c in r.headers.getall("Set-Cookie", [])
            if cookie_name(c) == "owu_remote_session"
        ]
        self.assertEqual(len(cleared), 1)
        self.assertIn("max-age=0", cleared[0].lower())

        self.harness.clear_cookies()
        r = await self.harness.get("/echo", cookie=f"owu_remote_session={token}")
        self.assertEqual(r.status, 401)

        # Revoked session gets the login form again, not a redirect.
        r = await self.harness.get(
            f"{SELF}/login", cookie=f"owu_remote_session={token}"
        )
        self.assertEqual(r.status, 200)
        text = await r.text()
        self.assertIn("/__owu_remote/device/login", text)

    async def test_trusted_browser_refresh_keeps_working(self):
        code = self._make_invite()
        r = await self._device_login(code=code)
        token = await self._assert_logged_in(r)
        calls_after_login = len(self.fake.calls)

        self.harness.clear_cookies()
        for _ in range(2):
            r = await self.harness.get(
                "/echo",
                cookie=f"owu_remote_session={token}; owui_native=guest-native-1",
                headers={"Accept": "application/json"},
            )
            self.assertEqual(r.status, 200)

        # Already-trusted browser visiting the login page is redirected home.
        r = await self.harness.get(
            f"{SELF}/login", cookie=f"owu_remote_session={token}"
        )
        self.assertEqual(r.status, 302)
        self.assertEqual(r.headers.get("Location"), "/")

        # Refresh must not re-run upstream sign-in or require a new invite.
        self.assertEqual(len(self.fake.calls), calls_after_login)


class LegacyPasskeyModeTest(unittest.IsolatedAsyncioTestCase):
    async def test_old_passkey_entry_and_session_rejected_in_invite_mode(self):
        h1 = Harness(upstream_port=0)
        await h1.start()
        h2 = None
        orphan_tmp = None
        try:
            self.assertEqual(getattr(h1.cfg, "auth_mode", None), "passkey")

            # Create a real passkey credential + session in default passkey mode.
            va = VirtualAuthenticator(rp_id=h1.cfg.rp_id, origin=PUBLIC_ORIGIN)
            enroll_token = h1.new_enroll_token()
            r = await h1.post(
                f"{SELF}/enroll/options",
                {"token": enroll_token, "label": "legacy"},
            )
            self.assertEqual(r.status, 200)
            data = await r.json()
            credential = va.register(data["options"])
            ev = await h1.post(
                f"{SELF}/enroll/verify",
                {
                    "flow": data["flow"],
                    "credential": credential,
                    "token": enroll_token,
                    "label": "legacy",
                },
            )
            self.assertEqual(ev.status, 200)
            r, _ = await h1.login(va)
            self.assertEqual(r.status, 200)
            old_session = Harness.session_token(r)
            self.assertTrue(old_session)
            r = await h1.get("/echo", cookie=f"owu_remote_session={old_session}")
            self.assertEqual(r.status, 200)

            # Start an invite-mode gateway against the same state dir/upstream.
            h2 = Harness(
                env_extra={
                    "OWU_REMOTE_AUTH_MODE": "invite",
                    "OWU_REMOTE_LOG_LEVEL": "WARNING",
                },
                upstream_port=h1.internal_upstream.port,
            )
            orphan_tmp = h2.tmp
            h2.tmp = h1.tmp
            await h2.start()
            self.assertEqual(getattr(h2.cfg, "auth_mode", None), "invite")

            # Old passkey session must not authenticate in invite mode.
            h2.clear_cookies()
            r = await h2.get(
                "/echo",
                cookie=f"owu_remote_session={old_session}",
                headers={"Accept": "application/json"},
            )
            self.assertEqual(r.status, 401)
            r = await h2.get(
                "/echo",
                cookie=f"owu_remote_session={old_session}",
                headers={"Accept": "text/html"},
            )
            self.assertEqual(r.status, 302)
            self.assertTrue(
                r.headers.get("Location", "").startswith(f"{SELF}/login?next=")
            )

            # Old passkey login/enrollment entry points stay unavailable even
            # though a passkey credential exists in the shared state dir.
            r = await h2.post(f"{SELF}/auth/options", {"next": "/"})
            self._assert_entry_disabled(r, "auth/options")
            r = await h2.post(
                f"{SELF}/auth/verify",
                {"flow": "synthetic-flow", "credential": {"id": "x", "rawId": "x"}},
            )
            self._assert_entry_disabled(r, "auth/verify")
            r = await h2.get(f"{SELF}/enroll")
            self.assertNotEqual(r.status, 200)
            r = await h2.post(
                f"{SELF}/enroll/options",
                {"token": h2.store.create_enroll_token(600), "label": "x"},
            )
            self._assert_entry_disabled(r, "enroll/options")

            # New invite-mode login still works in this mode.
            fake = FakeDeviceSignIn({"new@example.test": "synthetic-new-pass"})
            install_fake_sign_in(self, fake)
            code = h2.store.create_device_invite(ttl=600)
            r = await h2.post(
                f"{SELF}/device/login",
                {
                    "account": "new@example.test",
                    "password": "synthetic-new-pass",
                    "code": code,
                },
            )
            self.assertEqual(r.status, 200)
            new_session = Harness.session_token(r)
            self.assertTrue(new_session)
            h2.clear_cookies()
            r = await h2.get(
                "/echo", cookie=f"owu_remote_session={new_session}"
            )
            self.assertEqual(r.status, 200)
        finally:
            if h2 is not None:
                await h2.stop()
            if orphan_tmp:
                shutil.rmtree(orphan_tmp, ignore_errors=True)
            await h1.stop()

    def _assert_entry_disabled(self, resp, context=""):
        self.assertGreaterEqual(resp.status, 400, context)
        self.assertLess(resp.status, 500, context)
        self.assertFalse(Harness.parse_set_cookies(resp).get("owu_remote_flow"))
        self.assertFalse(Harness.session_token(resp))


class DefaultPasskeyModeTest(unittest.IsolatedAsyncioTestCase):
    async def test_default_mode_keeps_passkey_page(self):
        h = Harness(upstream_port=0)
        await h.start()
        try:
            self.assertEqual(getattr(h.cfg, "auth_mode", None), "passkey")
            r = await h.get(f"{SELF}/login")
            self.assertEqual(r.status, 200)
            text = await r.text()
            self.assertIn("Passkey", text)
            self.assertNotIn("/__owu_remote/device/login", text)
        finally:
            await h.stop()


class DeviceLoginPayloadTest(unittest.TestCase):
    """Unit coverage for the relaxed login payload parser."""

    def _json(self, payload):
        import json

        return dg.parse_device_login_payload(json.dumps(payload).encode("utf-8"))

    def test_account_password_only_accepted(self):
        self.assertEqual(
            self._json({"account": "Alice@Example.test", "password": "pw"}),
            ("alice@example.test", "pw", ""),
        )
        self.assertEqual(
            self._json({"account": "张三", "password": "pw"}),
            ("张三", "pw", ""),
        )

    def test_optional_and_blank_code_normalizes(self):
        self.assertEqual(
            self._json({"account": "alice@example.test", "password": "pw", "code": "  "}),
            ("alice@example.test", "pw", ""),
        )
        self.assertEqual(
            self._json({"account": "alice@example.test", "password": "pw", "code": " CODE-1 "}),
            ("alice@example.test", "pw", "CODE-1"),
        )

    def test_invalid_shapes_rejected(self):
        bad = [
            None,
            [],
            {"password": "pw"},
            {"account": "alice@example.test"},
            {"account": "alice@example.test", "password": "pw", "extra": "x"},
            {"account": "alice@example.test", "password": "pw", "code": None},
            {"account": "alice@example.test", "password": "pw", "code": 123},
            {"account": "alice@example.test", "password": "pw", "code": "bad code"},
            {"account": "alice@example.test", "password": ""},
            {"account": "bad@@example.test", "password": "pw"},
            {"account": "a", "password": "pw"},
        ]
        for payload in bad:
            self.assertIsNone(self._json(payload), f"payload should be rejected: {payload!r}")


class DevicePageMarkupTest(unittest.TestCase):
    """Static checks for the self-contained device page JS/HTML contract."""

    @classmethod
    def setUpClass(cls):
        from owu_remote import device_page

        cls.html = device_page.device_login_page("/")
        cls.notice = device_page.session_notice_page()

    def test_login_defaults_to_credentials_and_hides_invite_step(self):
        self.assertIn('id="login-step-credentials"', self.html)
        self.assertIn('id="login-step-invite" class="step" hidden', self.html)
        self.assertIn('id="login-step-invite"', self.html)
        # The invite code input lives only in the hidden second step, not required.
        invite_idx = self.html.index('id="login-step-invite"')
        code_idx = self.html.index('id="code"')
        self.assertGreater(code_idx, invite_idx)
        code_tag = self.html[code_idx : self.html.index(">", code_idx)]
        self.assertNotIn("required", code_tag)
        # Default login POST sends only account + password.
        self.assertIn("account: accountValue,", self.html)
        self.assertIn("password: passwordValue", self.html)

    def test_frontend_invite_required_flow_and_back_button(self):
        self.assertIn("'invite_required'", self.html)
        self.assertIn("'invite_invalid'", self.html)
        self.assertIn("新设备验证", self.html)
        self.assertIn("返回上一步", self.html)
        self.assertIn("showInviteStep()", self.html)
        self.assertIn("backToCredentials()", self.html)
        self.assertIn("pendingPassword", self.html)
        # Password only kept in JS memory, never persisted/logged/URL.
        self.assertNotIn("localStorage", self.html)
        self.assertNotIn("sessionStorage", self.html)
        self.assertNotIn("document.cookie", self.html)
        self.assertNotIn("console.log", self.html)
        self.assertNotIn("password=", self.html)
        # Success path still replaces location with '/'.
        self.assertIn("location.replace('/')", self.html)

    def test_fetch_timeout_and_busy_recovery(self):
        self.assertIn("AbortController", self.html)
        self.assertIn("REQUEST_TIMEOUT_MS = 25000", self.html)
        self.assertIn("setTimeout(function () { controller.abort(); }, REQUEST_TIMEOUT_MS)", self.html)
        self.assertIn("clearTimeout(timer)", self.html)
        self.assertIn("signal: controller.signal", self.html)
        self.assertIn("网络超时，请重试。", self.html)
        self.assertIn("isTimeoutError", self.html)
        self.assertIn("setRegisterBusy(false)", self.html)
        self.assertIn("setLoginBusy(false)", self.html)
        self.assertIn("注册并登录", self.html)
        self.assertIn("注册中…", self.html)
        # No stale invite-code requirement on the default login form.
        self.assertNotIn("请完整填写用户名或邮箱、密码和新设备邀请码", self.html)

    def test_session_notice_page_has_logout_and_hint(self):
        self.assertIn("当前浏览器已登录普通账号", self.notice)
        self.assertIn("请点击退出或使用无痕窗口 / 另一浏览器打开管理员页", self.notice)
        self.assertIn("退出当前账号", self.notice)
        self.assertIn("/__owu_remote/logout", self.notice)
        self.assertIn("location.replace('/__owu_remote/manage')", self.notice)
        self.assertNotIn("生成邀请码", self.notice)


if __name__ == "__main__":
    unittest.main()