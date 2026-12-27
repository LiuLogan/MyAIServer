"""Synthetic tests for provision_server NativeAdmin error classification."""

from __future__ import annotations

import asyncio
import importlib.util
import os
import tempfile
import unittest

from aiohttp import web
from aiohttp.test_utils import TestServer

_SCRIPT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "scripts", "provision_server.py")
)
_spec = importlib.util.spec_from_file_location("owu_provision_server_test", _SCRIPT)
ps = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ps)

ADMIN_EMAIL = "admin@example.test"
ADMIN_PASSWORD = "synthetic-admin-pass"
EMAIL = "owu-zhangsan@owu.local"
NAME = "张三"
PASSWORD = "Synthetic-Pass-123456"
EMAIL_TAKEN_DETAIL = (
    "Uh-oh! This email is already registered. Sign in with your existing "
    "account or choose another email to start anew."
)
PASSWORD_DETAIL = (
    "Uh-oh! The password you entered is too long. Please make sure your "
    "password is less than 72 bytes long."
)


class FakeNative:
    def __init__(self) -> None:
        self.add_status = 200
        self.add_detail = ""
        self.add_role = "user"
        self.add_401_once = False
        self.add_calls = 0
        self.signin_calls = 0

    async def signin(self, request: web.Request) -> web.Response:
        self.signin_calls += 1
        body = await request.json()
        if body.get("email") == ADMIN_EMAIL and body.get("password") == ADMIN_PASSWORD:
            return web.json_response({"token": "synthetic-admin-token", "role": "admin"})
        return web.json_response({"detail": "invalid credentials"}, status=401)

    async def add(self, request: web.Request) -> web.Response:
        self.add_calls += 1
        if request.headers.get("Authorization") != "Bearer synthetic-admin-token":
            return web.json_response({"detail": "Unauthorized"}, status=401)
        if self.add_401_once:
            self.add_401_once = False
            return web.json_response({"detail": "Unauthorized"}, status=401)
        body = await request.json()
        if self.add_status != 200:
            return web.json_response({"detail": self.add_detail}, status=self.add_status)
        return web.json_response(
            {
                "id": "u1",
                "email": body.get("email"),
                "name": body.get("name"),
                "role": self.add_role,
            },
            status=self.add_status,
        )


class ProvisionServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.fake = FakeNative()
        app = web.Application()
        app.router.add_post("/api/v1/auths/signin", self.fake.signin)
        app.router.add_post("/api/v1/auths/add", self.fake.add)
        self.server = TestServer(app)
        await self.server.start_server()
        fd, self.pwfile = tempfile.mkstemp(prefix="owu-prov-pw-", dir="/tmp")
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(ADMIN_PASSWORD)
        self.admin = ps.NativeAdmin(
            str(self.server.make_url("")).rstrip("/"), ADMIN_EMAIL, self.pwfile
        )
        self.prov = ps.Provisioner(self.admin)

    async def asyncTearDown(self) -> None:
        await self.server.close()
        try:
            os.unlink(self.pwfile)
        except OSError:
            pass

    async def call(self, **overrides):
        body = {"email": EMAIL, "name": NAME, "password": PASSWORD}
        body.update(overrides)
        return await asyncio.to_thread(self.prov.handle_create, body)

    async def test_create_success(self):
        status, payload = await self.call()
        self.assertEqual(status, 200)
        self.assertTrue(payload.get("ok"))
        self.assertEqual(payload["user"]["email"], EMAIL)
        self.assertEqual(payload["user"]["role"], "user")

    async def test_duplicate_email_detail_maps_to_conflict(self):
        self.fake.add_status = 400
        self.fake.add_detail = EMAIL_TAKEN_DETAIL
        status, payload = await self.call()
        self.assertEqual(status, 409)
        self.assertEqual(payload.get("error"), "email_exists")

    async def test_password_rejection_is_not_reported_as_conflict(self):
        self.fake.add_status = 400
        self.fake.add_detail = PASSWORD_DETAIL
        status, payload = await self.call()
        self.assertEqual(status, 422)
        self.assertEqual(payload.get("error"), "password_invalid")

    async def test_other_400_is_not_reported_as_email_conflict(self):
        self.fake.add_status = 400
        self.fake.add_detail = "The email format you entered is invalid."
        status, payload = await self.call()
        self.assertEqual(status, 422)
        self.assertEqual(payload.get("error"), "native_rejected")

    async def test_422_and_upstream_errors(self):
        self.fake.add_status = 422
        status, payload = await self.call()
        self.assertEqual(status, 422)
        self.assertEqual(payload.get("error"), "native_rejected")
        self.fake.add_status = 500
        status, payload = await self.call()
        self.assertEqual(status, 503)
        self.assertEqual(payload.get("error"), "upstream_unavailable")

    async def test_401_refreshes_admin_session_once(self):
        self.fake.add_401_once = True
        status, payload = await self.call()
        self.assertEqual(status, 200)
        self.assertTrue(payload.get("ok"))
        self.assertGreaterEqual(self.fake.signin_calls, 2)

    async def test_payload_validation_rejects_before_native_call(self):
        status, payload = await self.call(email="bad@example.com")
        self.assertEqual(status, 400)
        self.assertEqual(payload.get("error"), "invalid_email_alias")
        status, payload = await self.call(password="short")
        self.assertEqual(status, 422)
        self.assertEqual(payload.get("error"), "invalid_password")
        status, payload = await self.call(name="x")
        self.assertEqual(status, 400)
        self.assertEqual(payload.get("error"), "invalid_name")
        status, payload = await self.call(extra="x")
        self.assertEqual(status, 400)
        self.assertEqual(payload.get("error"), "invalid_request")
        self.assertEqual(self.fake.add_calls, 0)


if __name__ == "__main__":
    unittest.main()