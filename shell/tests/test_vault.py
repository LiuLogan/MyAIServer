"""Offline tests for the OWU-013 credential vault.

Run from ``shell/``:
    ..\\.local\\shell-venv\\Scripts\\python.exe -m unittest tests.test_vault -v

Uses a temporary data directory only; never touches ``.local/shell``.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from owu_shell.vault import (
    ENC_NAME,
    META_NAME,
    Vault,
    VaultCorrupted,
    VaultError,
    VaultKeyNotFound,
    VaultLocked,
    VaultNameError,
    VaultNotConfigured,
    VaultStatus,
    VaultWrongPassword,
    probe_vault,
)

MASTER = "master-pw-1234"
OTHER = "other-pw-5678"
SECRET_NAME = "openwebui_admin"
SECRET_VALUE = "zlx-uniq-s3cr3t-42"


class VaultTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _enc_bytes(self) -> bytes:
        return (self.data_dir / ENC_NAME).read_bytes()

    def _meta_text(self) -> str:
        return (self.data_dir / META_NAME).read_text(encoding="utf-8")

    def _make_unlocked(self, password: str = MASTER) -> Vault:
        vault = Vault(self.data_dir)
        vault.create(password)
        vault.set_secret(SECRET_NAME, SECRET_VALUE)
        return vault


class VaultRoundtripTests(VaultTestBase):
    def test_create_set_get_list(self) -> None:
        vault = self._make_unlocked()
        self.assertEqual(vault.list_names(), [SECRET_NAME])
        self.assertEqual(vault.get_secret(SECRET_NAME), SECRET_VALUE)
        self.assertEqual(vault.status(), VaultStatus.READY)

    def test_reopen_with_password(self) -> None:
        self._make_unlocked()
        reopened = Vault(self.data_dir, MASTER)
        self.assertEqual(reopened.get_secret(SECRET_NAME), SECRET_VALUE)
        self.assertEqual(reopened.list_names(), [SECRET_NAME])

    def test_delete_secret(self) -> None:
        vault = self._make_unlocked()
        vault.delete_secret(SECRET_NAME)
        self.assertEqual(vault.list_names(), [])
        with self.assertRaises(VaultKeyNotFound):
            vault.get_secret(SECRET_NAME)

    def test_lock_then_read_rejected(self) -> None:
        vault = self._make_unlocked()
        vault.lock()
        self.assertEqual(vault.status(), VaultStatus.LOCKED)
        with self.assertRaises(VaultLocked):
            vault.get_secret(SECRET_NAME)
        with self.assertRaises(VaultLocked):
            vault.list_names()

    def test_get_missing_secret_raises(self) -> None:
        vault = self._make_unlocked()
        with self.assertRaises(VaultKeyNotFound):
            vault.get_secret("no_such_key")

    def test_invalid_name_rejected(self) -> None:
        vault = self._make_unlocked()
        with self.assertRaises(VaultNameError):
            vault.set_secret("bad name!", SECRET_VALUE)
        with self.assertRaises(VaultNameError):
            vault.get_secret("bad name!")

    def test_unlock_not_configured(self) -> None:
        with self.assertRaises(VaultNotConfigured):
            Vault(self.data_dir).unlock(MASTER)


class VaultPasswordTests(VaultTestBase):
    def test_wrong_password_rejected(self) -> None:
        self._make_unlocked()
        with self.assertRaises(VaultWrongPassword):
            Vault(self.data_dir).unlock(OTHER)

    def test_rotate_old_invalid_new_valid(self) -> None:
        vault = self._make_unlocked()
        vault.rotate_master_password(MASTER, OTHER)
        with self.assertRaises(VaultWrongPassword):
            Vault(self.data_dir).unlock(MASTER)
        reopened = Vault(self.data_dir, OTHER)
        self.assertEqual(reopened.get_secret(SECRET_NAME), SECRET_VALUE)

    def test_rotate_same_password_rejected(self) -> None:
        vault = self._make_unlocked()
        with self.assertRaises(VaultError):
            vault.rotate_master_password(MASTER, MASTER)

    def test_rotate_wrong_old_password_rejected(self) -> None:
        vault = self._make_unlocked()
        with self.assertRaises(VaultWrongPassword):
            vault.rotate_master_password(OTHER, "brand-new-9999")


class VaultTamperTests(VaultTestBase):
    def test_tamper_ciphertext_detected(self) -> None:
        self._make_unlocked()
        frame = bytearray(self._enc_bytes())
        # 密文区从帧头 73 字节开始；翻转最后一个密文字节。
        frame[-1] ^= 0xFF
        (self.data_dir / ENC_NAME).write_bytes(bytes(frame))
        with self.assertRaises((VaultWrongPassword, VaultCorrupted)):
            Vault(self.data_dir).unlock(MASTER)

    def test_tamper_nonce_detected(self) -> None:
        self._make_unlocked()
        frame = bytearray(self._enc_bytes())
        frame[20] ^= 0xFF  # nonce 区（17:33）
        (self.data_dir / ENC_NAME).write_bytes(bytes(frame))
        with self.assertRaises((VaultWrongPassword, VaultCorrupted)):
            Vault(self.data_dir).unlock(MASTER)

    def test_tamper_meta_json_detected(self) -> None:
        self._make_unlocked()
        (self.data_dir / META_NAME).write_text("{not-json", encoding="utf-8")
        self.assertEqual(probe_vault(self.data_dir), VaultStatus.CORRUPTED)
        with self.assertRaises(VaultCorrupted):
            Vault(self.data_dir).unlock(MASTER)

    def test_truncated_frame_corrupted(self) -> None:
        self._make_unlocked()
        (self.data_dir / ENC_NAME).write_bytes(self._enc_bytes()[:10])
        self.assertEqual(probe_vault(self.data_dir), VaultStatus.CORRUPTED)
        with self.assertRaises(VaultCorrupted):
            Vault(self.data_dir).unlock(MASTER)

    def test_missing_one_file_corrupted(self) -> None:
        self._make_unlocked()
        (self.data_dir / META_NAME).unlink()
        self.assertEqual(probe_vault(self.data_dir), VaultStatus.CORRUPTED)


class VaultRandomnessTests(VaultTestBase):
    def test_two_vaults_same_password_differ(self) -> None:
        first = Path(self.tmp.name) / "a"
        second = Path(self.tmp.name) / "b"
        Vault(first).create(MASTER)
        Vault(second).create(MASTER)
        self.assertNotEqual(
            (first / ENC_NAME).read_bytes(), (second / ENC_NAME).read_bytes()
        )

    def test_repeated_write_refreshes_nonce_and_ciphertext(self) -> None:
        vault = self._make_unlocked()
        first_frame = self._enc_bytes()
        vault.set_secret("second_key", "another-value-77")
        second_frame = self._enc_bytes()
        self.assertNotEqual(first_frame, second_frame)
        # nonce 区（17:33）应当不同。
        self.assertNotEqual(first_frame[17:33], second_frame[17:33])


class VaultPersistenceTests(VaultTestBase):
    def test_no_temp_files_left_after_write(self) -> None:
        vault = self._make_unlocked()
        vault.set_secret("third_key", "third-value-88")
        leftovers = [p.name for p in self.data_dir.iterdir() if ".tmp." in p.name]
        self.assertEqual(leftovers, [])

    def test_file_permissions_restrictive_on_posix(self) -> None:
        self._make_unlocked()
        if os.name == "nt":
            self.assertTrue((self.data_dir / ENC_NAME).exists())
            self.assertTrue((self.data_dir / META_NAME).exists())
            return
        for name in (ENC_NAME, META_NAME):
            mode = (self.data_dir / name).stat().st_mode
            self.assertEqual(mode & 0o077, 0, f"{name} 组/其他权限位应为 0")

    def test_plaintext_not_on_disk(self) -> None:
        self._make_unlocked()
        enc = self._enc_bytes()
        meta = self._meta_text()
        self.assertNotIn(SECRET_VALUE.encode("utf-8"), enc)
        self.assertNotIn(SECRET_VALUE, meta)
        # 凭据名也不应出现在元数据文件中（只留在加密载荷内）。
        self.assertNotIn(SECRET_NAME, meta)

    def test_repeated_init_does_not_corrupt(self) -> None:
        vault = self._make_unlocked()
        with self.assertRaises(VaultError):
            Vault(self.data_dir).create(OTHER)
        # 原保险箱数据完好。
        reopened = Vault(self.data_dir, MASTER)
        self.assertEqual(reopened.get_secret(SECRET_NAME), SECRET_VALUE)
        self.assertEqual(vault.list_names(), [SECRET_NAME])


class VaultProbeTests(VaultTestBase):
    def test_probe_unconfigured(self) -> None:
        self.assertEqual(probe_vault(self.data_dir), VaultStatus.UNCONFIGURED)

    def test_probe_locked_after_create(self) -> None:
        self._make_unlocked()
        # 磁盘探测不持有解锁态，已初始化文件存在即“已锁定”。
        self.assertEqual(probe_vault(self.data_dir), VaultStatus.LOCKED)

    def test_check_integrity_report(self) -> None:
        vault = self._make_unlocked()
        ok, message = vault.check_integrity()
        self.assertTrue(ok)
        self.assertIsInstance(message, str)

    def test_exception_and_repr_do_not_leak_plaintext(self) -> None:
        vault = self._make_unlocked()
        repr_text = repr(vault)
        self.assertNotIn(SECRET_VALUE, repr_text)
        try:
            vault.get_secret("missing_key_xyz")
        except VaultError as exc:
            self.assertNotIn(SECRET_VALUE, str(exc))
        # 错误主密码异常文本不含明文值。
        try:
            Vault(self.data_dir).unlock(OTHER)
        except VaultWrongPassword as exc:
            self.assertNotIn(SECRET_VALUE, str(exc))


class VaultCliTests(VaultTestBase):
    """CLI 非交互路径：全部走环境变量注入，不触发 getpass 阻塞。"""

    def _run_cli(self, *argv: str) -> int:
        script = Path(__file__).resolve().parents[2] / "scripts" / "owu-vault.py"
        spec = importlib.util.spec_from_file_location("owu_vault_cli", script)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.main(["--data-dir", str(self.data_dir), *argv])

    def test_cli_init_set_status_export(self) -> None:
        env = {
            "OWU_VAULT_NEW_PASSWORD": MASTER,
            "OWU_VAULT_PASSWORD": MASTER,
            "OWU_VAULT_SECRET_VALUE": SECRET_VALUE,
        }
        with patch.dict(os.environ, env, clear=False):
            self.assertEqual(self._run_cli("init"), 0)
            self.assertEqual(self._run_cli("set", SECRET_NAME), 0)
            self.assertEqual(self._run_cli("status"), 0)
            self.assertEqual(self._run_cli("export-redacted-check"), 0)
        meta = json.loads(self._meta_text())
        self.assertEqual(meta["secret_count"], 1)

    def test_cli_rotate(self) -> None:
        env = {
            "OWU_VAULT_NEW_PASSWORD": MASTER,
            "OWU_VAULT_PASSWORD": MASTER,
        }
        with patch.dict(os.environ, env, clear=False):
            self.assertEqual(self._run_cli("init"), 0)
        env_rotate = {
            "OWU_VAULT_PASSWORD": MASTER,
            "OWU_VAULT_NEW_PASSWORD": OTHER,
        }
        with patch.dict(os.environ, env_rotate, clear=False):
            self.assertEqual(self._run_cli("rotate"), 0)
        reopened = Vault(self.data_dir, OTHER)
        self.assertEqual(reopened.status(), VaultStatus.READY)


if __name__ == "__main__":
    unittest.main()
