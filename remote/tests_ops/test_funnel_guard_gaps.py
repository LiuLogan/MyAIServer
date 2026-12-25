"""Additional offline funnel_guard tests.

Complements the pre-existing test_funnel_guard.py (5 cases): ownership
classification for non-443 listeners, malformed Serve config, main() entry
validation and malformed JSON handling. Tailscale is never contacted; the
guard module is imported and its pure functions are fed in-memory JSON.
"""
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy"))
import funnel_guard as guard

HOST = "host.lab.ts.net"
TARGET = "http://127.0.0.1:18443"
HP = HOST + ":443"


def ours_config():
    return {"TCP": {"443": {"HTTPS": True}},
            "Web": {HP: {"Handlers": {"/": {"Proxy": TARGET}}}},
            "AllowFunnel": {HP: True}}


class ClassifyOwnershipGapTests(unittest.TestCase):
    def test_non_dict_config_is_rejected(self):
        for bad in ("not-a-dict", 123, ["list"], None):
            if bad is None:
                self.assertEqual(guard.classify(bad, HOST, TARGET), "absent")
            else:
                with self.assertRaises(ValueError):
                    guard.classify(bad, HOST, TARGET)

    def test_non_443_listeners_are_independent_absent(self):
        other = {
            "TCP": {"8443": {"HTTPS": True}},
            "Web": {"other:8443": {"Handlers": {"/": {"Proxy": TARGET}}}},
            "AllowFunnel": {"other:8443": True},
        }
        self.assertEqual(guard.classify(other, HOST, TARGET), "absent")

    def test_foreground_child_that_is_absent_does_not_flag_conflict(self):
        state = {"Foreground": {"session": {"TCP": {"8443": {}}}}}
        self.assertEqual(guard.classify(state, HOST, TARGET), "absent")

    def test_foreground_child_conflict_is_still_detected(self):
        state = {"Foreground": {"session": ours_config()}}
        self.assertEqual(guard.classify(state, HOST, TARGET), "conflict")

    def test_missing_allow_funnel_is_conflict(self):
        state = ours_config()
        del state["AllowFunnel"]
        self.assertEqual(guard.classify(state, HOST, TARGET), "conflict")


class MainEntryGapTests(unittest.TestCase):
    def test_invalid_dns_name_rejected(self):
        with patch.object(sys, "argv", ["", "routes", "bad-name", "127.0.0.1:18443"]):
            with self.assertRaises(ValueError):
                guard.main()

    def test_unknown_mode_rejected(self):
        with patch.object(sys, "argv", ["", "teleport", HOST, "127.0.0.1:18443"]):
            with self.assertRaises(ValueError):
                guard.main()

    def test_routes_mode_prints_ours_for_matching_mapping(self):
        stdin = io.StringIO(json.dumps(ours_config()))
        with patch.object(sys, "argv", ["", "routes", HOST, "127.0.0.1:18443"]), \
                patch.object(sys, "stdin", stdin), \
                patch("sys.stdout", new_callable=io.StringIO) as out:
            guard.main()
        self.assertEqual(out.getvalue().strip(), "ours")

    def test_malformed_json_is_rejected_at_entry(self):
        stdin = io.StringIO("{not-json")
        with patch.object(sys, "argv", ["", "routes", HOST, "127.0.0.1:18443"]), \
                patch.object(sys, "stdin", stdin):
            with self.assertRaises(ValueError):
                guard.main()

    def test_empty_stdin_is_rejected(self):
        stdin = io.StringIO("")
        with patch.object(sys, "argv", ["", "routes", HOST, "127.0.0.1:18443"]), \
                patch.object(sys, "stdin", stdin):
            with self.assertRaises(ValueError):
                guard.main()


class CheckHealthGapTests(unittest.TestCase):
    def test_health_not_ok_rejected(self):
        health = {"service": "owu-remote-gateway", "ok": False, "configured": True}
        with patch.object(guard, "request", return_value=json.dumps(health)):
            with self.assertRaises(ValueError):
                guard.check(18443, HOST)

    def test_service_mismatch_rejected(self):
        health = {"service": "other-gateway", "ok": True, "configured": True}
        with patch.object(guard, "request", return_value=json.dumps(health)):
            with self.assertRaises(ValueError):
                guard.check(18443, HOST)


if __name__ == "__main__":
    unittest.main()
