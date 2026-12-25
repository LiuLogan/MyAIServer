"""WebSocket proxy: text/binary echo, close propagation, auth and policy guards."""

from __future__ import annotations

import unittest

from aiohttp import WSServerHandshakeError, WSMsgType

from harness import BaseGatewayTest, PUBLIC_ORIGIN, EVIL_ORIGIN


class WebSocketProxyTest(BaseGatewayTest):
    async def test_echo_text_and_binary(self):
        await self.enroll_and_login()
        ws = await self.harness.ws_connect("/ws")
        await ws.send_str("hello-owu")
        msg = await ws.receive()
        self.assertEqual(msg.type, WSMsgType.TEXT)
        self.assertEqual(msg.data, "hello-owu")

        await ws.send_bytes(b"\x01\x02\x03")
        msg = await ws.receive()
        self.assertEqual(msg.type, WSMsgType.BINARY)
        self.assertEqual(msg.data, b"\x01\x02\x03")
        await ws.close(code=1000)

    async def test_close_propagated(self):
        await self.enroll_and_login()
        ws = await self.harness.ws_connect("/ws")
        await ws.send_str("ping")
        msg = await ws.receive()
        self.assertEqual(msg.data, "ping")
        await ws.close(code=1001, message=b"bye")
        # Close handshake completed: gateway must have propagated the close frame
        # upstream and torn the proxied connection down.
        self.assertTrue(ws.closed)

    async def test_no_session_rejected_401(self):
        self.harness.clear_cookies()
        with self.assertRaises(WSServerHandshakeError) as ctx:
            await self.harness.ws_connect("/ws")
        self.assertEqual(ctx.exception.status, 401)

    async def test_forbidden_route_rejected_404(self):
        await self.enroll_and_login()
        with self.assertRaises(WSServerHandshakeError) as ctx:
            await self.harness.ws_connect("/admin")
        self.assertEqual(ctx.exception.status, 404)

    async def test_origin_mismatch_rejected_403(self):
        await self.enroll_and_login()
        with self.assertRaises(WSServerHandshakeError) as ctx:
            await self.harness.ws_connect("/ws", origin=EVIL_ORIGIN)
        self.assertEqual(ctx.exception.status, 403)


if __name__ == "__main__":
    unittest.main()
