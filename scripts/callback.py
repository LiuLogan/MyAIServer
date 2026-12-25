#!/usr/bin/env python3
"""One-shot loopback OAuth callback relay for Open WebUI ChatGPT Connect.

The only supported runtime target is Windows, listening on 127.0.0.1:1455 and
forwarding one valid callback to 127.0.0.1:18080.  This module deliberately
uses raw loopback sockets: no proxy environment variables, no redirect
following, no retries, and no request/secret logging.
"""

import http.client
import os
import re
import socket
import socketserver
import threading
import time

LISTEN_HOST = "127.0.0.1"
LISTEN_PORT = 1455
UPSTREAM_HOST = "127.0.0.1"
UPSTREAM_PORT = 18080

CALLBACK_PATH = b"/api/v1/siwc/oauth/callback"
EXPECTED_HOST = b"127.0.0.1:1455"

CALLBACK_TIMEOUT_SECONDS = 600.0
IO_TIMEOUT_SECONDS = 5.0
MAX_POLL_SECONDS = 0.25

# Explicit bounds for untrusted loopback input and the local upstream reply.
MAX_REQUEST_LINE_BYTES = 8192
MAX_TARGET_BYTES = 4096
MAX_HEADER_LINE_BYTES = 2048
MAX_HEADER_BYTES = 16384
MAX_HEADERS = 32
MAX_RESPONSE_BODY_BYTES = 1024 * 1024
MAX_UPSTREAM_HEADER_BYTES = 16384
MAX_UPSTREAM_HEADERS = 64

_TOKEN_RE = re.compile(rb"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
_HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
}


class _HttpReject(Exception):
    def __init__(self, status, reason, body=b""):
        super().__init__(status)
        self.status = status
        self.reason = reason
        self.body = body


class _DeadlineExceeded(Exception):
    pass


class CallbackServer(socketserver.TCPServer):
    """Single-request-at-a-time relay server with a one-shot claim."""

    allow_reuse_address = False

    def __init__(
        self,
        server_address=(LISTEN_HOST, LISTEN_PORT),
        *,
        upstream_port=UPSTREAM_PORT,
        expected_host=EXPECTED_HOST,
        io_timeout=IO_TIMEOUT_SECONDS,
    ):
        if server_address[0] != LISTEN_HOST:
            raise ValueError("callback must listen on 127.0.0.1 only")
        self.upstream_host = UPSTREAM_HOST
        self.upstream_port = int(upstream_port)
        self.expected_host = expected_host
        self.io_timeout = float(io_timeout)
        self.deadline = None
        self.consumed = False
        self._claim_lock = threading.Lock()
        super().__init__(server_address, CallbackHandler)

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def claim_once(self):
        with self._claim_lock:
            if self.consumed:
                return False
            self.consumed = True
            return True


