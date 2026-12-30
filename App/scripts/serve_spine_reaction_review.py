"""Serve the mo.01 inspection page and its three immutable inputs on loopback."""
from argparse import ArgumentParser
import hashlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import mimetypes
from pathlib import Path
import sys
from urllib.parse import unquote, urlsplit


APP = Path(__file__).resolve().parents[1]
PAGE = APP / "public_frontend_src/spine-stage/reaction-review"


def review_module(path: str) -> Path | None:
    # resources.mjs imports this browser capability check from outside the stage.
    # The native bridge and unrelated application modules stay out of the review.
    if path == "/modules/native-ios.mjs":
        return APP / "public_frontend/modules/native-ios.mjs"
    prefix = "/modules/character-stage/"
    if path.startswith(prefix):
        root = (APP / "public_frontend/modules/character-stage").resolve()
        file = (root / path[len(prefix):]).resolve()
        if file.is_relative_to(root) and file.is_file():
            return file
    return None


def server_for(assets, motions, candidate, port):
    if not 8890 <= port <= 8899:
        raise ValueError("The motion review uses ports 8890–8899")
    approved = (assets / "public").resolve()
    proposed = (candidate / "public").resolve()
    baseline_file = (motions / "public/motions.json").resolve(strict=True)
    index_bytes = (proposed / "index.json").read_bytes()
    seals = json.loads(index_bytes)["sources"]
    for name, file in [("index", approved / "index.json"), ("runtime", approved / "spine-webgl-3.8.95.mjs"),
                       ("motions", baseline_file), ("bodyManifest", motions / "SHA256SUMS")]:
        if hashlib.sha256(file.read_bytes()).hexdigest() != seals[name]:
            raise ValueError(f"审阅参考包摘要不匹配 {file}")
    identity = json.dumps({"packageSha256": hashlib.sha256(index_bytes).hexdigest()}).encode()
    roots = {"/candidate/": proposed, "/spine-stage/": approved, "/": PAGE.resolve()}
    mimetypes.add_type("text/javascript", ".mjs")

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def end_headers(self):
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; "
                             "frame-ancestors 'none'; base-uri 'none'; img-src 'self' data:; "
                             "style-src-attr 'unsafe-inline'; worker-src 'self'")
            super().end_headers()

        def send_head(self):
            # The GUI only needs a single loopback origin and a read-only surface.
            host = self.headers.get("Host", "").split(":", 1)[0].lower()
            if host not in {"127.0.0.1", "localhost"}:
                self.send_error(403)
                return
            if urlsplit(self.path).path == "/review-package.json":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(identity)))
                self.end_headers()
                return BytesIO(identity)
            return super().send_head()

        def translate_path(self, url):
            path = unquote(urlsplit(url).path)
            if path == "/legacy/motions.json":
                return str(baseline_file)
            if path.startswith("/modules/"):
                return str(review_module(path) or PAGE / ".missing")
            for prefix, root in roots.items():
                if path.startswith(prefix):
                    file = (root / (path[len(prefix):] or "index.html")).resolve()
                    if file.is_relative_to(root) and file.is_file():
                        return str(file)
                    break
            return str(PAGE / ".missing")

    class LocalServer(ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            # Changing actor cancels in-flight texture fetches from the previous row.
            if not isinstance(sys.exc_info()[1], ConnectionError):
                super().handle_error(request, client_address)

    return LocalServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, default=APP / "runtime/spine-approved/2026.12.03.05")
    parser.add_argument("--motions", type=Path, default=APP / "runtime/spine-motion/2026.12.03.01")
    parser.add_argument("--candidate", type=Path, default=APP / "runtime/spine-reactions/mo.01")
    parser.add_argument("--port", type=int, default=8890)
    args = parser.parse_args()
    with server_for(args.assets, args.motions, args.candidate, args.port) as server:
        print(f"身体反应审阅 mo.01 http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()
