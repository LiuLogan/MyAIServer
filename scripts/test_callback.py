#!/usr/bin/env python3
"""Synthetic loopback tests for scripts/callback.py.

Only ephemeral 127.0.0.1 ports and in-process mock servers are used.  No real
Open WebUI, ChatGPT, Docker, external network, or fixed 1455/18080 listener is
contacted.
"""

import os
import socket
import socketserver
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import callback  # noqa: E402

GOOD_HOST = "127.0.0.1:1455"
VALID_TARGET = (
    "/api/v1/siwc/oauth/callback?"
    "state=abc%2Fdef&code=code%2Bvalue%3D&empty=&dup=1&dup=2&plus=a+b"
)
DEFAULT_BODY = b"<html><body>synthetic callback ok</body></html>"
DEFAULT_HEADERS = [
    ("Content-Type", "text/html; charset=utf-8"),
    ("Cache-Control", "no-store"),
    ("Referrer-Policy", "no-referrer"),
    ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; img-src data:"),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Custom", "keep-me"),
    ("Set-Cookie", "a=1; Path=/"),
    ("Set-Cookie", "b=2; Path=/"),
    ("Connection", "close"),
]


def build_response(status="200 OK", headers=(), body=b""):
    lines = [b"HTTP/1.1 " + status.encode("ascii")]
    for name, value in headers:
        lines.append(name.encode("ascii") + b": " + value.encode("latin-1"))
    lines.append(b"Content-Length: " + str(len(body)).encode("ascii"))
    return b"\r\n".join(lines) + b"\r\n\r\n" + body


def default_response():
    return build_response("200 OK", DEFAULT_HEADERS, DEFAULT_BODY)


class MockUpstreamHandler(socketserver.BaseRequestHandler):
    def handle(self):
        server = self.server
        server.connection_count += 1
        self.request.settimeout(2.0)
        data = bytearray()
        while b"\r\n\r\n" not in data and len(data) <= 16384:
            try:
                chunk = self.request.recv(4096)
            except OSError:
                break
            if not chunk:
                break
            data.extend(chunk)
        server.requests.append(bytes(data))
        if server.drop_connection:
            return
        response = server.response_bytes
        if response is None:
            response = default_response()
        try:
            self.request.sendall(response)
        except OSError:
            pass


