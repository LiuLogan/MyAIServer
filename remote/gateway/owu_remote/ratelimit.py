"""Per-IP sliding-window failure limiter for login/enrollment attempts."""

from __future__ import annotations

import threading
import time
from collections import deque


class FailureLimiter:
    def __init__(self, max_failures: int, window: int, clock=time.time):
        self._max = max_failures
        self._window = window
        self._clock = clock
        self._lock = threading.Lock()
        self._events: dict[str, deque[float]] = {}

    def is_limited(self, ip: str) -> bool:
        now = self._clock()
        with self._lock:
            dq = self._events.get(ip)
            if not dq:
                return False
            self._prune_locked(dq, now)
            if not dq:
                self._events.pop(ip, None)
                return False
            return len(dq) >= self._max

    def record(self, ip: str) -> None:
        now = self._clock()
        with self._lock:
            dq = self._events.setdefault(ip, deque())
            self._prune_locked(dq, now)
            dq.append(now)

    def _prune_locked(self, dq: deque[float], now: float) -> None:
        while dq and dq[0] < now - self._window:
            dq.popleft()
