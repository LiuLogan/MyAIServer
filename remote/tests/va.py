"""Independent ES256 virtual WebAuthn authenticator for black-box tests.

This module is written from the WebAuthn CTL spec + py_webauthn 3.0.1 accepted
response shapes; it does not reuse the implementation-side test helper.

It keeps an in-memory P-256 keypair per registered credential and emits the
camelCase credential JSON a browser would hand to the gateway (ArrayBuffers
encoded as unpadded base64url).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from dataclasses import dataclass
from typing import Optional

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64u(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


# Authenticator data flag bits (WebAuthn §6.1), mapped as py_webauthn parses them.
FLAG_UP = 0x01  # user present (bit 0)
FLAG_UV = 0x04  # user verified (bit 2)
FLAG_AT = 0x40  # attested credential data included (bit 6)


@dataclass
class _Credential:
    private_key: ec.EllipticCurvePrivateKey
    credential_id: bytes
    id_b64: str
    sign_count: int


class VirtualAuthenticator:
    """A fake platform authenticator bound to one RP id and origin."""

    def __init__(self, rp_id: str, origin: str, require_uv: bool = True):
        self.rp_id = rp_id
        self.origin = origin
        self.require_uv = require_uv
        self._credentials: dict[str, _Credential] = {}
        self.last: Optional[_Credential] = None

    # -- internals ---------------------------------------------------------

    def _flags(self) -> int:
        flags = FLAG_UP
        if self.require_uv:
            flags |= FLAG_UV
        return flags

    def _client_data(self, typ: str, challenge_b64u: str, origin: Optional[str] = None) -> bytes:
        payload = {
            "type": typ,
            "challenge": challenge_b64u,
            "origin": origin or self.origin,
            "crossOrigin": False,
        }
        return json.dumps(payload, separators=(",", ":")).encode("utf-8")

    def _rp_id_hash(self) -> bytes:
        return hashlib.sha256(self.rp_id.encode("utf-8")).digest()

    # -- ceremonies --------------------------------------------------------

    def register(self, options: dict) -> dict:
        """Produce a ``navigator.credentials.create()`` response."""
        rp_id = options["rp"]["id"]
        if rp_id != self.rp_id:
            raise ValueError(f"options rp_id {rp_id!r} != authenticator {self.rp_id!r}")

        private_key = ec.generate_private_key(ec.SECP256R1())
        raw_pub = private_key.public_key().public_bytes(
            Encoding.X962, PublicFormat.UncompressedPoint
        )
        x, y = raw_pub[1:33], raw_pub[33:65]
        credential_id = os.urandom(32)

        # COSE_Key for EC2 / P-256 / ES256 (alg -7).
        cose_key = {1: 2, 3: -7, -1: 1, -2: x, -3: y}
        cose_bytes = cbor2.dumps(cose_key)

        aaguid = b"\x00" * 16
        attested = (
            aaguid
            + len(credential_id).to_bytes(2, "big")
            + credential_id
            + cose_bytes
        )
        auth_data = (
            self._rp_id_hash()
            + bytes([self._flags() | FLAG_AT])
            + (0).to_bytes(4, "big")
            + attested
        )
        attestation_object = cbor2.dumps(
            {"fmt": "none", "attStmt": {}, "authData": auth_data}
        )
        client_data = self._client_data("webauthn.create", options["challenge"])

        record = _Credential(
            private_key=private_key,
            credential_id=credential_id,
            id_b64=_b64u(credential_id),
            sign_count=0,
        )
        self._credentials[record.id_b64] = record
        self.last = record

        return {
            "id": record.id_b64,
            "rawId": record.id_b64,
            "type": "public-key",
            "response": {
                "clientDataJSON": _b64u(client_data),
                "attestationObject": _b64u(attestation_object),
                "transports": ["internal"],
            },
            "clientExtensionResults": {},
            "authenticatorAttachment": "platform",
        }

    def authenticate(
        self,
        options: dict,
        *,
        credential_id: Optional[str] = None,
        count: Optional[int] = None,
        tamper_signature: bool = False,
        bad_origin: Optional[str] = None,
    ) -> dict:
        """Produce a ``navigator.credentials.get()`` response."""
        if credential_id is not None:
            record = self._credentials[credential_id]
        elif self.last is not None:
            record = self.last
        else:
            raise RuntimeError("authenticator has no registered credential")

        expected_rp_id = options["rpId"]
        if expected_rp_id != self.rp_id:
            raise ValueError(
                f"options rpId {expected_rp_id!r} != authenticator {self.rp_id!r}"
            )

        record.sign_count = count if count is not None else record.sign_count + 1
        auth_data = (
            self._rp_id_hash()
            + bytes([self._flags()])
            + record.sign_count.to_bytes(4, "big")
        )
        origin = bad_origin or self.origin
        client_data = self._client_data("webauthn.get", options["challenge"], origin)
        client_data_hash = hashlib.sha256(client_data).digest()
        signature = record.private_key.sign(
            auth_data + client_data_hash, ec.ECDSA(hashes.SHA256())
        )

        if tamper_signature:
            sig = bytearray(_unb64u(_b64u(signature)))
            sig[0] ^= 0xFF
            signature = bytes(sig)

        return {
            "id": record.id_b64,
            "rawId": record.id_b64,
            "type": "public-key",
            "response": {
                "clientDataJSON": _b64u(client_data),
                "authenticatorData": _b64u(auth_data),
                "signature": _b64u(signature),
            },
            "clientExtensionResults": {},
            "authenticatorAttachment": "platform",
        }

    def credential_ids(self) -> list[str]:
        return list(self._credentials.keys())
