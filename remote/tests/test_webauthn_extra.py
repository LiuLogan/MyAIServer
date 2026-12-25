"""Extra offline WebAuthn/Passkey coverage.

Complements ``test_flow.py`` / ``test_cookies.py`` / ``test_policy.py`` with
gaps that did not fit the existing scenarios:

- Challenge store semantics: injected-clock expiry, one-shot consume, kind
  binding (auth vs enroll), unknown flow -- no long sleeps.
- Ceremony type mixing: an auth challenge presented to enroll verify and vice
  versa; unknown flow ids.
- RP ID / Origin: options echo the configured RP ID; a clientData with a foreign
  origin and an authenticatorData carrying a foreign RP id hash are rejected.
- Account append: logged-out calls are 401; a successful append keeps the
  original credential, does not mint a second session, and the account page
  lists both passkeys.
- Enroll token: store-level single consumption (atomic), used token rejected
  at verify time; label sanitization.

Everything runs against the in-process Harness (loopback only); no real
browser, no deployment port, no production state.
"""

from __future__ import annotations

import base64
import hashlib
import json
import tempfile
import unittest

from harness import Harness, PUBLIC_ORIGIN, EVIL_ORIGIN, SELF
from va import VirtualAuthenticator

from owu_remote.app import _sanitize_label
from owu_remote.challenges import ChallengeStore
from owu_remote.store import Store, CredentialExistsError
from owu_remote.webauthn_flow import _uv
from webauthn.helpers.structs import (
    UserVerificationRequirement,
)


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64u(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# ---------------------------------------------------------------------------
# Challenge store: pure unit tests with an injected clock (no HTTP, no sleep)
# ---------------------------------------------------------------------------


class ChallengeStoreUnitTest(unittest.TestCase):
    def setUp(self) -> None:
        self.now = 1000.0
        self.store = ChallengeStore(clock=lambda: self.now)

    def test_one_shot_consume(self) -> None:
        flow = self.store.create("auth", b"challenge-bytes", 30)
        record = self.store.pop(flow, "auth")
        self.assertIsNotNone(record)
        self.assertEqual(record.challenge, b"challenge-bytes")
        # Second pop must find nothing: the entry was consumed on first verify.
        self.assertIsNone(self.store.pop(flow, "auth"))

    def test_kind_mismatch_is_rejected_both_directions(self) -> None:
        auth_flow = self.store.create("auth", b"a", 30)
        enroll_flow = self.store.create("enroll", b"e", 30)
        # An auth challenge must not be consumable through the enroll ceremony.
        self.assertIsNone(self.store.pop(auth_flow, "enroll"))
        # ...and an enroll challenge must not be consumable through auth.
        self.assertIsNone(self.store.pop(enroll_flow, "auth"))

    def test_expired_challenge_rejected(self) -> None:
        flow = self.store.create("auth", b"c", 30)
        self.now += 31  # advance past TTL without sleeping
        self.assertIsNone(self.store.pop(flow, "auth"))

    def test_unknown_flow_rejected(self) -> None:
        self.assertIsNone(self.store.pop("no-such-flow", "auth"))
        self.assertIsNone(self.store.pop("no-such-flow", "enroll"))

    def test_challenge_bytes_preserved(self) -> None:
        secret = b"\x00\x01\x02\xff" * 8
        flow = self.store.create("enroll", secret, 30)
        record = self.store.pop(flow, "enroll")
        self.assertIsNotNone(record)
        self.assertEqual(record.challenge, secret)


# ---------------------------------------------------------------------------
# Enroll token store: single consumption and expiry
# ---------------------------------------------------------------------------


class EnrollTokenStoreUnitTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="owu-token-")
        self.now = 1000.0
        self.store = Store(self.tmp, clock=lambda: self.now)

    def tearDown(self) -> None:
        self.store.close()

    def test_consume_token_only_once(self) -> None:
        token = self.store.create_enroll_token(600)
        self.assertTrue(self.store.peek_enroll_token(token))
        self.assertTrue(self.store.consume_enroll_token(token))
        # Re-consumption must fail: the UPDATE filters on used_at IS NULL.
        self.assertFalse(self.store.consume_enroll_token(token))
        self.assertFalse(self.store.peek_enroll_token(token))

    def test_expired_token_consume_rejected(self) -> None:
        token = self.store.create_enroll_token(1)
        self.now += 2  # past expiry
        self.assertFalse(self.store.peek_enroll_token(token))
        self.assertFalse(self.store.consume_enroll_token(token))


# ---------------------------------------------------------------------------
# Label sanitization and UV mapping: wrapper contract
# ---------------------------------------------------------------------------


