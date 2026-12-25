"""In-memory ES256 virtual WebAuthn authenticator for tests.

Produces standard credential JSON (base64url, no padding) that py_webauthn can
verify against a real P-256 keypair. Supports registration ceremony
(``navigator.credentials.create`` shape) and assertion ceremony
(``navigator.credentials.get`` shape).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from dataclasses import dataclass

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat



def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


@dataclass
class _Credential:
    private_key: ec.EllipticCurvePrivateKey
    credential_id: bytes
    id_b64: str
    sign_count: int


class VirtualAuthenticator:
    def __init__(self, rp_id: str, origin: str, require_uv: bool = True):
        self.rp_id = rp_id
        self.origin = origin
        self.require_uv = require_uv
        self._credentials: dict[str, _Credential] = {}
        self.last: _Credential | None = None

    # -- internal helpers -------------------------------------------------

    def _client_data(self, typ: str, challenge_b64: str) -> bytes:
        obj = {
            "type": typ,
            "challenge": challenge_b64,
            "origin": self.origin,
            "crossOrigin": False,
        }
        return json.dumps(obj, separators=(",", ":")).encode("utf-8")

    def _flags(self, attested: bool) -> int:
        flags = 0x01  # User Present
        if attested:
            flags |= 0x40  # Attested credential data present
        if self.require_uv:
            flags |= 0x04  # User Verified
        return flags

    # -- ceremonies -------------------------------------------------------

    def create(self, options: dict) -> dict:
        rp_id = options["rp"]["id"]
        private_key = ec.generate_private_key(ec.SECP256R1())
        public_raw = private_key.public_key().public_bytes(
            Encoding.X962, PublicFormat.UncompressedPoint
        )
        x, y = public_raw[1:33], public_raw[33:65]
        credential_id = os.urandom(32)

        cose_key = {1: 2, 3: -7, -1: 1, -2: x, -3: y}
        cose_bytes = cbor2.dumps(cose_key)

        aaguid = b"\x00" * 16
        attested_cred = (
            aaguid
            + len(credential_id).to_bytes(2, "big")
            + credential_id
            + cose_bytes
        )
        auth_data = (
            hashlib.sha256(rp_id.encode()).digest()
            + bytes([self._flags(True)])
            + (0).to_bytes(4, "big")
            + attested_cred
        )
        attestation_object = cbor2.dumps(
            {"fmt": "none", "attStmt": {}, "authData": auth_data}
        )
        client_data = self._client_data("webauthn.create", options["challenge"])

        record = _Credential(
            private_key=private_key,
            credential_id=credential_id,
            id_b64=b64url_encode(credential_id),
            sign_count=0,
        )
        self._credentials[record.id_b64] = record
        self.last = record

        return {
            "id": record.id_b64,
            "rawId": record.id_b64,
            "type": "public-key",
            "response": {
                "clientDataJSON": b64url_encode(client_data),
                "attestationObject": b64url_encode(attestation_object),
                "transports": ["internal"],
            },
            "clientExtensionResults": {},
            "authenticatorAttachment": "platform",
        }

    def get(
        self,
        options: dict,
        credential: _Credential | None = None,
        count: int | None = None,
    ) -> dict:
        if credential is None:
            credential = self.last
        if credential is None:
            raise RuntimeError("no credential registered on this authenticator")

        rp_id = options["rpId"]
        credential.sign_count = count if count is not None else credential.sign_count + 1
        auth_data = (
            hashlib.sha256(rp_id.encode()).digest()
            + bytes([self._flags(False)])
            + credential.sign_count.to_bytes(4, "big")
        )
        client_data = self._client_data("webauthn.get", options["challenge"])
        client_data_hash = hashlib.sha256(client_data).digest()
        signature = credential.private_key.sign(
            auth_data + client_data_hash, ec.ECDSA(hashes.SHA256())
        )

        return {
            "id": credential.id_b64,
            "rawId": credential.id_b64,
            "type": "public-key",
            "response": {
                "clientDataJSON": b64url_encode(client_data),
                "authenticatorData": b64url_encode(auth_data),
                "signature": b64url_encode(signature),
            },
            "clientExtensionResults": {},
            "authenticatorAttachment": "platform",
        }

    def get_by_id(self, id_b64: str) -> _Credential:
        return self._credentials[id_b64]