class MockUpstream(socketserver.TCPServer):
    allow_reuse_address = True
    response_bytes = None
    drop_connection = False

    def __init__(self):
        self.requests = []
        self.connection_count = 0
        self.response_bytes = None
        self.drop_connection = False
        super().__init__(("127.0.0.1", 0), MockUpstreamHandler)
        self.port = self.server_address[1]
        self._thread = None

    def start(self):
        self._thread = threading.Thread(
            target=self.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        self._thread.start()
        return self

    def stop(self):
        try:
            self.shutdown()
        except Exception:
            pass
        try:
            self.server_close()
        except Exception:
            pass
        if self._thread is not None:
            self._thread.join(timeout=1.0)


class RelayHandle:
    def __init__(self, upstream_port, timeout=5.0, io_timeout=1.0):
        self.server = callback.CallbackServer(
            ("127.0.0.1", 0),
            upstream_port=upstream_port,
            expected_host=callback.EXPECTED_HOST,
            io_timeout=io_timeout,
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=callback.serve,
            args=(self.server, timeout),
            daemon=True,
        )
        self.thread.start()

    def stop(self):
        try:
            self.server.consumed = True
            self.server.deadline = time.monotonic() - 1.0
            self.thread.join(timeout=1.0)
            if self.thread.is_alive():
                self.server.server_close()
                self.thread.join(timeout=1.0)
        except Exception:
            pass


def make_request(
    target=VALID_TARGET,
    method="GET",
    host=GOOD_HOST,
    headers=(),
    body=b"",
):
    lines = [
        method.encode("ascii")
        + b" "
        + target.encode("ascii")
        + b" HTTP/1.1"
    ]
    if host is not None:
        lines.append(b"Host: " + host.encode("ascii"))
    for name, value in headers:
        lines.append(name.encode("ascii") + b": " + value.encode("latin-1"))
    return b"\r\n".join(lines) + b"\r\n\r\n" + body


def raw_exchange(port, payload, timeout=3.0):
    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(payload)
        chunks = []
        while True:
            try:
                chunk = sock.recv(65536)
            except ConnectionResetError:
                break
            if not chunk:
                break
            chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        raise AssertionError("relay returned no response bytes")
    return data


def parse_response(raw):
    head, separator, body = raw.partition(b"\r\n\r\n")
    if not separator:
        raise AssertionError(f"malformed HTTP response: {raw[:120]!r}")
    lines = head.split(b"\r\n")
    first = lines[0].split(b" ", 2)
    if len(first) < 2 or not first[1].isdigit():
        raise AssertionError(f"malformed status line: {lines[0]!r}")
    status = int(first[1])
    headers = []
    for line in lines[1:]:
        name, colon, value = line.partition(b":")
        if not colon:
            raise AssertionError(f"malformed header line: {line!r}")
        headers.append(
            (name.decode("ascii").lower(), value.strip(b" \t").decode("latin-1"))
        )
    return status, headers, body


def header_values(headers, name):
    wanted = name.lower()
    return [value for key, value in headers if key == wanted]


class CallbackTests(unittest.TestCase):
    def start_upstream(self):
        upstream = MockUpstream().start()
        self.addCleanup(upstream.stop)
        return upstream

    def start_relay(self, upstream, timeout=5.0, io_timeout=1.0):
        relay = RelayHandle(upstream.port, timeout=timeout, io_timeout=io_timeout)
        self.addCleanup(relay.stop)
        return relay

    def test_valid_callback_forwarded_once_and_response_headers_preserved(self):
        upstream = self.start_upstream()
        relay = self.start_relay(upstream)
        # Unreachable proxy variables prove the relay does not use env proxies.
        proxy_env = {
            "HTTP_PROXY": "http://127.0.0.1:1",
            "HTTPS_PROXY": "http://127.0.0.1:1",
            "ALL_PROXY": "http://127.0.0.1:1",
            "NO_PROXY": "",
        }
        payload = make_request(
            headers=(
                ("Content-Length", "0"),
                ("Cookie", "session=synthetic-not-forwarded"),
                ("Authorization", "Bearer synthetic-not-forwarded"),
                ("User-Agent", "synthetic-test"),
            )
        )
        with patch.dict(os.environ, proxy_env, clear=False):
            raw = raw_exchange(relay.port, payload)

        status, headers, body = parse_response(raw)
        self.assertEqual(status, 200)
        self.assertEqual(body, DEFAULT_BODY)
        self.assertEqual(header_values(headers, "content-type"), ["text/html; charset=utf-8"])
        self.assertEqual(header_values(headers, "cache-control"), ["no-store"])
        self.assertEqual(header_values(headers, "referrer-policy"), ["no-referrer"])
        self.assertEqual(
            header_values(headers, "content-security-policy"),
            ["default-src 'none'; style-src 'unsafe-inline'; img-src data:"],
        )
        self.assertEqual(header_values(headers, "x-content-type-options"), ["nosniff"])
        self.assertEqual(header_values(headers, "x-custom"), ["keep-me"])
        self.assertEqual(header_values(headers, "set-cookie"), ["a=1; Path=/", "b=2; Path=/"])
        self.assertEqual(
            header_values(headers, "content-length"), [str(len(DEFAULT_BODY))]
        )
        self.assertEqual(header_values(headers, "connection"), ["close"])
        self.assertNotIn("transfer-encoding", [name for name, _ in headers])

        self.assertEqual(upstream.connection_count, 1)
        self.assertEqual(len(upstream.requests), 1)
        forwarded = upstream.requests[0]
        forwarded_head = forwarded.split(b"\r\n\r\n", 1)[0]
        request_lines = forwarded_head.split(b"\r\n")
        self.assertEqual(
            request_lines[0],
            b"GET " + VALID_TARGET.encode("ascii") + b" HTTP/1.1",
        )
        forwarded_names = [
            line.split(b":", 1)[0].strip().lower() for line in request_lines[1:]
        ]
        self.assertEqual(forwarded_names, [b"host", b"connection"])
        self.assertIn(b"Host: 127.0.0.1:1455", request_lines[1:])
        self.assertNotIn(b"synthetic-not-forwarded", forwarded)

        relay.thread.join(timeout=1.5)
        self.assertFalse(relay.thread.is_alive())
        self.assertTrue(relay.server.consumed)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", relay.port), timeout=0.5).close()
        self.assertEqual(upstream.connection_count, 1)

    def test_invalid_inputs_are_rejected_without_consuming_callback(self):
        upstream = self.start_upstream()
        relay = self.start_relay(upstream)

        cases = [
            ("wrong_host_port", make_request(host="127.0.0.1:18080"), 403),
            ("wrong_host_name", make_request(host="localhost:1455"), 403),
            ("missing_host", make_request(host=None), 403),
            (
                "duplicate_host",
                make_request(headers=(("Host", GOOD_HOST),)),
                403,
            ),
            (
                "wrong_path",
                make_request(target="/api/v1/siwc/oauth/callback/extra?state=x"),
                404,
            ),
            (
                "absolute_form_target",
                make_request(
                    target="http://127.0.0.1:18080/api/v1/siwc/oauth/callback?state=x"
                ),
                404,
            ),
            ("wrong_method", make_request(method="POST"), 405),
            (
                "body_not_allowed",
                make_request(headers=(("Content-Length", "1"),), body=b"x"),
                400,
            ),
            (
                "chunked_body_not_allowed",
                make_request(headers=(("Transfer-Encoding", "chunked"),)),
                400,
            ),
            (
                "oversized_target",
                make_request(
                    target="/api/v1/siwc/oauth/callback?state="
                    + ("a" * (callback.MAX_TARGET_BYTES + 16))
                ),
                414,
            ),
            (
                "oversized_header_line",
                make_request(
                    headers=(
                        ("X-Pad", "a" * (callback.MAX_HEADER_LINE_BYTES + 16)),
                    )
                ),
                431,
            ),
        ]
        for label, payload, expected_status in cases:
            with self.subTest(case=label):
                raw = raw_exchange(relay.port, payload)
                status, _headers, _body = parse_response(raw)
                self.assertEqual(status, expected_status)
                self.assertEqual(upstream.connection_count, 0)
                self.assertTrue(relay.thread.is_alive())

        raw = raw_exchange(relay.port, make_request())
        status, _headers, _body = parse_response(raw)
        self.assertEqual(status, 200)
        self.assertEqual(upstream.connection_count, 1)
        self.assertEqual(len(upstream.requests), 1)
        self.assertEqual(
            upstream.requests[0].split(b"\r\n", 1)[0],
            b"GET " + VALID_TARGET.encode("ascii") + b" HTTP/1.1",
        )
        relay.thread.join(timeout=1.5)
        self.assertFalse(relay.thread.is_alive())
        self.assertTrue(relay.server.consumed)

    def test_redirect_is_relayed_not_followed(self):
        sentinel = self.start_upstream()
        upstream = self.start_upstream()
        location = f"http://127.0.0.1:{sentinel.port}/must-not-be-visited"
        redirect_body = b"synthetic redirect body"
        upstream.response_bytes = build_response(
            "302 Found",
            [
                ("Location", location),
                ("Cache-Control", "no-store"),
                ("Content-Type", "text/plain"),
                ("Connection", "close"),
            ],
            redirect_body,
        )
        relay = self.start_relay(upstream)

        raw = raw_exchange(relay.port, make_request())
        status, headers, body = parse_response(raw)
        self.assertEqual(status, 302)
        self.assertEqual(header_values(headers, "location"), [location])
        self.assertEqual(header_values(headers, "cache-control"), ["no-store"])
        self.assertEqual(body, redirect_body)
        self.assertEqual(upstream.connection_count, 1)
        self.assertEqual(sentinel.connection_count, 0)
        relay.thread.join(timeout=1.5)
        self.assertFalse(relay.thread.is_alive())

    def test_upstream_failure_returns_502_once_without_retry(self):
        upstream = self.start_upstream()
        upstream.drop_connection = True
        relay = self.start_relay(upstream)

        raw = raw_exchange(relay.port, make_request())
        status, headers, body = parse_response(raw)
        self.assertEqual(status, 502)
        self.assertEqual(header_values(headers, "cache-control"), ["no-store"])
        self.assertEqual(body, b"Bad Gateway\n")
        self.assertNotIn(b"state=", body)
        self.assertNotIn(b"code=", body)
        time.sleep(0.1)
        self.assertEqual(upstream.connection_count, 1)
        self.assertEqual(len(upstream.requests), 1)
        relay.thread.join(timeout=1.5)
        self.assertFalse(relay.thread.is_alive())
        self.assertTrue(relay.server.consumed)

    def test_chunked_upstream_response_headers_and_body_are_normalized(self):
        upstream = self.start_upstream()
        upstream.response_bytes = (
            b"HTTP/1.1 200 OK\r\n"
            b"Content-Type: text/plain\r\n"
            b"Cache-Control: no-store\r\n"
            b"Referrer-Policy: no-referrer\r\n"
            b"Transfer-Encoding: chunked\r\n"
            b"Connection: close, X-Hop-Secret\r\n"
            b"X-Hop-Secret: remove-me\r\n"
            b"X-Keep: keep-me\r\n"
            b"X-Content-Type-Options: nosniff\r\n"
            b"\r\n"
            b"5\r\nhello\r\n"
            b"6\r\n world\r\n"
            b"0\r\n\r\n"
        )
        relay = self.start_relay(upstream)

        raw = raw_exchange(relay.port, make_request())
        status, headers, body = parse_response(raw)
        self.assertEqual(status, 200)
        self.assertEqual(body, b"hello world")
        self.assertEqual(header_values(headers, "content-type"), ["text/plain"])
        self.assertEqual(header_values(headers, "cache-control"), ["no-store"])
        self.assertEqual(header_values(headers, "referrer-policy"), ["no-referrer"])
        self.assertEqual(header_values(headers, "x-keep"), ["keep-me"])
        self.assertEqual(header_values(headers, "x-content-type-options"), ["nosniff"])
        self.assertEqual(header_values(headers, "content-length"), ["11"])
        self.assertEqual(header_values(headers, "connection"), ["close"])
        self.assertNotIn("transfer-encoding", [name for name, _ in headers])
        self.assertNotIn("x-hop-secret", [name for name, _ in headers])
        relay.thread.join(timeout=1.5)
        self.assertFalse(relay.thread.is_alive())

    def test_overall_timeout_closes_silently(self):
        upstream = self.start_upstream()
        server = callback.CallbackServer(
            ("127.0.0.1", 0),
            upstream_port=upstream.port,
            expected_host=callback.EXPECTED_HOST,
            io_timeout=0.1,
        )
        port = server.server_address[1]
        started = time.monotonic()
        callback.serve(server, timeout_seconds=0.25)
        elapsed = time.monotonic() - started
        self.assertGreaterEqual(elapsed, 0.2)
        self.assertLess(elapsed, 1.5)
        self.assertFalse(server.consumed)
        self.assertEqual(upstream.connection_count, 0)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close()

    def test_stalled_request_read_timeout_does_not_consume_callback(self):
        upstream = self.start_upstream()
        relay = self.start_relay(upstream, timeout=3.0, io_timeout=0.15)

        with socket.create_connection(("127.0.0.1", relay.port), timeout=1.0) as sock:
            sock.settimeout(1.0)
            sock.sendall(b"GET /api/v1/siwc/oauth/callback?state=partial")
            chunks = []
            while True:
                try:
                    chunk = sock.recv(4096)
                except ConnectionResetError:
                    break
                if not chunk:
                    break
                chunks.append(chunk)
        status, _headers, _body = parse_response(b"".join(chunks))
        self.assertEqual(status, 408)
        self.assertEqual(upstream.connection_count, 0)
        self.assertTrue(relay.thread.is_alive())

        raw = raw_exchange(relay.port, make_request())
        status, _headers, _body = parse_response(raw)
        self.assertEqual(status, 200)
        self.assertEqual(upstream.connection_count, 1)
        relay.thread.join(timeout=1.5)
        self.assertFalse(relay.thread.is_alive())

    def test_keyboard_interrupt_is_caught_and_server_closes(self):
        server = callback.CallbackServer(
            ("127.0.0.1", 0),
            upstream_port=1,
            expected_host=callback.EXPECTED_HOST,
            io_timeout=0.1,
        )
        port = server.server_address[1]
        with patch.object(server, "handle_request", side_effect=KeyboardInterrupt):
            callback.serve(server, timeout_seconds=5.0)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close()


if __name__ == "__main__":
    unittest.main(verbosity=2)