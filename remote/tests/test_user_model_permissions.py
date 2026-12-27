"""Synthetic tests for per-user frontend model visibility (stage 1).

Scope under test (frontend-only filtering):
* administrator manage endpoints for user model permissions enforce the same
  admin-session / CSRF / Origin / ordinary-session rules as the rest of the
  manage page;
* default policy is "all models" for every user (including new users);
* an explicitly restricted user gets a filtered ``GET /api/models`` /
  ``/api/models/base`` list, other users are unaffected;
* an empty allow-list means the restricted user sees no models;
* ``mode=all`` clears the restriction again;
* invalid usernames / model ids / modes are rejected.

Direct model invocation (chat/completions) is intentionally NOT enforced in
this stage and is not covered here.  All tests use temporary state dirs and
the in-process mock upstream; no real service, DB or network is touched.
"""

from __future__ import annotations

import os
import tempfile
import unittest

from harness import EVIL_ORIGIN, MOCK_MODEL_IDS, PUBLIC_ORIGIN, SELF, Harness
from va import VirtualAuthenticator
from owu_remote import device_gateway as dg

OPTIONS = f"{SELF}/manage/options"
VERIFY = f"{SELF}/manage/verify"
DATA = f"{SELF}/manage/data"
MODELS = f"{SELF}/manage/models"


def model_ids(payload) -> list[str]:
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        return []
    return [m.get("id") for m in data if isinstance(m, dict)]


class UserModelPermissionTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.h1 = Harness(upstream_port=0)
        await self.h1.start()
        self.va_phone = VirtualAuthenticator(
            rp_id=self.h1.cfg.rp_id, origin=PUBLIC_ORIGIN
        )
        r, _ = await self.h1.enroll(self.va_phone, label="phone")
        self.assertEqual(r.status, 200)
        self.phone = {
            c["label"]: c for c in self.h1.store.list_credentials()
        }["phone"]

        self.catalog_path = os.path.join(
            self.h1.tmp, "no-such-model-catalog.json"
        )
        self.h2 = Harness(
            env_extra={
                "OWU_REMOTE_AUTH_MODE": "invite",
                "OWU_REMOTE_MANAGE_CREDENTIAL_ID": self.phone["id_prefix"],
                "OWU_REMOTE_MAX_FAILURES": "50",
                "OWU_REMOTE_LOG_LEVEL": "WARNING",
                "OWU_REMOTE_MODEL_CATALOG": self.catalog_path,
            },
            upstream_port=self.h1.internal_upstream.port,
        )
        self.h2.tmp = self.h1.tmp
        await self.h2.start()
        self.h2.clear_cookies()

    async def asyncTearDown(self):
        try:
            if getattr(self, "h2", None) is not None:
                self.h2.clear_cookies()
                await self.h2.stop()
        finally:
            if getattr(self, "h1", None) is not None:
                await self.h1.stop()

    # --- helpers ---------------------------------------------------------

    def _register_user(self, username: str, password: str = "synthetic-pass-1") -> str:
        """Create a device user + gateway session directly (no sign-in)."""
        email = dg.native_email_for_username(username)
        code = self.h2.store.create_device_invite(ttl=600)
        token = f"synthetic-session-{username}"
        ok = self.h2.store.complete_device_registration(
            username, email, code, token, 3600
        )
        self.assertTrue(ok, "device registration helper failed")
        return token

    async def _enter(self) -> dict:
        r = await self.h2.post(OPTIONS, {})
        self.assertEqual(r.status, 200)
        data = await r.json()
        assertion = self.va_phone.authenticate(data["options"])
        v = await self.h2.post(
            VERIFY, {"flow": data["flow"], "credential": assertion}
        )
        self.assertEqual(v.status, 200)
        return await v.json()

    async def _save(self, body: dict, **kwargs):
        return await self.h2.post(MODELS, body, **kwargs)

    async def _list_for(self, token: str, path: str = "/api/models"):
        return await self.h2.get(path, cookie=f"owu_remote_session={token}")

    # --- tests -----------------------------------------------------------

    async def test_manage_page_renders_model_permission_tab(self):
        self.h2.clear_cookies()
        r = await self.h2.get(f"{SELF}/manage", headers={"Accept": "text/html"})
        self.assertEqual(r.status, 200)
        text = await r.text()
        self.assertIn("用户模型权限", text)
        self.assertIn("/__owu_remote/manage/models", text)
        self.assertIn("仅前端不可选", text)

    async def test_models_endpoint_rejects_unauthenticated_ordinary_and_bad_origin(self):
        token = self._register_user("alice")
        body = {"username": "alice", "mode": "restricted", "models": []}

        # 1) no admin session at all -> 401
        self.h2.clear_cookies()
        r = await self._save(body)
        self.assertEqual(r.status, 401)

        # 2) ordinary signed-in user -> 403 (even with valid Origin)
        r = await self._save(
            body, cookie=f"owu_remote_session={token}"
        )
        self.assertEqual(r.status, 403)

        # 3) administrator session but bad Origin -> 403
        await self._enter()
        r = await self._save(body, origin=EVIL_ORIGIN)
        self.assertEqual(r.status, 403)

        # 4) administrator session but ordinary session cookie present -> 403
        r = await self._save(body, cookie=f"owu_remote_session={token}")
        self.assertEqual(r.status, 403)

        # 5) non-JSON body -> 415
        r = await self.h2.post(
            MODELS, None, headers={"Content-Type": "text/plain"}
        )
        self.assertEqual(r.status, 415)

        # nothing was stored by any rejected attempt
        self.assertIsNone(self.h2.store.get_user_model_permissions("alice"))

        # 6) valid admin call still works afterwards
        self.h2.clear_cookies()
        await self._enter()
        r = await self._save(body)
        self.assertEqual(r.status, 200)

    async def test_default_all_models_for_existing_and_new_users(self):
        token_a = self._register_user("alice")
        token_b = self._register_user("bob")
        self.h2.clear_cookies()

        data = await self._enter()
        self.assertEqual(len(data["models"]), 9)
        self.assertEqual(
            [m["id"] for m in data["models"]], list(MOCK_MODEL_IDS)
        )
        self.assertEqual(data["model_permissions"]["alice"]["mode"], "all")
        self.assertEqual(data["model_permissions"]["bob"]["mode"], "all")

        # unrestricted users see every model from upstream
        r = await self._list_for(token_a)
        self.assertEqual(r.status, 200)
        self.assertEqual(set(model_ids(await r.json())), set(MOCK_MODEL_IDS))
        r = await self._list_for(token_b)
        self.assertEqual(set(model_ids(await r.json())), set(MOCK_MODEL_IDS))

        # a brand-new user created later is unrestricted by default
        token_c = self._register_user("carol")
        r = await self._list_for(token_c)
        self.assertEqual(set(model_ids(await r.json())), set(MOCK_MODEL_IDS))

    async def test_restrict_filters_list_persists_and_is_user_isolated(self):
        token_a = self._register_user("alice")
        token_b = self._register_user("bob")
        self.h2.clear_cookies()
        await self._enter()

        chosen = ["gpt-5.6-luna", "gpt-6-sol"]
        r = await self._save(
            {"username": "alice", "mode": "restricted", "models": chosen}
        )
        self.assertEqual(r.status, 200)
        payload = await r.json()
        self.assertEqual(payload["saved"]["username"], "alice")
        self.assertEqual(payload["saved"]["mode"], "restricted")
        self.assertEqual(payload["saved"]["models"], chosen)
        self.assertEqual(
            payload["model_permissions"]["alice"],
            {"mode": "restricted", "models": chosen},
        )
        self.assertEqual(payload["model_permissions"]["bob"]["mode"], "all")

        # persisted in state.db
        stored = self.h2.store.get_user_model_permissions("alice")
        self.assertTrue(stored["restricted"])
        self.assertEqual(stored["models"], chosen)

        # admin data re-read keeps the restriction (refresh page does not lose it)
        r = await self.h2.post(DATA, {})
        self.assertEqual(r.status, 200)
        reread = await r.json()
        self.assertEqual(
            reread["model_permissions"]["alice"]["models"], chosen
        )

        # restricted user's model lists are filtered; fields of kept models intact
        r = await self._list_for(token_a)
        self.assertEqual(r.status, 200)
        body = await r.json()
        self.assertEqual(set(model_ids(body)), set(chosen))
        kept = {m["id"]: m for m in body["data"]}
        self.assertEqual(kept["gpt-5.6-luna"]["source"], "chatgpt-connect")
        self.assertEqual(
            kept["gpt-5.6-luna"]["name"], "ChatGPT/gpt-5.6-luna"
        )
        r = await self._list_for(token_a, "/api/models/base")
        self.assertEqual(r.status, 200)
        self.assertEqual(set(model_ids(await r.json())), set(chosen))

        # other users are unaffected
        r = await self._list_for(token_b)
        self.assertEqual(set(model_ids(await r.json())), set(MOCK_MODEL_IDS))
        r = await self._list_for(token_b, "/api/models/base")
        self.assertEqual(set(model_ids(await r.json())), set(MOCK_MODEL_IDS))

        # modify the restriction (replace list)
        r = await self._save(
            {
                "username": "alice",
                "mode": "restricted",
                "models": ["gpt-6.3-astra"],
            }
        )
        self.assertEqual(r.status, 200)
        r = await self._list_for(token_a)
        self.assertEqual(model_ids(await r.json()), ["gpt-6.3-astra"])

    async def test_empty_list_means_no_models_and_mode_all_restores(self):
        token_a = self._register_user("alice")
        self.h2.clear_cookies()
        await self._enter()

        r = await self._save(
            {"username": "alice", "mode": "restricted", "models": []}
        )
        self.assertEqual(r.status, 200)
        payload = await r.json()
        self.assertEqual(payload["model_permissions"]["alice"]["mode"], "restricted")
        self.assertEqual(payload["model_permissions"]["alice"]["models"], [])

        r = await self._list_for(token_a)
        self.assertEqual(r.status, 200)
        self.assertEqual(model_ids(await r.json()), [])

        # clearing the restriction returns the user to default-open
        r = await self._save({"username": "alice", "mode": "all"})
        self.assertEqual(r.status, 200)
        payload = await r.json()
        self.assertEqual(payload["model_permissions"]["alice"]["mode"], "all")
        self.assertEqual(
            payload["model_permissions"]["alice"]["models"], list(MOCK_MODEL_IDS)
        )
        self.assertIsNone(self.h2.store.get_user_model_permissions("alice"))

        r = await self._list_for(token_a)
        self.assertEqual(set(model_ids(await r.json())), set(MOCK_MODEL_IDS))

    async def test_invalid_user_model_or_mode_rejected(self):
        self._register_user("alice")
        self.h2.clear_cookies()
        await self._enter()

        bad_bodies = [
            {"username": "ghost", "mode": "restricted", "models": []},
            {"username": "", "mode": "restricted", "models": []},
            {"username": "alice", "mode": "weird", "models": []},
            {"username": "alice", "mode": "restricted"},
            {"username": "alice", "mode": "restricted", "models": "not-a-list"},
            {
                "username": "alice",
                "mode": "restricted",
                "models": ["not-a-real-model"],
            },
            {
                "username": "alice",
                "mode": "restricted",
                "models": ["gpt-5.6-luna", 123],
            },
            {
                "username": "alice",
                "mode": "restricted",
                "models": list(MOCK_MODEL_IDS) + ["gpt-5.6-luna"],
            },
        ]
        for body in bad_bodies:
            r = await self._save(body)
            self.assertEqual(r.status, 400, f"body={body!r}")
        self.assertIsNone(self.h2.store.get_user_model_permissions("alice"))

        # duplicate valid ids are deduplicated rather than rejected
        r = await self._save(
            {
                "username": "alice",
                "mode": "restricted",
                "models": ["gpt-6-sol", "gpt-6-sol", "gpt-5.6-luna"],
            }
        )
        self.assertEqual(r.status, 200)
        payload = await r.json()
        self.assertEqual(
            payload["saved"]["models"], ["gpt-6-sol", "gpt-5.6-luna"]
        )

    async def test_catalog_file_overrides_builtin_catalog(self):
        self._register_user("alice")
        with open(self.catalog_path, "w", encoding="utf-8") as fh:
            fh.write(
                '{"models":[{"id":"gpt-5.6-luna","name":"ChatGPT/GPT-5.6-Luna"},'
                '{"id":"gpt-6-sol","name":"ChatGPT/GPT-6-Sol"}]}'
            )
        self.h2.clear_cookies()
        await self._enter()

        r = await self.h2.post(DATA, {})
        data = await r.json()
        self.assertEqual(
            [m["id"] for m in data["models"]], ["gpt-5.6-luna", "gpt-6-sol"]
        )
        self.assertEqual(data["models"][0]["name"], "ChatGPT/GPT-5.6-Luna")
        # ids outside the catalog are rejected once a catalog is configured
        r = await self._save(
            {
                "username": "alice",
                "mode": "restricted",
                "models": ["gpt-6.3-astra"],
            }
        )
        self.assertEqual(r.status, 400)


if __name__ == "__main__":
    unittest.main()