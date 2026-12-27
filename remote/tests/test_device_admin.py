"""Synthetic tests for the admin device-invite subcommand and PS wrapper safety.

No real gateway config, state DB, credentials, network, or Windows UI is used.
Store/Config are monkeypatched in-process with deterministic fake objects.
"""

from __future__ import annotations

import contextlib
import io
import os
import sys
import unittest
from unittest import mock

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REMOTE_DIR = os.path.abspath(os.path.join(TESTS_DIR, ".."))
GATEWAY_DIR = os.path.join(REMOTE_DIR, "gateway")
if GATEWAY_DIR not in sys.path:
    sys.path.insert(0, GATEWAY_DIR)

from owu_remote import admin  # noqa: E402

_MISSING = object()
SYNTHETIC_CODE = "SYNTHETIC-INVITE-CODE-FOR-TESTS-0001"
SYNTHETIC_ACCOUNT = "owner@example.test"


class _FakeConfig:
    def __init__(
        self,
        *,
        auth_mode=_MISSING,
        configured: bool = True,
        state_dir: str = "synthetic-state-not-opened",
    ):
        if auth_mode is not _MISSING:
            self.auth_mode = auth_mode
        self.configured = configured
        self.state_dir = state_dir


class _FakeStore:
    init_dirs: list[str] = []
    calls: list[tuple[str, int]] = []
    error: Exception | None = None
    code: object = SYNTHETIC_CODE

    def __init__(self, state_dir: str):
        type(self).init_dirs.append(state_dir)

    def create_device_invite(self, ttl: int = 600) -> str:
        type(self).calls.append(("universal", ttl))
        if type(self).error is not None:
            raise type(self).error
        return type(self).code  # type: ignore[return-value]


class _NoInviteStore:
    init_dirs: list[str] = []

    def __init__(self, state_dir: str):
        type(self).init_dirs.append(state_dir)


