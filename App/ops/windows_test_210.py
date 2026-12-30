"""Check the exact unsigned 2.1.0 Windows test package without launching it.

Use the original verify-win.cjs JSON and independent, reviewed pins. This
check supplements the native payload review and never authorizes an update.
"""
from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path

WINDOWS_TEST_210 = "/downloads/desktop/test/Xiaoji-2.1.0-win32-x64-unsigned.exe"
FILENAME = WINDOWS_TEST_210.rsplit("/", 1)[1]
MAX_SIZE = 1536 * 1024**2
MARKER = "2.1.0 win32-x64 unsigned"


def _digest(value: str) -> bool:
    return type(value) is str and bool(re.fullmatch("[0-9a-f]{64}", value)) and value != "0" * 64


@dataclass(frozen=True)
class WindowsTest210:
    sha256: str
    size: int

    def __post_init__(self) -> None:
        if not _digest(self.sha256) or type(self.size) is not int or not 0 < self.size <= MAX_SIZE:
            raise ValueError("Invalid Windows test package pins")

    @property
    def marker(self) -> str:
        return f"{MARKER} {self.size} {self.sha256}"


def _regular(path: Path) -> os.stat_result:
    if path.drive.startswith("\\\\") or ".." in path.parts:
        raise ValueError("Expected a local file")
    for parent in reversed(path.absolute().parents):
        info = parent.lstat()
        if (not stat.S_ISDIR(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("Unexpected parent of Windows test input")
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("Expected a regular Windows test input")
    return info


def _read_pinned(path: Path, digest: str, size: int | None = None) -> bytes:
    """Return the receipt or the first PE page only, hashing the full open file."""
    info = _regular(path)
    expected_size = info.st_size == size if size is not None else 0 < info.st_size <= 65536
    if not _digest(digest) or not expected_size:
        raise ValueError("Invalid Windows test input size or pin")
    with path.open("rb") as source:
        if not os.path.samestat(info, os.fstat(source.fileno())):
            raise ValueError("Windows test input replaced")
        data = source.read(4096 if size is not None else 65536)
        source.seek(0)
        if file_digest(source, "sha256").hexdigest() != digest:
            raise ValueError("Windows test input digest mismatch")
        after = _regular(path)
        if (not os.path.samestat(info, after) or info.st_mtime_ns != after.st_mtime_ns
                or info.st_size != after.st_size or info.st_ctime_ns != after.st_ctime_ns):
            raise ValueError("Windows test input changed")
    return data


def verify_windows_file(artifact: Path, pin: WindowsTest210) -> None:
    """Check the staged copy against its seal, including the PE certificate directory."""
    if artifact.name != FILENAME:
        raise ValueError("Unexpected Windows test package name")
    header = _read_pinned(artifact, pin.sha256, pin.size)
    # Match verify-win.cjs. NSIS itself can be PE32 even for the x64 payload.
    pe = int.from_bytes(header[60:64], "little")
    optional = pe + 24
    kind = int.from_bytes(header[optional:optional + 2], "little")
    directory = {0x10B: 96, 0x20B: 112}.get(kind)
    if (header[:2] != b"MZ" or pe < 64 or header[pe:pe + 4] != b"PE\0\0" or not directory
            or int.from_bytes(header[pe + 20:pe + 22], "little") < directory + 40):
        raise ValueError("Invalid Windows installer header")
    offset = optional + directory
    if (int.from_bytes(header[offset - 4:offset], "little") < 5
            or header[offset + 32:offset + 40] != bytes(8)):
        raise ValueError("Expected an unsigned Windows test installer")


def verify_windows_test_210(artifact: Path, receipt: Path, *, sha256: str, size: int,
                            receipt_sha256: str) -> WindowsTest210:
    """Return renderer pins only for a matching native verification receipt and file."""
    pin = WindowsTest210(sha256, size)
    data = json.loads(_read_pinned(receipt, receipt_sha256))
    launch = data.get("launch") if isinstance(data, dict) else None
    if (not isinstance(launch, dict) or launch.get("status") != "ok" or launch.get("version") != "2.1.0"
            or launch.get("platform") != "win32" or launch.get("arch") != "x64"
            or launch.get("packaged") is not True or launch.get("offline") is not True
            or data.get("installer") != FILENAME or data.get("unsigned") is not True
            or data.get("sha256") != pin.sha256 or type(data.get("bytes")) is not int
            or data["bytes"] != pin.size):
        raise ValueError("Windows test receipt mismatch")
    verify_windows_file(artifact, pin)
    return pin
