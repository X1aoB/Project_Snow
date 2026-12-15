"""Start an ordinary Windows browser without a debugging connection or browser automation."""
from __future__ import annotations

from base64 import b64encode
from hashlib import sha256
from http.client import HTTPSConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
from time import monotonic
from urllib.parse import urlsplit

if __package__:
    from .open_owner_console import COOKIE, LOCAL, ORIGIN, show_error, unlock
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from open_owner_console import COOKIE, LOCAL, ORIGIN, show_error, unlock


def browser_path() -> Path:
    for file in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"):
        for folder in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            root = os.environ.get(folder)
            if root and (exe := Path(root) / file).is_file() and exe.is_absolute():
                return exe
    raise FileNotFoundError


def request_ticket(owner: str, port: int) -> str:
    if not re.fullmatch(r"[a-f0-9]{64}", owner) or not 1024 <= port <= 65535:
        raise ValueError
    connection = HTTPSConnection(urlsplit(ORIGIN).hostname, timeout=12)
    try:
        connection.request("POST", "/_owner/prepare", body=json.dumps({"port": port}, separators=(",", ":")),
                           headers={"Content-Type": "application/json", "Origin": ORIGIN.rstrip("/"),
                                    "Cookie": COOKIE + "=" + owner, "Cache-Control": "no-store"})
        response = connection.getresponse()
        if response.status != 200 or response.getheader("Content-Type", "").split(";")[0] != "application/json":
            raise ConnectionError
        value = json.loads(response.read(256))["ticket"]
        if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value):
            raise ValueError
        return value
    finally:
        connection.close()


def page(token: str) -> tuple[bytes, str]:
    if not re.fullmatch(r"[a-f0-9]{64}", token):
        raise ValueError
    script = "document.forms[0].submit()"
    digest = b64encode(sha256(script.encode()).digest()).decode()
    policy = ("default-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
              f"form-action {ORIGIN}; script-src 'sha256-{digest}'")
    body = ('<!doctype html><html lang="zh-CN"><meta charset=utf-8><title>小吉终端 · 专属入口</title>'
            f'<form autocomplete="off" action="{ORIGIN}_owner/enter" method="post">'
            f'<input type="hidden" name="ticket" value="{token}"><button>进入小吉终端</button></form>'
            f'<script>{script}</script></html>')
    return body.encode(), policy


class LocalNavigation(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        self.request.settimeout(2)
        super().setup()

    def do_GET(self):
        site = self.server
        if (self.path != site.navigation or self.headers.get_all("Host") != [site.local_host]
                or self.headers.get("Sec-Fetch-Site") != "none"
                or self.headers.get("Sec-Fetch-Mode") != "navigate"
                or self.headers.get("Sec-Fetch-Dest") != "document" or not site.ticket):
            self.send_error(404)
            return
        body, policy = page(site.ticket)
        site.ticket = ""
        self.send_response(200)
        for name, value in (("Cache-Control", "private, no-store"), ("Content-Security-Policy", policy),
                            ("Referrer-Policy", "origin"), ("X-Content-Type-Options", "nosniff"),
                            ("Cross-Origin-Opener-Policy", "same-origin"), ("Content-Type", "text/html; charset=utf-8"),
                            ("Content-Length", str(len(body)))):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)


class Handoff(HTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()
        self.local_host = f"127.0.0.1:{self.server_port}"
        self.ticket = ""
        self.navigation = "/" + secrets.token_urlsafe(18)

    def handle_error(self, request, client_address):
        pass


def launch(executable: Path, profile: Path) -> None:
    if profile.is_symlink() or profile.resolve() != profile:
        raise ValueError
    with Handoff(("127.0.0.1", 0), LocalNavigation) as server:
        server.ticket = request_ticket(unlock(LOCAL / "owner.dpapi"), server.server_port)
        server.timeout = .5
        deadline = monotonic() + 40
        # No ticket, account data or gate cookie in command lines, links or browser history.
        subprocess.Popen([str(executable), f"--user-data-dir={profile}", "--no-first-run", "--disable-sync",
                          "--new-window", f"http://{server.local_host}{server.navigation}"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True)
        while server.ticket and monotonic() < deadline:
            server.handle_request()
        if server.ticket:
            raise TimeoutError


def main() -> int:
    if os.name != "nt":
        return 2
    for name in ("SSLKEYLOGFILE", "CHROME_LOG_FILE", "NODE_OPTIONS"):
        os.environ.pop(name, None)
    try:
        executable = browser_path()
        profile = "profile" if executable.name.lower() == "chrome.exe" else "edge-profile"
        launch(executable, LOCAL / profile)
    except FileNotFoundError:
        show_error("请检查专属入口文件，并确认本机安装了 Chrome 或 Edge。")
        return 2
    except Exception:
        show_error("专属入口尚未接通。请使用原 Windows 账号，关闭旧专属窗口，检查网络后再试。")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
