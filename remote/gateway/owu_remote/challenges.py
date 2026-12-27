"""In-memory one-time WebAuthn challenge store.

Each ceremony (login or enrollment) gets a random flow id; the challenge lives
server-side only and is consumed on first verify. Expired entries are purged
lazily.
"""

from __future__ import annotations

import secrets
import threading
import time
from typing import Optional


class Challenge:
    __slots__ = ("flow_id", "kind", "challenge", "expires_at", "data")

    def __init__(
        self,
        flow_id: str,
        kind: str,
        challenge: bytes,
        expires_at: float,
        data: Optional[dict] = None,
    ):
        self.flow_id = flow_id
        self.kind = kind
        self.challenge = challenge
        self.expires_at = expires_at
        self.data = data


class ChallengeStore:
    def __init__(self, clock=time.monotonic, *, capacity: int = 1024):
        if capacity < 1:
            raise ValueError("capacity must be positive")
        self._capacity = capacity
        self._clock = clock
        self._lock = threading.Lock()
        self._items: dict[str, Challenge] = {}

    def create(
        self, kind: str, challenge: bytes, ttl: int, *, data: Optional[dict] = None
    ) -> str:
        flow_id = secrets.token_urlsafe(32)
        with self._lock:
            now = self._clock()
            expires_at = now + int(ttl)
            # Options requests need not be followed by a verify request.
            if len(self._items) >= self._capacity:
                self._purge_locked(now)
            if len(self._items) >= self._capacity:
                del self._items[next(iter(self._items))]
            self._items[flow_id] = Challenge(
                flow_id, kind, challenge, expires_at, dict(data) if data else None
            )
        return flow_id

    def pop(self, flow_id: str, kind: str) -> Optional[Challenge]:
        now = self._clock()
        with self._lock:
            record = self._items.pop(flow_id, None)
            self._purge_locked(now)
        if record is None or record.kind != kind or record.expires_at <= now:
            return None
        return record

    def _purge_locked(self, now: float) -> None:
        expired = [fid for fid, rec in self._items.items() if rec.expires_at <= now]
        for fid in expired:
            self._items.pop(fid, None)
