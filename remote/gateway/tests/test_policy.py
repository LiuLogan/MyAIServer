import unittest

from owu_remote.policy import classify_path, safe_next


FORBIDDEN = [
    "/siwc",
    "/siwc/",
    "/api/v1/siwc",
    "/api/siwc",
    "/auth/callback",
    "/admin",
    "/admin/",
    "/api/v1/functions",
    "/s",
    "/api/v1/shares",
    "/terminal",
    "/terminals",
    "/ws/terminal",
    "/ws/terminals",
    "/openai/config",
    "/openai/verify",
    "/ollama",
    "/api/v1/auths/admin",
    "/api/v1/terminals/config",
    "/api/v1/configs",
    "/api/v1/auths/signup",
    "/api/v1/chats/share",
    "/api/v1/chats/abc/share",
]

BYPASS = [
    "//admin",
    "/./admin",
    "/foo/../admin",
    "/%61dmin",
    "/admin%2f..",
    "/api/v1/configs%2fmachines",
    "/API/V1/CONFIGS",
    "/api/v1/chats/abc/share",
    "/api/v1/chats/share",
    "/ws/socket.io/../../admin",
    "/x/%2e%2e/admin",
    # double / triple percent-encoding (security review P1-2)
    "/%252e%252e/admin",
    "/api/v1/%252e%252e/admin",
    "/api/v1/configs%252fmachines",
    "/api/v1/configs%25252fmachines",
    "/%252fadmin",
    "/%252e%252e/%252e%252e/admin",
]

ALLOWED = [
    "/",
    "/auth",
    "/api/v1/models",
    "/api/v1/chats/abc",
    "/api/chat/completions",
    "/ws/socket.io/",
    "/api/v1/files",
    # 合法的已编码空格（多轮解码后仍不是封禁路由，不应被误杀）
    "/api/v1/files/a%2520b",
]


class PolicyTest(unittest.TestCase):
    def test_forbidden_routes(self):
        for path in FORBIDDEN:
            kind, _ = classify_path(path)
            self.assertEqual(kind, "forbidden", path)

    def test_bypass_attempts_blocked(self):
        for path in BYPASS:
            kind, _ = classify_path(path)
            self.assertIn(kind, ("bad", "forbidden"), path)

    def test_allowed_routes(self):
        for path in ALLOWED:
            kind, _ = classify_path(path)
            self.assertEqual(kind, "ok", path)

    def test_backslash_rejected(self):
        self.assertEqual(classify_path("/admin\\..")[0], "bad")

    def test_control_char_rejected(self):
        self.assertEqual(classify_path("/admin%00")[0], "bad")

    def test_safe_next(self):
        self.assertEqual(safe_next(None), "/")
        self.assertEqual(safe_next(""), "/")
        self.assertEqual(safe_next("/chat/1"), "/chat/1")
        self.assertEqual(safe_next("//evil.example"), "/")
        self.assertEqual(safe_next("/\\evil"), "/")
        self.assertEqual(safe_next("https://evil.example"), "/")
        self.assertEqual(safe_next("/__owu_remote/account"), "/")
        self.assertEqual(safe_next("/api/v1/models"), "/api/v1/models")


if __name__ == "__main__":
    unittest.main()
