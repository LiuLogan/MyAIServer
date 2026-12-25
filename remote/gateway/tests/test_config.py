import unittest

from owu_remote.config import Config


class ConfigTest(unittest.TestCase):
    def test_defaults_fail_closed(self):
        cfg = Config.from_env({})
        self.assertFalse(cfg.configured)
        self.assertEqual(cfg.upstream, "http://127.0.0.1:18080")
        self.assertEqual(cfg.listen_host, "127.0.0.1")
        self.assertEqual(cfg.listen_port, 18443)

    def test_non_loopback_listen_rejected(self):
        with self.assertRaises(ValueError):
            Config.from_env({"OWU_REMOTE_LISTEN": "0.0.0.0:18443"})

    def test_non_loopback_upstream_rejected(self):
        with self.assertRaises(ValueError):
            Config.from_env({"OWU_REMOTE_UPSTREAM": "http://8.8.8.8:18080"})

    def test_http_non_loopback_origin_rejected(self):
        with self.assertRaises(ValueError):
            Config.from_env({"OWU_REMOTE_PUBLIC_ORIGIN": "http://owu.test"})

    def test_http_loopback_origin_allowed(self):
        cfg = Config.from_env(
            {"OWU_REMOTE_PUBLIC_ORIGIN": "http://127.0.0.1:18443"}
        )
        self.assertTrue(cfg.configured)
        self.assertEqual(cfg.public_scheme, "http")

    def test_https_origin_ok(self):
        cfg = Config.from_env({"OWU_REMOTE_PUBLIC_ORIGIN": "https://owu.test"})
        self.assertEqual(cfg.public_host, "owu.test")
        self.assertEqual(cfg.rp_id, "owu.test")
        self.assertTrue(cfg.is_https)

    def test_rp_id_explicit_equal(self):
        cfg = Config.from_env(
            {
                "OWU_REMOTE_PUBLIC_ORIGIN": "https://app.owu.test",
                "OWU_REMOTE_RP_ID": "owu.test",
            }
        )
        self.assertEqual(cfg.rp_id, "owu.test")

    def test_rp_id_mismatch_rejected(self):
        with self.assertRaises(ValueError):
            Config.from_env(
                {
                    "OWU_REMOTE_PUBLIC_ORIGIN": "https://owu.test",
                    "OWU_REMOTE_RP_ID": "other.example",
                }
            )

    def test_origin_path_rejected(self):
        with self.assertRaises(ValueError):
            Config.from_env({"OWU_REMOTE_PUBLIC_ORIGIN": "https://owu.test/foo"})

    def test_origin_query_rejected(self):
        with self.assertRaises(ValueError):
            Config.from_env({"OWU_REMOTE_PUBLIC_ORIGIN": "https://owu.test?a=1"})

    def test_origin_userinfo_rejected(self):
        with self.assertRaises(ValueError):
            Config.from_env(
                {"OWU_REMOTE_PUBLIC_ORIGIN": "https://user@owu.test"}
            )

    def test_bad_integer_rejected(self):
        with self.assertRaises(ValueError):
            Config.from_env({"OWU_REMOTE_SESSION_TTL": "not-a-number"})

    def test_trailing_slash_stripped(self):
        cfg = Config.from_env({"OWU_REMOTE_PUBLIC_ORIGIN": "https://owu.test/"})
        self.assertEqual(cfg.public_origin, "https://owu.test")


if __name__ == "__main__":
    unittest.main()
