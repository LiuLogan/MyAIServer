"""Per-IP sliding-window failure limiter for login/enrollment attempts."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict, deque


class FailureLimiter:
    def __init__(self, max_failures: int, window: int, clock=time.monotonic, *, capacity: int = 4096):
        if capacity < 1 or max_failures < 1 or window < 1:
            raise ValueError("limits must be positive")
        self._capacity = capacity
        self._max = max_failures
        self._window = window
        self._clock = clock
        self._lock = threading.Lock()
        self._events: OrderedDict[str, deque[float]] = OrderedDict()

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
        with self._lock:
            now = self._clock()
            # Entries are ordered by last failure, including inactive addresses.
            while self._events:
                oldest = next(iter(self._events.values()))
                if oldest[-1] > now - self._window:
                    break
                self._events.popitem(last=False)
            if ip not in self._events and len(self._events) >= self._capacity:
                self._events.popitem(last=False)
            dq = self._events.setdefault(ip, deque(maxlen=self._max))
            self._events.move_to_end(ip)
            self._prune_locked(dq, now)
            dq.append(now)

    def _prune_locked(self, dq: deque[float], now: float) -> None:
        while dq and dq[0] <= now - self._window:
            dq.popleft()