class DeviceInviteAdminTest(unittest.TestCase):
    def setUp(self):
        _FakeStore.init_dirs = []
        _FakeStore.calls = []
        _FakeStore.error = None
        _FakeStore.code = SYNTHETIC_CODE
        _NoInviteStore.init_dirs = []

    def _invoke(self, cfg, store_cls, argv: list[str]):
        out = io.StringIO()
        err = io.StringIO()
        with (
            mock.patch.object(admin, "_load_env_file", return_value={}),
            mock.patch.object(admin.Config, "from_env", return_value=cfg),
            mock.patch.object(admin, "Store", store_cls),
        ):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = admin.main(argv)
        return rc, out.getvalue(), err.getvalue()

    def test_success_outputs_only_synthetic_code_and_calls_store(self):
        cfg = _FakeConfig(auth_mode="invite", configured=True)
        rc, out, err = self._invoke(
            cfg,
            _FakeStore,
            ["device-invite"],
        )
        self.assertEqual(rc, 0)
        self.assertEqual(out, SYNTHETIC_CODE + "\n")
        self.assertEqual(err, "")
        self.assertEqual(_FakeStore.init_dirs, ["synthetic-state-not-opened"])
        self.assertEqual(_FakeStore.calls, [("universal", 600)])

    def test_passkey_mode_refuses_without_opening_store_or_printing_code(self):
        for cfg in (
            _FakeConfig(auth_mode="passkey", configured=True),
            _FakeConfig(auth_mode=_MISSING, configured=True),
        ):
            with self.subTest(cfg=cfg):
                rc, out, err = self._invoke(
                    cfg,
                    _FakeStore,
                    ["device-invite"],
                )
                self.assertEqual(rc, 2)
                self.assertEqual(out, "")
                self.assertIn("invite", err)
                self.assertNotIn(SYNTHETIC_CODE, err)
                self.assertEqual(_FakeStore.init_dirs, [])
                self.assertEqual(_FakeStore.calls, [])

    def test_unconfigured_invite_mode_refuses_without_store(self):
        cfg = _FakeConfig(auth_mode="invite", configured=False)
        rc, out, err = self._invoke(
            cfg,
            _FakeStore,
            ["device-invite"],
        )
        self.assertEqual(rc, 2)
        self.assertEqual(out, "")
        self.assertIn("未配置", err)
        self.assertNotIn(SYNTHETIC_CODE, err)
        self.assertEqual(_FakeStore.init_dirs, [])
        self.assertEqual(_FakeStore.calls, [])

    def test_legacy_account_flag_is_ignored_not_bound(self):
        cfg = _FakeConfig(auth_mode="invite", configured=True)
        for extra in (
            ["--account", SYNTHETIC_ACCOUNT],
            ["--account", "not-an-email; calc.exe"],
        ):
            with self.subTest(extra=extra):
                _FakeStore.calls = []
                rc, out, err = self._invoke(
                    cfg,
                    _FakeStore,
                    ["device-invite", *extra],
                )
                self.assertEqual(rc, 0)
                self.assertEqual(out, SYNTHETIC_CODE + "\n")
                self.assertEqual(err, "")
                self.assertEqual(_FakeStore.calls, [("universal", 600)])

    def test_store_failure_is_nonzero_and_leaks_no_code(self):
        _FakeStore.error = ValueError("synthetic store failure")
        cfg = _FakeConfig(auth_mode="invite", configured=True)
        rc, out, err = self._invoke(
            cfg,
            _FakeStore,
            ["device-invite"],
        )
        self.assertEqual(rc, 1)
        self.assertEqual(out, "")
        self.assertIn("无法生成设备邀请码", err)
        self.assertNotIn(SYNTHETIC_CODE, err)
        self.assertEqual(_FakeStore.calls, [("universal", 600)])

    def test_missing_store_api_fails_clearly_without_traceback_or_code(self):
        cfg = _FakeConfig(auth_mode="invite", configured=True)
        rc, out, err = self._invoke(
            cfg,
            _NoInviteStore,
            ["device-invite"],
        )
        self.assertEqual(rc, 2)
        self.assertEqual(out, "")
        self.assertIn("不支持设备邀请码接口", err)
        self.assertNotIn(SYNTHETIC_CODE, err)
        self.assertEqual(_NoInviteStore.init_dirs, ["synthetic-state-not-opened"])

    def test_invalid_store_return_is_not_printed(self):
        for bad_code in ("", "has whitespace", "line1\nline2", "\x1b[31mred", 123):
            with self.subTest(bad_code=bad_code):
                _FakeStore.calls = []
                _FakeStore.code = bad_code
                cfg = _FakeConfig(auth_mode="invite", configured=True)
                rc, out, err = self._invoke(
                    cfg,
                    _FakeStore,
                    ["device-invite"],
                )
                self.assertEqual(rc, 1)
                self.assertEqual(out, "")
                self.assertIn("无效", err)
                self.assertEqual(_FakeStore.calls, [("universal", 600)])

    def test_ps1_script_static_safety_contract(self):
        script_path = os.path.join(REMOTE_DIR, "scripts", "device-invite.ps1")
        self.assertTrue(os.path.isfile(script_path), script_path)
        with open(script_path, encoding="utf-8") as handle:
            text = handle.read()

        # Fixed WSL distro, direct --exec admin binary; no account prompt or binding.
        self.assertIn("$Distro = 'OwuMobile'", text)
        self.assertIn("$AdminBin = '/usr/local/sbin/owu-remote-admin'", text)
        self.assertIn("'--exec', $AdminBin, 'device-invite'", text)
        self.assertNotIn("'--account'", text)
        self.assertNotIn("Read-Host", text)
        self.assertIn("ArgumentList.Add", text)
        self.assertIn("System.Windows.Forms", text)
        self.assertIn("600 秒", text)
        self.assertIn("旧邀请码会失效", text)
        self.assertIn("手动选中", text)
        self.assertNotIn("Write-Output", text)
        self.assertNotIn("Write-Host $inviteCode", text)
        for forbidden in (
            "Set-Clipboard",
            "clip.exe",
            "Out-File",
            "Set-Content",
            "Add-Content",
            "Start-Transcript",
            "Invoke-Expression",
            "iex ",
            "bash -c",
            "--command",
        ):
            self.assertNotIn(forbidden, text, forbidden)


if __name__ == "__main__":
    unittest.main()