"""WebAuthn without attestation: the two checks a passkey sign-in needs.

Browsers hand over the public key as SubjectPublicKeyInfo and the authenticator data as raw bytes, so no
CBOR is parsed here. The challenge is a signed, expiring value that the store lets answer once.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.serialization import load_der_public_key

from .keys import KeyRing, decode, encode
from .store import AccountError

CHALLENGE_MS = 5 * 60_000
_PRESENT_AND_VERIFIED = 0x01 | 0x04
_HAS_CREDENTIAL = 0x40


def issue_challenge(keys: KeyRing, purpose: str, owner: str, now_ms: int) -> str:
    body = secrets.token_bytes(16) + (now_ms + CHALLENGE_MS).to_bytes(8, "big")
    mark = bytes.fromhex(keys.digest("passkey", f"{purpose}:{owner}:{body.hex()}"))
    return encode(body + mark)


def check_challenge(keys: KeyRing, challenge: str, purpose: str, owner: str, now_ms: int) -> int:
    """Return when the challenge expires, or refuse one made for another purpose, visitor or time."""
    try:
        raw = decode(challenge)
    except ValueError:
        raw = b""
    body, mark = raw[:24], raw[24:]
    expires = int.from_bytes(body[16:], "big")
    expected = [bytes.fromhex(value) for value in keys.digests("passkey", f"{purpose}:{owner}:{body.hex()}")]
    if len(raw) != 56 or not any(hmac.compare_digest(mark, value) for value in expected) or expires <= now_ms:
        raise AccountError("challenge_expired")
    return expires


def _client(data: str, kind: str, origins: tuple[str, ...]) -> tuple[bytes, str]:
    try:
        raw = decode(data)
        value = json.loads(raw)
        ok = (value["type"] == kind and value["origin"] in origins and value.get("crossOrigin") is not True
              and isinstance(value["challenge"], str))
    except (ValueError, KeyError, TypeError) as exc:
        raise AccountError("passkey_rejected") from exc
    if not ok:
        raise AccountError("passkey_rejected")
    return raw, value["challenge"]


def _authenticator(data: str, rp_id: str, flags: int) -> bytes:
    try:
        raw = decode(data)
    except ValueError as exc:
        raise AccountError("passkey_rejected") from exc
    if len(raw) < 37 or raw[:32] != hashlib.sha256(rp_id.encode()).digest() or raw[32] & flags != flags:
        raise AccountError("passkey_rejected")
    return raw


def _public_key(encoded: str):
    try:
        key = load_der_public_key(decode(encoded))
    except (ValueError, UnsupportedAlgorithm) as exc:
        raise AccountError("passkey_rejected") from exc
    if not (isinstance(key, ed25519.Ed25519PublicKey)
            or isinstance(key, ec.EllipticCurvePublicKey) and isinstance(key.curve, ec.SECP256R1)
            or isinstance(key, rsa.RSAPublicKey) and key.key_size >= 2048):
        raise AccountError("passkey_rejected")
    return key


def verify_registration(payload: dict, *, rp_id: str, origins: tuple[str, ...]) -> tuple[str, int]:
    """Return the answered challenge and the starting counter. The caller checks and spends the challenge."""
    _, challenge = _client(payload["client_data"], "webauthn.create", origins)
    raw = _authenticator(payload["authenticator_data"], rp_id, _PRESENT_AND_VERIFIED | _HAS_CREDENTIAL)
    length = int.from_bytes(raw[53:55], "big")
    if not 16 <= length <= 1023 or encode(raw[55:55 + length]) != payload["credential_id"]:
        raise AccountError("passkey_rejected")
    _public_key(payload["public_key"])
    return challenge, int.from_bytes(raw[33:37], "big")


def verify_assertion(payload: dict, public_key: str, *, rp_id: str, origins: tuple[str, ...]) -> tuple[str, int]:
    client, challenge = _client(payload["client_data"], "webauthn.get", origins)
    raw = _authenticator(payload["authenticator_data"], rp_id, _PRESENT_AND_VERIFIED)
    key, signed = _public_key(public_key), raw + hashlib.sha256(client).digest()
    try:
        signature = decode(payload["signature"])
        if isinstance(key, ed25519.Ed25519PublicKey):
            key.verify(signature, signed)
        elif isinstance(key, rsa.RSAPublicKey):
            key.verify(signature, signed, padding.PKCS1v15(), SHA256())
        else:
            key.verify(signature, signed, ec.ECDSA(SHA256()))
    except (InvalidSignature, ValueError) as exc:
        raise AccountError("passkey_rejected") from exc
    return challenge, int.from_bytes(raw[33:37], "big")
