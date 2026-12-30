"""Private release identity storage on Windows."""

import ctypes
import os
import tempfile
from ctypes import wintypes
from pathlib import Path


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("address", ctypes.c_void_p)]


def _protect(raw: bytes, *, opening=False) -> bytes:
    """User-bound DPAPI, no prompt, no machine-wide option or fallback."""
    if not 1 <= len(raw) <= 32768:
        raise ValueError("invalid profile")
    library = ctypes.WinDLL("crypt32", use_last_error=True)
    release = ctypes.WinDLL("kernel32", use_last_error=True).LocalFree
    release.argtypes = (ctypes.c_void_p,)
    release.restype = ctypes.c_void_p
    function = library.CryptUnprotectData if opening else library.CryptProtectData
    function.argtypes = (
        ctypes.POINTER(_Blob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_Blob),
    )
    function.restype = wintypes.BOOL
    buffer = ctypes.create_string_buffer(raw)
    source = _Blob(len(raw), ctypes.addressof(buffer))
    result = _Blob()
    try:
        if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
            raise OSError("Windows profile could not be opened")
        return ctypes.string_at(result.address, result.size)
    finally:
        ctypes.memset(source.address, 0, source.size)
        if result.address:
            ctypes.memset(result.address, 0, result.size)
            release(result.address)


def write_new(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() or path.is_symlink():
        raise FileExistsError(path.name)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        # On Windows rename fails if another launcher has already provisioned this file.
        temporary.rename(path)
    finally:
        temporary.unlink(missing_ok=True)
