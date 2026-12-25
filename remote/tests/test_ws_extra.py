"""C3 extra WebSocket coverage.

Gaps left by ``test_ws.py`` / ``gateway/tests/test_websocket.py``: the existing
echo tests round-trip a single text and one binary frame, and the close
propagation test only covers the client closing first. This module adds
multi-frame ordering, a large text frame, and upstream-initiated close
propagation to the client.
"""

from __future__ import annotations

import unittest

from aiohttp import WSMsgType

from harness import BaseGatewayTest, Harness
from c3_helpers import enroll_and_login, start_extra_upstream


class ExtraWsEchoTest(BaseGatewayTest):
    async def test_multi_frame_text_order_preserved(self):
        await self.enroll_and_login()
        ws = await self.harness.ws_connect("/ws")
        try:
            frames = ["frame-1", "frame-2", "frame-3"]
            for frame in frames:
                await ws.send_str(frame)
            for expected in frames:
                msg = await ws.receive()
                self.assertEqual(msg.type, WSMsgType.TEXT)
                self.assertEqual(msg.data, expected)
        finally:
            await ws.close()

    async def test_large_text_frame_round_trip(self):
        await self.enroll_and_login()
        ws = await self.harness.ws_connect("/ws")
        try:
            payload = "大" * 32768  # ~96 KB UTF-8, well under the frame cap
            await ws.send_str(payload)
            msg = await ws.receive()
            self.assertEqual(msg.type, WSMsgType.TEXT)
            self.assertEqual(msg.data, payload)
        finally:
            await ws.close()

class UpstreamClosePropagationTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.recorder: dict = {}
        self.upstream = await start_extra_upstream(self.recorder)
        self.harness = Harness(upstream_port=self.upstream.port)
        await self.harness.start()
        _, self.session = await enroll_and_login(self.harness)

    async def asyncTearDown(self):
        await self.harness.stop()
        await self.upstream.close()

    async def test_upstream_close_reaches_client(self):
        ws = await self.harness.ws_connect(
            "/ws-close", cookie=f"owu_remote_session={self.session}"
        )
        msg = await ws.receive()
        self.assertEqual(msg.type, WSMsgType.TEXT)
        self.assertEqual(msg.data, "bye-from-upstream")

        msg = await ws.receive()
        self.assertIn(msg.type, (WSMsgType.CLOSE, WSMsgType.CLOSED))
        self.assertTrue(ws.closed)


if __name__ == "__main__":
    unittest.main()
