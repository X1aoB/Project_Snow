"""Read-only loopback preview, with the repository's exact production CSP."""
import argparse
import functools
import hashlib
import mimetypes
import re
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

APP = Path(__file__).resolve().parents[1]


def checked_package(root):
    root = root.resolve()
    if not root.is_relative_to(APP / "runtime/spine-stage-preview/versions") or root.is_symlink():
        raise ValueError("not a private preview version")
    expected = set()
    for line in (root / "SHA256SUMS").read_text().splitlines():
        sha, relative = line.split("  ", 1)
        path = root / relative
        if path.is_symlink() or not path.resolve().is_relative_to(root) or hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            raise ValueError("preview integrity mismatch")
        expected.add(relative)
    actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()} - {"SHA256SUMS"}
    if expected != actual:
        raise ValueError("unmanifested preview files")
    return root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--port", type=int, default=8796)
    args = parser.parse_args()
    root = checked_package(args.package)
    csp = re.search(r'Content-Security-Policy "([^"]+)"', (APP / "infra/Caddyfile").read_text()).group(1)
    mimetypes.add_type("text/javascript", ".mjs")

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass  # No IPs or request paths in logs.

        def do_GET(self):
            if self.headers.get("Host") not in {f"localhost:{args.port}", f"127.0.0.1:{args.port}"}:
                self.send_error(421)
                return
            if self.headers.get("Sec-Fetch-Site") == "cross-site":
                self.send_error(403)
                return
            path = unquote(urlsplit(self.path).path)
            if ".." in path.split("/") or "\\" in path or "\x00" in path:
                self.send_error(400)
                return
            target = (root / path.lstrip("/")).resolve()
            if not target.is_relative_to(root) or target.is_symlink():
                self.send_error(404)
                return
            super().do_GET()

        def list_directory(self, _):
            self.send_error(404)

        def end_headers(self):
            self.send_header("Content-Security-Policy", csp)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            super().end_headers()

    print(f"Private W2 preview: http://localhost:{args.port}/", flush=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), functools.partial(Handler, directory=str(root))).serve_forever()


if __name__ == "__main__":
    main()
