"""An explicit, local authorization by the configured Windows owner.

The app generates the random code. It never comes from a command line, URL
or password chosen by a person. A pairing file is sensitive even when sealed.
"""

from __future__ import annotations

import hashlib
import os
import re
import struct
import time
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ABC = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
MAGIC = b"XJPAIR01"
DOMAIN = b"com.projectsnow.mobile|https://snow.xiaob.dev|pair-v1"
ROUNDS = 120_000
SIZE = 92
LIFETIME = 20 * 60


def normalize(value: str) -> str:
    if not value.isascii() or len(value) > 64:
        raise ValueError("code")
    code = re.sub(r"[ \t-]", "", value).upper()
    if len(code) != 20 or not all(letter in ABC for letter in code):
        raise ValueError("code")
    check = hashlib.sha256(code[:19].encode("ascii")).digest()[0] & 31
    if ABC[check] != code[-1]:
        raise ValueError("code")
    return code


def seal(code: str, access: str) -> bytes:
    code = normalize(code)
    if not re.fullmatch("[0-9a-f]{64}", access):
        raise ValueError("owner configuration")
    salt = os.urandom(16)
    nonce = os.urandom(12)
    header = MAGIC + struct.pack(">Q", int(time.time())) + salt + nonce
    key = hashlib.pbkdf2_hmac("sha256", code.encode("ascii"), salt, ROUNDS, dklen=32)
    encrypted = AESGCM(key).encrypt(nonce, bytes.fromhex(access), DOMAIN + header)
    return header + encrypted


def issue(code: str, source: Path, directory: Path, reader) -> Path:
    normalize(code)
    if not directory.is_dir() or directory.is_symlink() or source.is_symlink():
        raise OSError("folder")
    record = seal(code, reader(source))
    if len(record) != SIZE:
        raise ValueError("format")
    # A fresh name avoids overwriting a previous grant or following an existing link.
    path = directory / ("小吉手机授权-" + os.urandom(4).hex() + ".xjpair")
    with path.open("xb") as output:
        output.write(record)
        output.flush()
        os.fsync(output.fileno())
    return path
