import unittest
import asyncio

from aiohttp import WSMsgType

from helpers import ORIGIN_HEADERS, GatewayIsolatedTest


class WebSocketTest(GatewayIsolatedTest):
    async def test_revocation_terminates_idle_socket(self):
        await self._enroll()
        ws = await self.client.ws_connect("/ws/echo", headers=ORIGIN_HEADERS)
        self.store.revoke_all_sessions()
        msg = await asyncio.wait_for(ws.receive(), timeout=5)
        self.assertIn(msg.type, (WSMsgType.CLOSE, WSMsgType.CLOSED))
        await ws.close()

    async def _enroll(self):
        token = self.store.create_enroll_token(self.cfg.enroll_ttl)
        await self.enroll(token)

    async def test_echo_text_and_binary(self):
        await self._enroll()
        ws = await self.client.ws_connect("/ws/echo", headers=ORIGIN_HEADERS)
        try:
            await ws.send_str("hello-ws")
            msg = await ws.receive()
            self.assertEqual(msg.type, WSMsgType.TEXT)
            self.assertEqual(msg.data, "hello-ws")

            await ws.send_bytes(b"\x00\x01\x02")
            msg = await ws.receive()
            self.assertEqual(msg.type, WSMsgType.BINARY)
            self.assertEqual(msg.data, b"\x00\x01\x02")
        finally:
            await ws.close()

    async def test_close_propagates(self):
        await self._enroll()
        ws = await self.client.ws_connect("/ws/echo", headers=ORIGIN_HEADERS)
        await ws.close(code=1000, message=b"bye")
        msg = await ws.receive()
        self.assertIn(msg.type, (WSMsgType.CLOSE, WSMsgType.CLOSED))

    async def test_unauthenticated_ws_401(self):
        with self.assertRaises(Exception) as ctx:
            await self.client.ws_connect("/ws/echo", headers=ORIGIN_HEADERS)
        self.assertEqual(getattr(ctx.exception, "status", None), 401)

    async def test_forbidden_ws_404(self):
        await self._enroll()
        with self.assertRaises(Exception) as ctx:
            await self.client.ws_connect("/admin", headers=ORIGIN_HEADERS)
        self.assertEqual(getattr(ctx.exception, "status", None), 404)

    async def test_ws_origin_mismatch_403(self):
        with self.assertRaises(Exception) as ctx:
            await self.client.ws_connect(
                "/ws/echo", headers={"Origin": "https://evil.example"}
            )
        self.assertEqual(getattr(ctx.exception, "status", None), 403)


if __name__ == "__main__":
    unittest.main()
