"""Synthetic tests for /__owu_remote/device/register + orphan adoption.

Uses the HTTPS-public-origin Harness (loopback mock upstream). Native sign-in
returns non-Secure cookies like production (WEBUI_*_COOKIE_SECURE=false); the
gateway must accept them from the trusted loopback upstream and harden them
with Secure before returning them to the browser.
"""

from __future__ import annotations

import unittest
from unittest import mock

from harness import Harness, SELF
from owu_remote.device_gateway import native_email_for_username

NS_TOKEN_COOKIE = "token=header.payload.sig; HttpOnly; Path=/; SameSite=lax"
NS_REFRESH_COOKIE = (
    "refresh_token=refresh.sig; Path=/api/v1/auths; HttpOnly; SameSite=Lax"
)
NS_DEVICE_COOKIE = (
    "device_cookie=device.sig; HttpOnly; Path=/api/v1/auths/signin; "
    "SameSite=lax; Max-Age=31536000"
)
NATIVE_COOKIES = [NS_TOKEN_COOKIE, NS_REFRESH_COOKIE, NS_DEVICE_COOKIE]


class FakeSignIn:
    def __init__(self, valid):
        self.valid = dict(valid)
        self.calls = []

    async def __call__(self, request, account, password):
        self.calls.append((account, password))
        if self.valid.get(account) == password:
            return list(NATIVE_COOKIES)
        return []


def cookie_name(raw: str) -> str:
    return raw.split(";", 1)[0].split("=", 1)[0].strip()


def cookie_flags(raw: str) -> set[str]:
    return {part.strip().lower() for part in raw.split(";")[1:] if part.strip()}


class DeviceRegisterTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.harness = Harness(
            env_extra={
                "OWU_REMOTE_AUTH_MODE": "invite",
                "OWU_REMOTE_PROVISION_SOCKET": "/tmp/owu-register-test-fake.sock",
                "OWU_REMOTE_LOG_LEVEL": "ERROR",
            },
            upstream_port=0,
        )
        await self.harness.start()
        self.username = "测试用户甲"
        self.password = "Synth-Pass-123456"
        self.email = native_email_for_username(self.username)
        self.sign_in = FakeSignIn({self.email: self.password})
        patcher = mock.patch("owu_remote.device_signin.sign_in", self.sign_in)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def asyncTearDown(self):
        self.harness.clear_cookies()
        await self.harness.stop()

    def set_provision(self, result):
        patcher = mock.patch(
            "owu_remote.app._provision_native_user",
            new=mock.AsyncMock(return_value=result),
        )
        prov = patcher.start()
        self.addCleanup(patcher.stop)
        return prov

    async def register(self, *, username=None, password=None, code=None):
        return await self.harness.post(
            f"{SELF}/device/register",
            {
                "username": self.username if username is None else username,
                "password": self.password if password is None else password,
                "code": code,
            },
        )

    def assert_secure_relay_cookies(self, resp):
        raws = resp.headers.getall("Set-Cookie", [])
        by_name = {cookie_name(c): c for c in raws}
        for name in (
            "owu_remote_session",
            "owu_device",
            "token",
            "refresh_token",
            "device_cookie",
        ):
            self.assertIn(name, by_name)
            flags = cookie_flags(by_name[name])
            self.assertIn("secure", flags, name)
            self.assertIn("httponly", flags, name)
        session_flags = cookie_flags(by_name["owu_remote_session"])
        self.assertIn("samesite=lax", session_flags)
        self.assertIn("path=/", session_flags)
        device_flags = cookie_flags(by_name["owu_device"])
        self.assertIn("samesite=lax", device_flags)
        self.assertIn("path=/", device_flags)
        self.assertIn("max-age=15552000", device_flags)

    async def test_register_binds_device_trust_for_same_browser(self):
        self.set_provision("ok")
        code = self.harness.store.create_device_invite(ttl=600)
        r = await self.register(code=code)
        self.assertEqual(r.status, 200)
        device_token = Harness.parse_set_cookies(r).get("owu_device")
        self.assertTrue(device_token)
        self.assertIs(
            self.harness.store.device_trust_valid(self.email, device_token), True
        )
        self.harness.clear_cookies()

        # New browser / cleared cookies: password-only login needs an invite.
        no_code = await self.harness.post(
            f"{SELF}/device/login",
            {"account": self.username, "password": self.password},
        )
        self.assertEqual(no_code.status, 403)
        self.assertEqual((await no_code.json()).get("detail"), "invite_required")
        self.assertEqual(no_code.headers.getall("Set-Cookie", []), [])

        # Same browser after logout (device cookie retained): password-only works.
        code2 = self.harness.store.create_device_invite(ttl=600)
        login = await self.harness.post(
            f"{SELF}/device/login",
            {"account": self.username, "password": self.password, "code": code2},
        )
        self.assertEqual(login.status, 200)
        self.assertIsNone(self.harness.store.peek_device_invite(code2))
        device2 = Harness.parse_set_cookies(login).get("owu_device")
        self.assertTrue(device2)
        self.harness.clear_cookies()
        # Simulate same browser retaining only the device trust cookie.
        login_same = await self.harness.post(
            f"{SELF}/device/login",
            {"account": self.username, "password": self.password},
            cookie=f"owu_device={device2}",
        )
        self.assertEqual(login_same.status, 200)
        self.assertTrue(Harness.session_token(login_same))

    async def test_register_creates_mapping_session_and_secure_cookies(self):
        prov = self.set_provision("ok")
        code = self.harness.store.create_device_invite(remark="给甲", ttl=600)
        r = await self.register(code=code)
        self.assertEqual(r.status, 200)
        self.assertEqual(await r.json(), {"ok": True})
        self.assert_secure_relay_cookies(r)
        prov.assert_awaited_once()
        args = prov.await_args.args
        self.assertEqual(args[1], self.email)
        self.assertEqual(args[2], self.username)
        mapping = self.harness.store.get_device_user(self.username)
        self.assertIsNotNone(mapping)
        self.assertEqual(mapping["native_email"], self.email)
        self.assertEqual(mapping["remark"], "给甲")
        self.assertIsNone(self.harness.store.peek_device_invite(code))
        history = self.harness.store.list_device_invites()
        self.assertTrue(
            any(
                h["remark"] == "给甲"
                and h["used_account"] == self.username
                and h["status"] == "used"
                for h in history
            )
        )

    async def test_orphan_native_alias_claimed_with_proven_password(self):
        self.set_provision("conflict")
        code = self.harness.store.create_device_invite(remark="孤儿认领", ttl=600)
        r = await self.register(code=code)
        self.assertEqual(r.status, 200)
        self.assert_secure_relay_cookies(r)
        mapping = self.harness.store.get_device_user(self.username)
        self.assertIsNotNone(mapping)
        self.assertEqual(mapping["native_email"], self.email)
        self.assertEqual(mapping["remark"], "孤儿认领")
        self.assertIsNone(self.harness.store.peek_device_invite(code))
        self.assertEqual(len(self.sign_in.calls), 1)

    async def test_orphan_claim_wrong_password_stays_taken_and_keeps_invite(self):
        self.set_provision("conflict")
        self.sign_in.valid.clear()
        code = self.harness.store.create_device_invite(ttl=600)
        r = await self.register(password="Wrong-Pass-999999", code=code)
        self.assertEqual(r.status, 409)
        self.assertEqual((await r.json()).get("detail"), "username_taken")
        self.assertIsNone(self.harness.store.get_device_user(self.username))
        self.assertIsNotNone(self.harness.store.peek_device_invite(code))
        self.assertEqual(len(self.sign_in.calls), 1)
        self.assertIsNone(Harness.session_token(r))
        self.assertNotIn("token", Harness.parse_set_cookies(r))

    async def test_password_rejection_is_422_and_does_not_burn_invite(self):
        prov = self.set_provision("invalid")
        code = self.harness.store.create_device_invite(ttl=600)
        r = await self.register(password="x" * 80, code=code)
        self.assertEqual(r.status, 422)
        self.assertEqual((await r.json()).get("detail"), "password_invalid")
        self.assertIsNotNone(self.harness.store.peek_device_invite(code))
        self.assertIsNone(self.harness.store.get_device_user(self.username))
        self.assertEqual(len(self.sign_in.calls), 0)
        self.assertEqual(prov.await_count, 1)

        # The same invite can still be used with an acceptable password.
        self.set_provision("ok")
        r = await self.register(code=code)
        self.assertEqual(r.status, 200)

    async def test_provision_unavailable_is_503_and_keeps_invite(self):
        self.set_provision("unavailable")
        code = self.harness.store.create_device_invite(ttl=600)
        r = await self.register(code=code)
        self.assertEqual(r.status, 503)
        self.assertEqual((await r.json()).get("detail"), "registration_unavailable")
        self.assertIsNotNone(self.harness.store.peek_device_invite(code))
        self.assertEqual(len(self.sign_in.calls), 0)

    async def test_duplicate_mapped_username_rejected_without_overwrite(self):
        self.set_provision("ok")
        code1 = self.harness.store.create_device_invite(remark="first", ttl=600)
        r = await self.register(code=code1)
        self.assertEqual(r.status, 200)
        self.harness.clear_cookies()

        prov2 = self.set_provision("ok")
        code2 = self.harness.store.create_device_invite(remark="second", ttl=600)
        r = await self.register(password="Another-Pass-999", code=code2)
        self.assertEqual(r.status, 409)
        self.assertEqual((await r.json()).get("detail"), "username_taken")
        self.assertIsNotNone(self.harness.store.peek_device_invite(code2))
        prov2.assert_not_awaited()
        mapping = self.harness.store.get_device_user(self.username)
        self.assertEqual(mapping["remark"], "first")

    async def test_post_provision_signin_failure_recovers_by_adoption(self):
        # First attempt creates the native alias but sign-in fails -> orphan.
        prov = self.set_provision("ok")
        self.sign_in.valid.clear()
        code = self.harness.store.create_device_invite(ttl=600)
        r = await self.register(code=code)
        self.assertEqual(r.status, 503)
        self.assertIsNone(self.harness.store.get_device_user(self.username))
        self.assertIsNotNone(self.harness.store.peek_device_invite(code))

        # Retry: native reports duplicate email; same password proves ownership.
        prov.return_value = "conflict"
        self.sign_in.valid[self.email] = self.password
        r = await self.register(code=code)
        self.assertEqual(r.status, 200)
        self.assert_secure_relay_cookies(r)
        mapping = self.harness.store.get_device_user(self.username)
        self.assertIsNotNone(mapping)
        self.assertEqual(mapping["native_email"], self.email)
        self.assertIsNone(self.harness.store.peek_device_invite(code))


if __name__ == "__main__":
    unittest.main()