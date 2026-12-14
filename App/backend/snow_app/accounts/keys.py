"""Host keys for account data, and password hashing.

A ``KeyRing`` seals with its first key and opens with any of them, so a key can be replaced by adding
the new one in front, re-sealing the rows, then dropping the old one.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import unicodedata
from collections.abc import Mapping
from functools import lru_cache

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


class KeyRingError(RuntimeError):
    """A sealed value does not belong to this row, was altered, or needs a key that is not loaded."""


def encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


@lru_cache(maxsize=256)
def _derive(key: bytes, purpose: str) -> bytes:
    info = b"project-snow-accounts-1\x1f" + purpose.encode("ascii")
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(key)


class KeyRing:
    def __init__(self, keys: Mapping[str, bytes]):
        self._keys = dict(keys)
        if not self._keys:
            raise ValueError("at least one account key is required")
        for key_id, key in self._keys.items():
            if not re.fullmatch(r"[A-Za-z0-9._-]{1,16}", key_id) or len(key) != 32:
                raise ValueError("account keys need a short id and 32 bytes")
        self.current = next(iter(self._keys))

    def __repr__(self) -> str:
        return f"KeyRing(current={self.current!r}, loaded={len(self._keys)})"

    def _key(self, key_id: str, purpose: str) -> bytes:
        if key_id not in self._keys:
            raise KeyRingError("account key is not loaded")
        return _derive(self._keys[key_id], purpose)

    def seal(self, purpose: str, owner: str, value: bytes) -> str:
        """Encrypt with the current key. The purpose and owner must match again when opening."""
        nonce = secrets.token_bytes(12)
        aad = f"{purpose}\x1f{owner}".encode()
        return encode(nonce + AESGCM(self._key(self.current, "seal")).encrypt(nonce, value, aad))

    def open(self, purpose: str, owner: str, key_id: str, token: str) -> bytes:
        raw = decode(token)
        try:
            return AESGCM(self._key(key_id, "seal")).decrypt(raw[:12], raw[12:], f"{purpose}\x1f{owner}".encode())
        except (InvalidTag, ValueError) as exc:
            raise KeyRingError("sealed account value cannot be opened") from exc

    def digest(self, purpose: str, value: str, key_id: str | None = None) -> str:
        """Keyed digest, so short codes and addresses cannot be guessed from a copy of the table."""
        key = self._key(key_id or self.current, "digest")
        return hmac.new(key, f"{purpose}\x1f{value}".encode(), hashlib.sha256).hexdigest()

    def digests(self, purpose: str, value: str) -> list[str]:
        """Digests under every loaded key, current first: rows may predate a key change."""
        return [self.digest(purpose, value, key_id) for key_id in self._keys]


# 32 MiB and roughly a tenth of a second per check on the production host class.
_SCRYPT = (15, 8, 1)


def _scrypt(password: str, salt: bytes, cost: tuple[int, int, int]) -> bytes:
    log_n, r, p = cost
    return hashlib.scrypt(unicodedata.normalize("NFKC", password).encode(), salt=salt, n=1 << log_n, r=r, p=p,
                          maxmem=(128 << log_n) * r * 2, dklen=32)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return "$".join(("scrypt", *map(str, _SCRYPT), encode(salt), encode(_scrypt(password, salt, _SCRYPT))))


def verify_password(password: str, stored: str | None) -> bool:
    """Spend the same work when there is no password, so a miss does not reveal whether a name exists."""
    if stored is None:
        _scrypt(password, b"\0" * 16, _SCRYPT)
        return False
    _, log_n, r, p, salt, expected = stored.split("$")
    actual = _scrypt(password, decode(salt), (int(log_n), int(r), int(p)))
    return hmac.compare_digest(actual, decode(expected))
