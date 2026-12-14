"""Windows-only launcher for a separate, persistent, local owner browser profile."""
from __future__ import annotations

import ctypes
from ctypes import wintypes as w
import os
from pathlib import Path
import re

ORIGIN = "https://snow.xiaob.dev/"
COOKIE = "__Host-snow-owner"
LOCAL = Path(__file__).resolve().parents[1] / "runtime" / "owner-200"


class _Blob(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("data", ctypes.c_void_p)]


def unlock(path: Path) -> str:
    """Only the local Windows user can unwrap the provisioned DPAPI value."""
    raw = path.read_bytes()
    if not 32 <= len(raw) <= 4096 or path.is_symlink():
        raise ValueError("Invalid owner configuration")
    data = ctypes.create_string_buffer(raw)
    source = _Blob(len(raw), ctypes.addressof(data))
    target = _Blob()
    unlock_data = ctypes.WinDLL("crypt32", use_last_error=True).CryptUnprotectData
    unlock_data.argtypes = (ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p,
                            ctypes.c_void_p, ctypes.c_void_p, w.DWORD, ctypes.POINTER(_Blob))
    unlock_data.restype = w.BOOL
    if not unlock_data(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise OSError("The dedicated Windows user is required")
    try:
        if target.size != 32:
            raise ValueError("Unexpected credential length")
        return ctypes.string_at(target.data, target.size).hex()
    finally:
        ctypes.memset(target.data, 0, target.size)
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(target.data))


def authorize(context, value: str):
    if not re.fullmatch("[a-f0-9]{64}", value):
        raise ValueError("Invalid credential")
    # A host-only session cookie, never a login URL, header on other origins,
    # page script, profile preference or command-line option.
    context.add_cookies([{"url": ORIGIN, "name": COOKIE, "value": value,
                          "httpOnly": True, "secure": True, "sameSite": "Strict"}])


def show_error(message: str) -> None:
    ctypes.windll.user32.MessageBoxW(None, message, "小吉终端 · 专属入口", 0x30)


def main() -> int:
    if os.name != "nt":
        return 2
    for name in ("DEBUG", "PWDEBUG", "DEBUG_FILE", "NODE_OPTIONS", "SSLKEYLOGFILE",
                 "PLAYWRIGHT_DEBUG", "PLAYWRIGHT_CHROMIUM_USE_HEADLESS_NEW"):
        os.environ.pop(name, None)
    try:
        owner = unlock(LOCAL / "owner.dpapi")
    except Exception:
        show_error("请使用配置专属入口时的 Windows 账号，保留原来的本机入口文件。")
        return 2
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as browser:
            context = browser.chromium.launch_persistent_context(
                user_data_dir=LOCAL / "profile", channel="chrome", headless=False, no_viewport=True,
                locale="zh-CN", service_workers="block", args=["--no-first-run", "--disable-sync"])
            try:
                authorize(context, owner)
                del owner
                page = context.pages[0] if context.pages else context.new_page()
                response = page.goto(ORIGIN + "#home", wait_until="domcontentloaded", timeout=45000)
                if response is None or response.status != 200 or not page.url.startswith(ORIGIN):
                    show_error("专属入口还没有接通。请检查网络和站点状态，稍后再打开。")
                    return 1
                while context.pages:
                    try:
                        context.pages[0].wait_for_event("close", timeout=0)
                    except Exception:
                        if context.pages:
                            raise
            finally:
                try:
                    context.clear_cookies(name=COOKIE)
                    context.close()
                except Exception:
                    pass  # Closing the last native window also closes the context.
    except Exception:
        show_error("专属窗口没有打开。请先检查是否已打开，再检查 Chrome 和网络。")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