class SanitizeLabelUnitTest(unittest.TestCase):
    def test_non_string_becomes_empty(self) -> None:
        self.assertEqual(_sanitize_label(None), "")
        self.assertEqual(_sanitize_label(123), "")
        self.assertEqual(_sanitize_label(["x"]), "")

    def test_strip_and_truncate(self) -> None:
        self.assertEqual(_sanitize_label("  phone  "), "phone")
        long = "a" * 100
        self.assertEqual(_sanitize_label(long), "a" * 64)
        self.assertEqual(_sanitize_label(""), "")


class FlowWrapperUnitTest(unittest.TestCase):
    def test_uv_mapping(self) -> None:
        self.assertIs(_uv(True), UserVerificationRequirement.REQUIRED)
        self.assertIs(_uv(False), UserVerificationRequirement.PREFERRED)


# ---------------------------------------------------------------------------
# Black-box ceremony scenarios through the Harness
# ---------------------------------------------------------------------------


class CeremonyExtraTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.harness = Harness(upstream_port=0)
        await self.harness.start()
        self.va = VirtualAuthenticator(
            rp_id=self.harness.cfg.rp_id, origin=PUBLIC_ORIGIN
        )

    async def asyncTearDown(self) -> None:
        await self.harness.stop()

    async def _enroll_first(self) -> dict:
        """Enroll the first credential; return the enroll/options payload."""
        token = self.harness.new_enroll_token()
        self._last_enroll_token = token
        r = await self.harness.post(
            f"{SELF}/enroll/options", {"token": token, "label": "phone"}
        )
        self.assertEqual(r.status, 200)
        data = await r.json()
        credential = self.va.register(data["options"])
        # Keep the first attestationObject so duplicate-credential regression
        # tests can replay it against a fresh challenge/token.
        self._first_attestation_object = credential["response"]["attestationObject"]
        v = await self.harness.post(
            f"{SELF}/enroll/verify",
            {"flow": data["flow"], "credential": credential,
             "token": token, "label": "phone"},
        )
        self.assertEqual(v.status, 200)
        return data

    def _duplicate_of_first(self, fresh_credential: dict) -> dict:
        """Reuse the first credential's attestationObject (same credential_id)
        on a freshly minted ceremony response."""
        fresh_credential["response"]["attestationObject"] = self._first_attestation_object
        return fresh_credential

    async def _auth_challenge(self) -> tuple[dict, dict]:
        """Request an auth options challenge; return (payload, assertion)."""
        r = await self.harness.post(f"{SELF}/auth/options", {"next": "/"})
        self.assertEqual(r.status, 200)
        data = await r.json()
        assertion = self.va.authenticate(data["options"])
        return data, assertion

    async def _fresh_enroll_options(self) -> dict:
        token = self.harness.new_enroll_token()
        r = await self.harness.post(
            f"{SELF}/enroll/options", {"token": token, "label": "tablet"}
        )
        self.assertEqual(r.status, 200)
        return await r.json()

    # -- RP ID / options shape --------------------------------------------

    async def test_auth_options_rp_id_and_allow_credentials(self) -> None:
        await self._enroll_first()
        r = await self.harness.post(f"{SELF}/auth/options", {"next": "/"})
        self.assertEqual(r.status, 200)
        data = await r.json()
        options = data["options"]
        self.assertEqual(options["rpId"], self.harness.cfg.rp_id)
        # REQUIRE_UV=1 in the harness config maps to "required" on get options.
        self.assertEqual(options["userVerification"], "required")
        allow = options.get("allowCredentials", [])
        self.assertEqual(len(allow), 1)
        stored = self.harness.store.list_credentials()
        self.assertEqual(len(stored), 1)
        self.assertEqual(allow[0]["id"], _b64u(stored[0]["credential_id"]))

    async def test_enroll_options_rp_id_and_exclude_credentials(self) -> None:
        await self._enroll_first()
        data = await self._fresh_enroll_options()
        options = data["options"]
        self.assertEqual(options["rp"]["id"], self.harness.cfg.rp_id)
        self.assertIn("id", options["user"])
        # REQUIRE_UV=1 maps to "required" on authenticatorSelection.
        self.assertEqual(
            options["authenticatorSelection"]["userVerification"], "required"
        )
        exclude = options.get("excludeCredentials", [])
        self.assertEqual(len(exclude), 1)
        stored = self.harness.store.list_credentials()
        self.assertEqual(exclude[0]["id"], _b64u(stored[0]["credential_id"]))

    # -- challenge kind binding --------------------------------------------

    async def test_auth_flow_rejected_at_enroll_verify(self) -> None:
        await self._enroll_first()
        r = await self.harness.post(f"{SELF}/auth/options", {"next": "/"})
        self.assertEqual(r.status, 200)
        auth_flow = (await r.json())["flow"]

        v = await self.harness.post(
            f"{SELF}/enroll/verify",
            {"flow": auth_flow, "credential": {}, "token": "x", "label": "x"},
        )
        self.assertEqual(v.status, 401)

    async def test_enroll_flow_rejected_at_auth_verify(self) -> None:
        await self._enroll_first()
        data = await self._fresh_enroll_options()

        v = await self.harness.post(
            f"{SELF}/auth/verify",
            {"flow": data["flow"], "credential": {}, "next": "/"},
        )
        self.assertEqual(v.status, 401)

    async def test_unknown_flow_rejected_both_endpoints(self) -> None:
        await self._enroll_first()
        v = await self.harness.post(
            f"{SELF}/auth/verify",
            {"flow": "no-such-flow", "credential": {}, "next": "/"},
        )
        self.assertEqual(v.status, 401)
        v = await self.harness.post(
            f"{SELF}/enroll/verify",
            {"flow": "no-such-flow", "credential": {}, "token": "x", "label": "x"},
        )
        self.assertEqual(v.status, 401)

    # -- Origin / RP id on verify ------------------------------------------

    async def test_bad_client_data_origin_enroll_rejected(self) -> None:
        await self._enroll_first()
        data = await self._fresh_enroll_options()
        credential = self.va.register(data["options"])

        # Swap the origin in clientDataJSON to a foreign origin; the rest of
        # the none-attestation response is left untouched.
        client = json.loads(_unb64u(credential["response"]["clientDataJSON"]))
        client["origin"] = EVIL_ORIGIN
        credential["response"]["clientDataJSON"] = _b64u(
            json.dumps(client, separators=(",", ":")).encode("utf-8")
        )

        token = self.harness.new_enroll_token()
        v = await self.harness.post(
            f"{SELF}/enroll/verify",
            {"flow": data["flow"], "credential": credential,
             "token": token, "label": "tablet"},
        )
        self.assertEqual(v.status, 401)

    async def test_wrong_rp_id_hash_rejected(self) -> None:
        await self._enroll_first()
        data, assertion = await self._auth_challenge()

        # Re-play the assertion but replace the RP id hash in authenticatorData
        # with the hash of a foreign RP id.
        auth_data = bytearray(_unb64u(assertion["response"]["authenticatorData"]))
        auth_data[:32] = hashlib.sha256(b"evil.example").digest()
        assertion["response"]["authenticatorData"] = _b64u(bytes(auth_data))

        r2 = await self.harness.post(
            f"{SELF}/auth/verify",
            {"flow": data["flow"], "credential": assertion, "next": "/"},
        )
        self.assertEqual(r2.status, 401)

    # -- account append -----------------------------------------------------

    async def test_account_endpoints_require_session(self) -> None:
        r = await self.harness.post(
            f"{SELF}/account/passkey/options", {"label": "x"}
        )
        self.assertEqual(r.status, 401)
        r = await self.harness.post(
            f"{SELF}/account/passkey/verify",
            {"flow": "x", "credential": {}, "label": "x"},
        )
        self.assertEqual(r.status, 401)

    async def test_account_append_keeps_credential_and_no_new_session(self) -> None:
        await self._enroll_first()
        # Log in so the append calls carry a valid session cookie.
        login_resp, _ = await self.harness.login(self.va)
        self.assertEqual(login_resp.status, 200)

        before = self.harness.store.list_credentials()
        self.assertEqual(len(before), 1)

        r = await self.harness.post(f"{SELF}/account/passkey/options", {"label": "tablet"})
        self.assertEqual(r.status, 200)
        options_data = await r.json()
        exclude = options_data["options"].get("excludeCredentials", [])
        self.assertEqual(len(exclude), 1)

        second_va = VirtualAuthenticator(
            rp_id=self.harness.cfg.rp_id, origin=PUBLIC_ORIGIN
        )
        second_cred = second_va.register(options_data["options"])

        v = await self.harness.post(
            f"{SELF}/account/passkey/verify",
            {"flow": options_data["flow"], "credential": second_cred,
             "label": "tablet"},
        )
        self.assertEqual(v.status, 200)

        # Append must not mint a second session cookie.
        set_cookies = v.headers.getall("Set-Cookie", [])
        self.assertFalse(
            any(c.startswith("owu_remote_session=") for c in set_cookies),
            f"unexpected session cookie: {set_cookies}",
        )

        after = self.harness.store.list_credentials()
        self.assertEqual(len(after), 2)
        # Original credential and its label are retained.
        self.assertEqual(after[0]["credential_id"], before[0]["credential_id"])
        self.assertEqual(after[0]["label"], before[0]["label"])
        self.assertEqual(after[1]["label"], "tablet")

        # The pre-existing session is still valid after the append.
        r = await self.harness.get("/echo")
        self.assertEqual(r.status, 200)

    async def test_account_page_lists_both_credentials(self) -> None:
        await self._enroll_first()
        login_resp, _ = await self.harness.login(self.va)
        self.assertEqual(login_resp.status, 200)

        r = await self.harness.post(f"{SELF}/account/passkey/options", {"label": "tablet"})
        self.assertEqual(r.status, 200)
        options_data = await r.json()
        second_va = VirtualAuthenticator(
            rp_id=self.harness.cfg.rp_id, origin=PUBLIC_ORIGIN
        )
        second_cred = second_va.register(options_data["options"])
        v = await self.harness.post(
            f"{SELF}/account/passkey/verify",
            {"flow": options_data["flow"], "credential": second_cred,
             "label": "tablet"},
        )
        self.assertEqual(v.status, 200)

        page = await self.harness.get(f"{SELF}/account")
        self.assertEqual(page.status, 200)
        html = await page.text()
        self.assertIn("phone", html)
        self.assertIn("tablet", html)

    # -- enroll token at verify time ----------------------------------------

    async def test_used_token_rejected_at_enroll_verify(self) -> None:
        await self._enroll_first()
        # First enrollment consumed its token; replay the original credential
        # with that same token against a fresh options challenge.
        data = await self._fresh_enroll_options()
        credential = self.va.register(data["options"])
        reused_token = self._last_enroll_token
        v = await self.harness.post(
            f"{SELF}/enroll/verify",
            {"flow": data["flow"], "credential": credential,
             "token": reused_token, "label": "phone"},
        )
        self.assertEqual(v.status, 403)


    # -- duplicate credential regression ------------------------------------

    async def test_duplicate_enroll_verify_rejected_409(self) -> None:
        await self._enroll_first()
        self.assertEqual(len(self.harness.store.list_credentials()), 1)

        # Fresh challenge + fresh token, but replay the already-registered
        # attestationObject (same credential_id).
        token = self.harness.new_enroll_token()
        r = await self.harness.post(
            f"{SELF}/enroll/options", {"token": token, "label": "tablet"}
        )
        self.assertEqual(r.status, 200)
        data = await r.json()
        credential = self._duplicate_of_first(self.va.register(data["options"]))

        v = await self.harness.post(
            f"{SELF}/enroll/verify",
            {"flow": data["flow"], "credential": credential,
             "token": token, "label": "tablet"},
        )
        self.assertEqual(v.status, 409)
        body = await v.json()
        self.assertEqual(body["detail"], "credential already exists")
        # Must be a JSON error, not a text/plain traceback.
        self.assertNotIn("text/plain", v.headers.get("Content-Type", ""))
        self.assertEqual(len(self.harness.store.list_credentials()), 1)
        # The duplicate rejection happens before token consumption: the token
        # must not be burned, and no session must be minted.
        self.assertTrue(self.harness.store.peek_enroll_token(token))
        self.assertFalse(
            any(c.startswith("owu_remote_session=") for c in v.headers.getall("Set-Cookie", []))
        )

    async def test_duplicate_account_append_rejected_409(self) -> None:
        await self._enroll_first()
        login_resp, _ = await self.harness.login(self.va)
        self.assertEqual(login_resp.status, 200)
        self.assertEqual(len(self.harness.store.list_credentials()), 1)

        r = await self.harness.post(f"{SELF}/account/passkey/options", {"label": "tablet"})
        self.assertEqual(r.status, 200)
        options_data = await r.json()
        second_va = VirtualAuthenticator(
            rp_id=self.harness.cfg.rp_id, origin=PUBLIC_ORIGIN
        )
        credential = self._duplicate_of_first(second_va.register(options_data["options"]))

        v = await self.harness.post(
            f"{SELF}/account/passkey/verify",
            {"flow": options_data["flow"], "credential": credential,
             "label": "tablet"},
        )
        self.assertEqual(v.status, 409)
        body = await v.json()
        self.assertEqual(body["detail"], "credential already exists")
        self.assertNotIn("text/plain", v.headers.get("Content-Type", ""))
        self.assertEqual(len(self.harness.store.list_credentials()), 1)

        # The pre-existing session remains valid after the rejected append.
        r = await self.harness.get("/echo")
        self.assertEqual(r.status, 200)


class CredentialStoreUnitTest(unittest.TestCase):
    def test_duplicate_add_raises(self) -> None:
        tmp = tempfile.mkdtemp(prefix="owu-cred-")
        store = Store(tmp)
        try:
            kwargs = dict(
                public_key=b"public-key-bytes", sign_count=0, label="x",
                transports=["internal"], device_type="platform", backed_up=False,
            )
            store.add_credential(credential_id=b"\x01" * 32, **kwargs)
            with self.assertRaises(CredentialExistsError):
                store.add_credential(credential_id=b"\x01" * 32, **kwargs)
            self.assertEqual(len(store.list_credentials()), 1)
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
