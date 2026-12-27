"""Thin wrappers around py_webauthn for option generation and verification."""

from __future__ import annotations

from typing import Any, Optional

from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import options_to_json_dict
from webauthn.helpers.exceptions import (
    InvalidAuthenticationResponse,
    InvalidRegistrationResponse,
)
from webauthn.helpers.structs import (
    AttestationConveyancePreference,
    AuthenticatorSelectionCriteria,
    AuthenticatorTransport,
    PublicKeyCredentialDescriptor,
    PublicKeyCredentialType,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from .config import Config


class FlowError(Exception):
    """Raised when a WebAuthn ceremony cannot be verified."""


def _uv(require_uv: bool) -> UserVerificationRequirement:
    return (
        UserVerificationRequirement.REQUIRED
        if require_uv
        else UserVerificationRequirement.PREFERRED
    )


def _descriptor(cred: dict[str, Any]) -> PublicKeyCredentialDescriptor:
    transports: Optional[list[AuthenticatorTransport]] = None
    if cred.get("transports"):
        transports = []
        for t in cred["transports"]:
            try:
                transports.append(AuthenticatorTransport(t))
            except ValueError:
                continue
    return PublicKeyCredentialDescriptor(
        id=cred["credential_id"],
        type=PublicKeyCredentialType.PUBLIC_KEY,
        transports=transports,
    )


def build_auth_options(
    cfg: Config,
    credentials: list[dict[str, Any]],
    challenge: bytes,
    *,
    require_uv: Optional[bool] = None,
) -> dict[str, Any]:
    allow = [_descriptor(c) for c in credentials]
    options = generate_authentication_options(
        rp_id=cfg.rp_id,
        challenge=challenge,
        allow_credentials=allow,
        user_verification=_uv(cfg.require_uv if require_uv is None else bool(require_uv)),
    )
    return options_to_json_dict(options)


def build_enroll_options(
    cfg: Config,
    credentials: list[dict[str, Any]],
    challenge: bytes,
    user_id: bytes,
) -> dict[str, Any]:
    exclude = [_descriptor(c) for c in credentials]
    selection = AuthenticatorSelectionCriteria(
        resident_key=ResidentKeyRequirement.PREFERRED,
        user_verification=_uv(cfg.require_uv),
    )
    options = generate_registration_options(
        rp_id=cfg.rp_id,
        rp_name=cfg.rp_name,
        user_name="owner",
        user_id=user_id,
        challenge=challenge,
        attestation=AttestationConveyancePreference.NONE,
        authenticator_selection=selection,
        exclude_credentials=exclude,
    )
    return options_to_json_dict(options)


def verify_auth(
    cfg: Config,
    credential: dict[str, Any],
    stored: dict[str, Any],
    challenge: bytes,
    *,
    require_uv: Optional[bool] = None,
):
    try:
        result = verify_authentication_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=cfg.rp_id,
            expected_origin=cfg.public_origin,
            credential_public_key=stored["public_key"],
            credential_current_sign_count=stored["sign_count"],
            require_user_verification=(
                cfg.require_uv if require_uv is None else bool(require_uv)
            ),
        )
    except InvalidAuthenticationResponse as exc:
        raise FlowError(str(exc)) from exc
    return result


def verify_enroll(cfg: Config, credential: dict[str, Any], challenge: bytes):
    try:
        result = verify_registration_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=cfg.rp_id,
            expected_origin=cfg.public_origin,
            require_user_presence=True,
            require_user_verification=cfg.require_uv,
        )
    except InvalidRegistrationResponse as exc:
        raise FlowError(str(exc)) from exc
    return result