class CallbackHandler(socketserver.BaseRequestHandler):
    server: CallbackServer

    def handle(self):
        # Never let BaseServer print a traceback that could contain a URL.
        try:
            self._handle_request()
        except _HttpReject as reject:
            try:
                self._send_simple(reject.status, reject.reason, reject.body)
            except (_DeadlineExceeded, OSError):
                pass
        except (_DeadlineExceeded, EOFError, OSError, ValueError, http.client.HTTPException):
            pass
        except Exception:
            pass

    def _remaining(self):
        if self.server.deadline is None:
            return None
        return self.server.deadline - time.monotonic()

    def _refresh_timeout(self):
        remaining = self._remaining()
        if remaining is not None:
            if remaining <= 0:
                raise _DeadlineExceeded()
            timeout = min(self.server.io_timeout, remaining)
        else:
            timeout = self.server.io_timeout
        self.request.settimeout(max(0.01, timeout))

    def _readline(self, limit, too_large_status):
        self._refresh_timeout()
        try:
            line = self.rfile.readline(limit + 1)
        except TimeoutError:
            remaining = self._remaining()
            if remaining is not None and remaining <= 0:
                raise _DeadlineExceeded() from None
            raise _HttpReject(408, "Request Timeout") from None
        if not line:
            raise EOFError()
        if len(line) > limit:
            raise _HttpReject(too_large_status, "Request Header Fields Too Large")
        if not line.endswith(b"\r\n"):
            raise _HttpReject(400, "Bad Request")
        return line[:-2]

    def _handle_request(self):
        self._refresh_timeout()
        request_line = self._readline(MAX_REQUEST_LINE_BYTES, 414)
        parts = request_line.split(b" ")
        if len(parts) != 3:
            raise _HttpReject(400, "Bad Request")
        method, target, version = parts
        if version not in (b"HTTP/1.1", b"HTTP/1.0"):
            raise _HttpReject(400, "Bad Request")
        if not target or any(byte < 0x21 or byte > 0x7E for byte in target):
            raise _HttpReject(400, "Bad Request")
        if b"#" in target:
            raise _HttpReject(400, "Bad Request")
        if len(target) > MAX_TARGET_BYTES:
            raise _HttpReject(414, "URI Too Long")

        path, _separator, _query = target.partition(b"?")
        if method != b"GET":
            raise _HttpReject(405, "Method Not Allowed")
        if path != CALLBACK_PATH:
            raise _HttpReject(404, "Not Found")

        host_values = []
        header_count = 0
        header_bytes = 0
        seen_content_length = 0
        while True:
            line = self._readline(MAX_HEADER_LINE_BYTES, 431)
            header_bytes += len(line) + 2
            if header_bytes > MAX_HEADER_BYTES:
                raise _HttpReject(431, "Request Header Fields Too Large")
            if not line:
                break
            header_count += 1
            if header_count > MAX_HEADERS:
                raise _HttpReject(431, "Request Header Fields Too Large")
            if line[:1] in (b" ", b"\t") or b":" not in line:
                raise _HttpReject(400, "Bad Request")
            name, value = line.split(b":", 1)
            if not _TOKEN_RE.fullmatch(name):
                raise _HttpReject(400, "Bad Request")
            value = value.strip(b" \t")
            if any((byte < 0x20 and byte != 0x09) or byte == 0x7F for byte in value):
                raise _HttpReject(400, "Bad Request")

            lname = name.lower()
            if lname == b"host":
                host_values.append(value)
            elif lname == b"content-length":
                seen_content_length += 1
                if seen_content_length > 1 or value != b"0":
                    raise _HttpReject(400, "Bad Request")
            elif lname in (b"transfer-encoding", b"expect"):
                # No request body or interim handshake is accepted on this relay.
                raise _HttpReject(400, "Bad Request")

        if len(host_values) != 1 or host_values[0] != self.server.expected_host:
            raise _HttpReject(403, "Forbidden")

        if not self.server.claim_once():
            raise _HttpReject(409, "Conflict")

        self._forward(target)

    def _upstream_timeout(self):
        remaining = self._remaining()
        if remaining is not None:
            if remaining <= 0:
                raise _DeadlineExceeded()
            return max(0.01, min(self.server.io_timeout, remaining))
        return self.server.io_timeout

    def _forward(self, target):
        upstream = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        response = None
        try:
            upstream.settimeout(self._upstream_timeout())
            upstream.connect((self.server.upstream_host, self.server.upstream_port))
            upstream.settimeout(self._upstream_timeout())
            request_bytes = (
                b"GET " + target + b" HTTP/1.1\r\n"
                b"Host: " + self.server.expected_host + b"\r\n"
                b"Connection: close\r\n"
                b"\r\n"
            )
            upstream.sendall(request_bytes)

            response = http.client.HTTPResponse(upstream, method="GET")
            response.begin()
            status = response.status
            if not 100 <= status <= 599:
                raise ValueError("invalid upstream status")
            upstream_headers = response.getheaders()
            if len(upstream_headers) > MAX_UPSTREAM_HEADERS:
                raise ValueError("too many upstream headers")
            header_size = sum(
                len(name) + len(value) + 4 for name, value in upstream_headers
            )
            if header_size > MAX_UPSTREAM_HEADER_BYTES:
                raise ValueError("upstream headers too large")
            body = response.read(MAX_RESPONSE_BODY_BYTES + 1)
            if len(body) > MAX_RESPONSE_BODY_BYTES:
                raise ValueError("upstream body too large")
            reason = response.reason or ""
        except (_DeadlineExceeded, KeyboardInterrupt):
            raise
        except Exception:
            # A valid callback receives exactly one forwarding attempt, including
            # when the local upstream fails.  Never retry another target.
            self._send_simple(502, "Bad Gateway", b"Bad Gateway\n")
            return
        finally:
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass
            try:
                upstream.close()
            except Exception:
                pass

        try:
            self._relay_response(status, reason, upstream_headers, body)
        except _DeadlineExceeded:
            pass

    def _relay_response(self, status, reason, upstream_headers, body):
        connection_tokens = set()
        for name, value in upstream_headers:
            if name.lower() == "connection":
                connection_tokens.update(
                    token.strip().lower()
                    for token in value.split(",")
                    if token.strip()
                )

        output_headers = []
        for name, value in upstream_headers:
            lname = name.lower()
            if (
                lname in _HOP_BY_HOP
                or lname in connection_tokens
                or lname == "content-length"
            ):
                continue
            safe = self._safe_header(name, value)
            if safe is not None:
                output_headers.append(safe)
        output_headers.append((b"content-length", str(len(body)).encode("ascii")))
        output_headers.append((b"connection", b"close"))

        reason_bytes = reason.encode("latin-1", "ignore")
        if any(byte < 0x20 or byte == 0x7F for byte in reason_bytes):
            reason_bytes = b""
        status_line = b"HTTP/1.1 " + str(status).encode("ascii")
        if reason_bytes:
            status_line += b" " + reason_bytes
        status_line += b"\r\n"

        chunks = [status_line]
        for name, value in output_headers:
            chunks.append(name + b": " + value + b"\r\n")
        chunks.append(b"\r\n")
        chunks.append(body)
        self._send_raw(b"".join(chunks))

    @staticmethod
    def _safe_header(name, value):
        try:
            name_bytes = name.encode("latin-1")
            value_bytes = value.encode("latin-1")
        except UnicodeEncodeError:
            return None
        if not _TOKEN_RE.fullmatch(name_bytes):
            return None
        if any((byte < 0x20 and byte != 0x09) or byte == 0x7F for byte in value_bytes):
            return None
        return name_bytes, value_bytes

    def _send_simple(self, status, reason, body=b""):
        remaining = self._remaining()
        if remaining is not None and remaining <= 0:
            return
        if not body:
            body = (reason + "\n").encode("ascii", "replace")
        headers = (
            b"HTTP/1.1 " + str(status).encode("ascii") + b" " + reason.encode("ascii")
            + b"\r\n"
            + b"Content-Type: text/plain; charset=utf-8\r\n"
            + b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n"
            + b"Cache-Control: no-store\r\n"
            + b"Referrer-Policy: no-referrer\r\n"
            + b"X-Content-Type-Options: nosniff\r\n"
            + b"Connection: close\r\n"
            + b"\r\n"
        )
        self._send_raw(headers + body)

    def _send_raw(self, data):
        remaining = self._remaining()
        if remaining is not None and remaining <= 0:
            raise _DeadlineExceeded()
        timeout = self.server.io_timeout
        if remaining is not None:
            timeout = min(timeout, remaining)
        self.request.settimeout(max(0.01, timeout))
        self.request.sendall(data)

    def setup(self):
        self.rfile = self.request.makefile("rb")

    def finish(self):
        try:
            self.rfile.close()
        except Exception:
            pass


def serve(server, timeout_seconds=CALLBACK_TIMEOUT_SECONDS):
    """Serve until the first valid callback, timeout, or KeyboardInterrupt."""
    server.deadline = time.monotonic() + float(timeout_seconds)
    try:
        while not server.consumed:
            remaining = server.deadline - time.monotonic()
            if remaining <= 0:
                break
            server.timeout = min(MAX_POLL_SECONDS, remaining)
            server.handle_request()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main():
    if os.name != "nt":
        return 2
    try:
        server = CallbackServer(
            (LISTEN_HOST, LISTEN_PORT),
            upstream_port=UPSTREAM_PORT,
            expected_host=EXPECTED_HOST,
        )
        serve(server, CALLBACK_TIMEOUT_SECONDS)
        return 0
    except KeyboardInterrupt:
        return 0
    except Exception:
        return 1


if __name__ == "__main__":
    raise SystemExit(main())