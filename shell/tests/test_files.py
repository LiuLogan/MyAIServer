"""Offline tests for file upload, download and ownership."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import aiohttp
from aiohttp.test_utils import TestServer

from owu_shell.app import create_app
from owu_shell.config import Config

from tests.fake_openwebui import FakeOpenWebUI


class FilesRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.fake = FakeOpenWebUI()
        self.fake_server = TestServer(self.fake.make_app())
        await self.fake_server.start_server()
        self.cfg = Config(
            upstream=str(self.fake_server.make_url("")).rstrip("/"),
            listen_host="127.0.0.1",
            listen_port=0,
            data_dir=Path(self.tmp.name),
            admin_email=self.fake.admin_email,
            admin_password=self.fake.admin_password,
            cookie_secure=False,
        )
        self.shell_server = TestServer(create_app(self.cfg))
        await self.shell_server.start_server()
        self.base = str(self.shell_server.make_url("")).rstrip("/")
        self.session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))

    async def asyncTearDown(self) -> None:
        await self.session.close()
        await self.shell_server.close()
        await self.fake_server.close()
        self.tmp.cleanup()

    async def test_upload_download_roundtrip(self) -> None:
        await self.session.post(
            f"{self.base}/api/register", json={"username": "alice", "password": "alice-pw"}
        )
        form = aiohttp.FormData()
        form.add_field("file", b"hello bytes", filename="note.txt", content_type="text/plain")
        upload = await self.session.post(f"{self.base}/api/files", data=form)
        self.assertEqual(upload.status, 201)
        file_id = (await upload.json())["file"]["id"]

        download = await self.session.get(f"{self.base}/api/files/{file_id}")
        self.assertEqual(download.status, 200)
        self.assertEqual(await download.read(), b"hello bytes")

    async def test_cross_user_download_is_404(self) -> None:
        await self.session.post(
            f"{self.base}/api/register", json={"username": "alice", "password": "alice-pw"}
        )
        form = aiohttp.FormData()
        form.add_field("file", b"secret", filename="s.txt", content_type="text/plain")
        upload = await self.session.post(f"{self.base}/api/files", data=form)
        file_id = (await upload.json())["file"]["id"]

        bob = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
        try:
            await bob.post(
                f"{self.base}/api/register", json={"username": "bob", "password": "bob-pw"}
            )
            response = await bob.get(f"{self.base}/api/files/{file_id}")
            self.assertEqual(response.status, 404)
        finally:
            await bob.close()

    async def test_unauthorized_upload_is_401(self) -> None:
        anonymous = aiohttp.ClientSession()
        try:
            form = aiohttp.FormData()
            form.add_field("file", b"x", filename="x.txt")
            response = await anonymous.post(f"{self.base}/api/files", data=form)
            self.assertEqual(response.status, 401)
        finally:
            await anonymous.close()


if __name__ == "__main__":
    unittest.main()
