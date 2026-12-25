"""C3 extra proxy coverage: request-body limits at the boundary, upstream
status/HEAD/204 passthrough, SSE header preservation and frame order, and
read-timeout mapping.

These fill gaps left by ``test_proxy.py``: the existing 413 test only asserts
the status for one oversized declared body; it does not prove the upstream was
not reached, does not cover chunked (no Content-Length) overflow, the exact
boundary, 5xx/204/HEAD passthrough, response header preservation on the SSE
path, or the 504 read-timeout branch.
"""

from __future__ import annotations

import unittest

from harness import BaseGatewayTest, Harness, PUBLIC_ORIGIN
from c3_helpers import enroll_and_login, start_extra_upstream
from owu_remote.config import Config  # noqa: E402


class ConfigDefaultBodyTest(unittest.TestCase):
    def test_default_max_body_is_22_mib(self):
        # Documented upstream budget is 10MB x 2 + multipart headroom; the
        # gateway's own configured ceiling is the 22 MiB constant below.
        cfg = Config.from_env({})
        self.assertEqual(cfg.max_body, 23_068_672)
        self.assertEqual(cfg.max_body, 22 * 1024 * 1024)


class BodyLimitExtraTest(unittest.IsolatedAsyncioTestCase):
    """Boundaries around ``OWU_REMOTE_MAX_BODY`` (1024 bytes in this harness)."""

    async def asyncSetUp(self):
        self.recorder: dict = {}
        self.upstream = await start_extra_upstream(self.recorder)
        self.harness = Harness(
            env_extra={"OWU_REMOTE_MAX_BODY": "1024"},
            upstream_port=self.upstream.port,
        )
        await self.harness.start()
        _, self.session = await enroll_and_login(self.harness)

    async def asyncTearDown(self):
        await self.harness.stop()
        await self.upstream.close()

    def _auth_headers(self) -> dict[str, str]:
        return {
            "Origin": PUBLIC_ORIGIN,
            "Cookie": f"owu_remote_session={self.session}",
        }

    async def test_declared_content_length_over_limit_not_forwarded(self):
        # Declared Content-Length already exceeds the limit: 413 must be answered
        # before the gateway opens any connection to the upstream.
        resp = await self.harness.client.post(
            "/record",
            data=b"z" * 1200,
            headers=self._auth_headers(),
        )
        self.assertEqual(resp.status, 413)
        self.assertNotIn(
            "body_len", self.recorder, "oversized request must not reach the upstream"
        )

    async def test_chunked_upload_over_limit_aborted_413(self):
        # No Content-Length: the gateway counts streamed chunks and aborts once
        # the running total exceeds the limit. The upstream must not receive a
        # complete body.
        async def streamed():
            for _ in range(20):
                yield b"x" * 256  # 5120 bytes total, sent chunked

        resp = await self.harness.client.post(
            "/record",
            data=streamed(),
            headers=self._auth_headers(),
        )
        self.assertEqual(resp.status, 413)
        # Whatever reached the upstream is a partial body at most, never the
        # full 5120 bytes.
        self.assertLess(self.recorder.get("body_len", 0), 1024)

    async def test_body_exactly_at_limit_is_accepted(self):
        # count > max_body rejects; count == max_body is still allowed.
        resp = await self.harness.client.post(
            "/record",
            data=b"y" * 1024,
            headers=self._auth_headers(),
        )
        self.assertEqual(resp.status, 200)
        self.assertEqual(self.recorder.get("body_len"), 1024)

    async def test_small_body_passes_normal_path(self):
        resp = await self.harness.client.post(
            "/record",
            data=b"hello",
            headers=self._auth_headers(),
        )
        self.assertEqual(resp.status, 200)
        self.assertEqual(self.recorder.get("body"), b"hello")


class UpstreamStatusPassthroughTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.recorder: dict = {}
        self.upstream = await start_extra_upstream(self.recorder)
        self.harness = Harness(upstream_port=self.upstream.port)
        await self.harness.start()
        _, self.session = await enroll_and_login(self.harness)

    async def asyncTearDown(self):
        await self.harness.stop()
        await self.upstream.close()

    def _auth_headers(self) -> dict[str, str]:
        return {
            "Origin": PUBLIC_ORIGIN,
            "Cookie": f"owu_remote_session={self.session}",
        }

    async def test_upstream_5xx_status_and_body_relayed(self):
        # An upstream-originated 500 is relayed as 500, not wrapped into the
        # gateway's own 502 "upstream unavailable".
        resp = await self.harness.client.get(
            "/status500", headers=self._auth_headers()
        )
        self.assertEqual(resp.status, 500)
        self.assertEqual(await resp.text(), "boom-500")

    async def test_204_no_content_relayed_empty(self):
        resp = await self.harness.client.get(
            "/status204", headers=self._auth_headers()
        )
        self.assertEqual(resp.status, 204)
        self.assertEqual(await resp.read(), b"")

    async def test_head_request_passthrough_no_body(self):
        resp = await self.harness.client.head(
            "/head", headers=self._auth_headers()
        )
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.headers.get("X-Up-Head"), "present")
        self.assertEqual(await resp.read(), b"")


class ReadTimeoutExtraTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.upstream = await start_extra_upstream()
        self.harness = Harness(
            env_extra={"OWU_REMOTE_UPSTREAM_TIMEOUT": "1"},
            upstream_port=self.upstream.port,
        )
        await self.harness.start()
        _, self.session = await enroll_and_login(self.harness)

    async def asyncTearDown(self):
        await self.harness.stop()
        await self.upstream.close()

    async def test_slow_upstream_maps_to_504(self):
        resp = await self.harness.client.get(
            "/slow",
            headers={
                "Origin": PUBLIC_ORIGIN,
                "Cookie": f"owu_remote_session={self.session}",
            },
        )
        self.assertEqual(resp.status, 504)


class ExtraStreamTest(BaseGatewayTest):
    async def test_sse_headers_kept_and_frames_in_order(self):
        await self.enroll_and_login()
        resp = await self.harness.get("/events")
        self.assertEqual(resp.status, 200)
        # Response headers advertised by the upstream must survive the proxy.
        self.assertEqual(resp.headers["Content-Type"], "text/event-stream")
        self.assertEqual(resp.headers["Cache-Control"], "no-cache")

        received: list[str] = []
        async for chunk in resp.content.iter_chunked(1024):
            received.append(chunk.decode("utf-8"))
        body = "".join(received)
        self.assertEqual(
            body,
            "data: chunk-0\n\ndata: chunk-1\n\ndata: chunk-2\n\n",
        )
        first = body.index("chunk-0")
        second = body.index("chunk-1")
        third = body.index("chunk-2")
        self.assertLess(first, second)
        self.assertLess(second, third)


if __name__ == "__main__":
    unittest.main()
