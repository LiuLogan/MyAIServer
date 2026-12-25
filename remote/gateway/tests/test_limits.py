import unittest

from owu_remote.challenges import ChallengeStore
from owu_remote.ratelimit import FailureLimiter


class Limits(unittest.TestCase):
    def test_abandoned_options_bounded_and_expired_first(self):
        now = 0
        store = ChallengeStore(lambda: now, capacity=2)
        first = store.create("auth", b"a", 10)
        expired = store.create("auth", b"b", 1)
        now = 1
        last = store.create("auth", b"c", 10)
        self.assertIsNone(store.pop(expired, "auth"))
        self.assertEqual(store.pop(first, "auth").challenge, b"a")
        self.assertIsNone(store.pop(first, "auth"))
        for _ in range(5):
            store.create("auth", b"x", 10)
        self.assertIsNone(store.pop(last, "auth"))
        self.assertEqual(len(store._items), 2)

    def test_limit_expires_and_collects_idle_addresses(self):
        now = 0
        limiter = FailureLimiter(2, 10, lambda: now, capacity=2)
        for key in ("old", "active", "active", "new"):
            limiter.record(key)
        self.assertTrue(limiter.is_limited("active"))
        self.assertFalse(limiter.is_limited("new"))
        self.assertNotIn("old", limiter._events)
        now = 10
        limiter.record("other")
        self.assertEqual(list(limiter._events), ["other"])
