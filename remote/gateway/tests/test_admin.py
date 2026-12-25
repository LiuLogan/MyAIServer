import contextlib
import io
import os
import tempfile
import unittest

from owu_remote import admin
from owu_remote.store import Store


def _write_env(state_dir: str, configured: bool = True) -> str:
    path = os.path.join(state_dir, "env.txt")
    lines = [f"OWU_REMOTE_STATE_DIR={state_dir}\n"]
    if configured:
        lines.append("OWU_REMOTE_PUBLIC_ORIGIN=https://owu.test\n")
        lines.append("OWU_REMOTE_UPSTREAM=http://127.0.0.1:18080\n")
    with open(path, "w", encoding="utf-8") as handle:
        handle.writelines(lines)
    return path


class AdminTest(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="owu-admin-")
        self.env = _write_env(self.state)

    def test_enroll_token_output_and_hashed_storage(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = admin.main(["--config-file", self.env, "enroll-token"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("ENROLL_URL=https://owu.test/__owu_remote/enroll#token=", text)
        token = text.split("#token=", 1)[1].strip().split()[0]

        store = Store(self.state)
        self.assertEqual(store.count_pending_tokens(), 1)
        store.close()

        with open(os.path.join(self.state, "state.db"), "rb") as handle:
            db_bytes = handle.read()
        self.assertNotIn(token.encode("utf-8"), db_bytes)

    def test_token_only_flag(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            admin.main(["--config-file", self.env, "enroll-token", "--token-only"])
        token = out.getvalue().strip()
        self.assertNotIn("ENROLL_URL", token)
        self.assertGreater(len(token), 20)

    def test_enroll_token_unconfigured_exit_2(self):
        env = _write_env(self.state, configured=False)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = admin.main(["--config-file", env, "enroll-token"])
        self.assertEqual(code, 2)

    def test_list_delete_status_reset(self):
        store = Store(self.state)
        prefix = store.add_credential(
            os.urandom(32), b"pubkey", 0, "laptop", ["internal"], "platform", False
        )
        store.close()

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            admin.main(["--config-file", self.env, "list-credentials"])
        self.assertIn(prefix, out.getvalue())

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            admin.main(["--config-file", self.env, "status"])
        status = out.getvalue()
        self.assertIn("configured=True", status)
        self.assertIn("public_origin=https://owu.test", status)
        self.assertIn("credentials=1", status)

        with contextlib.redirect_stdout(io.StringIO()):
            admin.main(["--config-file", self.env, "delete-credential", prefix])
        store = Store(self.state)
        self.assertEqual(len(store.list_credentials()), 0)
        store.close()

        store = Store(self.state)
        store.add_credential(os.urandom(32), b"pk", 0, "x", [], "platform", False)
        store.close()
        with contextlib.redirect_stdout(io.StringIO()):
            admin.main(["--config-file", self.env, "reset-all", "--purge-credentials"])
        store = Store(self.state)
        self.assertEqual(len(store.list_credentials()), 0)
        self.assertEqual(store.count_active_sessions(), 0)
        self.assertEqual(store.count_pending_tokens(), 0)
        store.close()

    def test_status_does_not_leak_secret(self):
        store = Store(self.state)
        secret = "raw-token-abcdefghijklmnop"
        store.create_enroll_token(300)
        store.close()

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            admin.main(["--config-file", self.env, "status"])
        self.assertNotIn(secret, out.getvalue())


if __name__ == "__main__":
    unittest.main()
