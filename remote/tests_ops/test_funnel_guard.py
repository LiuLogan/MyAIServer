"""Offline operations tests. No login, daemon, network or state required."""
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


def config():
    return {"TCP": {"443": {"HTTPS": True}},
            "Web": {HP: {"Handlers": {"/": {"Proxy": TARGET}}}},
            "AllowFunnel": {HP: True}}


class GuardTests(unittest.TestCase):
    def test_empty_and_other_ports(self):
        for state in [None, {}, {"TCP": {"8443": {"HTTPS": True}}}]:
            self.assertEqual(guard.classify(state, HOST, TARGET), "absent")

    def test_only_expected_proxy(self):
        self.assertEqual(guard.classify(config(), HOST, TARGET), "ours")
        self.assertEqual(guard.classify(config(), HOST, TARGET + "0"), "conflict")
        self.assertEqual(guard.classify(config(), "other.lab.ts.net", TARGET), "conflict")

    def test_never_publish_private_serve_or_additional_paths(self):
        state = config()
        state["Web"][HP]["Handlers"]["/other"] = {"Text": "private"}
        for conflict in (state, {**config(), "AllowFunnel": {}},
                         {"Foreground": {"session": config()}}, {"TCP": {"443": {}}}):
            self.assertEqual(guard.classify(conflict, HOST, TARGET), "conflict")

    def test_bad_listener(self):
        for address in ("127.0.0.1:18080", "0.0.0.0:18443", "127.0.0.1:99999"):
            with patch.object(sys, "argv", ["", "routes", HOST, address]), self.assertRaises(ValueError):
                guard.main()

    def test_health_and_anonymous_probes(self):
        health = {"service": "owu-remote-gateway", "ok": True, "configured": False}
        with patch.object(guard, "request", return_value=json.dumps(health)), self.assertRaises(ValueError):
            guard.check(18443, HOST)
        health["configured"] = True
        with patch.object(guard, "request", return_value=json.dumps(health)) as req:
            guard.check(18443, HOST)
            self.assertEqual([c.args[-1] for c in req.call_args_list], [200, 401, 404])
