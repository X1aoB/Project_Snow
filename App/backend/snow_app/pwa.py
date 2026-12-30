"""Public web-app metadata and HTTP boundaries, independent of player sessions.

Only the frontend bundle supplies the browser code and offline document.
No request values, cookies, environment secrets or player data enter the worker.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import threading
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

from fastapi import FastAPI, Request
from starlette.datastructures import MutableHeaders
from starlette.responses import Response

from .frontend_identity import FrontendIdentity

MANIFEST = "/manifest.webmanifest"
WORKER = "/sw.js"
VERSION = "/pwa/version.json"
SIZES = (180, 192, 512)
ICON_PATHS = {f"/pwa/icon-{size}.png": size for size in SIZES}
PERMISSIONS = "camera=(), microphone=(), geolocation=()"
WORKER_CSP = ("default-src 'none'; connect-src 'self'; script-src 'none'; "
              "base-uri 'none'; frame-ancestors 'none'")
_PUBLIC_CATALOGUES = frozenset({
    "/public/v1/characters", "/public/v1/stickers",
    "/public/v1/attributions", "/public/v1/attributions/data",
})
_DOCUMENTS = frozenset({"/", "/index.html", "/privacy", "/privacy/", "/privacy/index.html"})
_HASHED = re.compile(r"\.[a-f0-9]{16,64}\.(?:js|mjs|css)$")


class WebResponsePolicy:
    """Apply no-store even to early errors. Never materialize an SSE or media body."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"]
        metadata = path in {MANIFEST, WORKER, "/pwa"} or path.startswith("/pwa/")
        api = path.startswith(("/api/", "/public/", "/_owner/"))
        unversioned = path.endswith((".js", ".mjs", ".css")) and not _HASHED.search(path)
        if not (metadata or api or path in _DOCUMENTS or unversioned):
            return await self.app(scope, receive, send)

        async def respond(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                public = (path in _PUBLIC_CATALOGUES and scope["method"] in {"GET", "HEAD"}
                          and message["status"] == 200 and "set-cookie" not in headers)
                if not public:
                    headers["Cache-Control"] = "no-store"
                if metadata or path in _DOCUMENTS or api:
                    headers["Permissions-Policy"] = PERMISSIONS
                if metadata:
                    headers["Cross-Origin-Resource-Policy"] = "same-origin"
                    headers["X-Content-Type-Options"] = "nosniff"
                    headers["X-Robots-Tag"] = "noindex"
            await send(message)

        await self.app(scope, receive, respond)


def _json(data) -> bytes:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()


def manifest() -> dict:
    return {
        "id": "/", "name": "小吉终端", "short_name": "小吉终端", "lang": "zh-CN",
        "description": "与少女们聊天、见面，在海姆基地度过每一天。",
        "start_url": "/", "scope": "/", "display": "standalone",
        "background_color": "#f5f9fd", "theme_color": "#d5e9fb",
        "icons": [{"src": path, "type": "image/png", "sizes": f"{size}x{size}", "purpose": "any"}
                  for path, size in ICON_PATHS.items()],
    }


def _icons(brand: Path) -> dict[int, bytes]:
    """Serve only fixed renditions of the bundled brand, never uploaded images."""
    from PIL import Image

    result = {}
    with Image.open(brand / "xiaoji-icon.png", formats=("PNG",)) as source:
        if source.size != (1024, 1024):
            raise ValueError("unexpected bundled app icon")
        rgb = source.convert("RGB")
        for size in SIZES:
            with io.BytesIO() as buf:
                rgb.resize((size, size), Image.Resampling.LANCZOS).save(buf, format="PNG")
                result[size] = buf.getvalue()
    return result


def _source_identity(frontend: Path) -> str:
    # Development only. Packaged builds use the verified, fingerprinted bundle.
    digest = hashlib.sha256()
    for path in sorted(frontend.rglob("*")):
        if (path.suffix in {".html", ".js", ".mjs", ".css", ".json"}
                and path.is_file() and not path.is_symlink()):
            digest.update(path.relative_to(frontend).as_posix().encode())
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


class _OfflineMarkup(HTMLParser):
    """The fallback is one self-contained document with a single way home."""

    def __init__(self):
        super().__init__()
        self.retry_links = 0

    def handle_starttag(self, tag, attrs):
        allowed = {"html", "head", "meta", "title", "style", "body", "main", "section",
                   "div", "span", "h1", "h2", "p", "strong", "em", "small", "br", "a", "img"}
        if tag not in allowed:
            raise ValueError("invalid offline markup")
        fields = dict(attrs)
        if len(fields) != len(attrs):
            raise ValueError("duplicate offline attributes")
        for name, value in attrs:
            if name in {"href", "src"}:
                if (tag, name, value) not in {("a", "href", "/"), ("img", "src", "__SNOW_ICON_URL__")}:
                    raise ValueError("invalid offline destination")
            elif name.startswith("on") or name in {
                "ping", "target", "download", "srcset", "style",
                "http-equiv", "background", "autofocus", "contenteditable",
            }:
                raise ValueError("invalid offline attribute")
        if tag == "a" and fields.get("href") == "/":
            self.retry_links += 1


@dataclass(frozen=True)
class WorkerSource:
    script: str
    offline: str

    @classmethod
    def load(cls, frontend: Path) -> WorkerSource | None:
        # These are frontend-owned, versioned build inputs. Never fall back to
        # test code or a stale worker in an older application image.
        folder = frontend / "pwa"
        paths = (folder / "worker.js.in", folder / "offline.html.in")
        if not any(p.exists() for p in paths):
            return None
        if (folder.is_symlink() or any(p.is_symlink() or not p.is_file()
                                       or not 0 < p.stat().st_size <= 64 * 1024 for p in paths)):
            raise ValueError("incomplete web app bundle")
        return cls(*(p.read_text(encoding="utf-8") for p in paths))

    def render(self, release: str, icon: bytes) -> bytes:
        check = _OfflineMarkup()
        check.feed(self.offline)
        check.close()
        if check.retry_links != 1 or self.offline.count("__SNOW_ICON_URL__") > 1:
            raise ValueError("invalid offline recovery")
        offline = self.offline.replace("__SNOW_ICON_URL__", "data:image/png;base64," +
                                       base64.b64encode(icon).decode("ascii"))
        styles = re.findall(r"<style>(.*?)</style>", offline, flags=re.S)
        if len(styles) != 1 or re.search(r"@import\b|url\s*\(", styles[0], re.I):
            raise ValueError("invalid offline document")
        style_hash = base64.b64encode(hashlib.sha256(styles[0].encode()).digest()).decode("ascii")
        policy = (f"default-src 'none'; img-src data:; style-src 'sha256-{style_hash}'; "
                  "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        values = {'"__SNOW_RELEASE__"': release, '"__SNOW_OFFLINE__"': offline,
                  '"__SNOW_OFFLINE_CSP__"': policy}
        if any(self.script.count(key) != 1 for key in values):
            raise ValueError("invalid web app worker contract")
        return re.sub("|".join(map(re.escape, values)), lambda m: json.dumps(values[m.group()]),
                      self.script).encode()


@dataclass(frozen=True)
class WebBundle:
    release: str
    icons: dict[int, bytes]
    manifest: bytes
    worker: bytes | None

    @classmethod
    def build(cls, frontend: Path, brand: Path, identity: FrontendIdentity | None,
              source: WorkerSource | None) -> WebBundle:
        icons = _icons(brand)
        metadata = _json(manifest())
        version = identity.bundle_sha256 if identity else _source_identity(frontend)
        digest = hashlib.sha256(version.encode())
        for payload in (metadata, *icons.values(), (source.render("release", icons[180]) if source else b"")):
            digest.update(hashlib.sha256(payload).digest())
        release = digest.hexdigest()
        worker = source.render(release, icons[180]) if source else None
        return cls(release, icons, metadata, worker)


def install(app: FastAPI, frontend: Path, brand: Path, identity: FrontendIdentity | None):
    """Mount before StaticFiles. One complete immutable snapshot per process."""
    lock = threading.Lock()
    bundle = None
    invalid = False

    def get_bundle():
        nonlocal bundle, invalid
        with lock:
            if invalid:
                raise ValueError("invalid web app bundle")
            if bundle is None:
                try:
                    bundle = WebBundle.build(frontend, brand, identity, WorkerSource.load(frontend))
                except (OSError, ValueError):
                    # Immutable images only change on restart. Do not repeatedly
                    # decode the same broken source for every incoming request.
                    invalid = True
                    raise
            return bundle

    app.state.web_bundle = get_bundle

    def resource(request: Request):
        path = request.scope["path"]
        if path not in ICON_PATHS and path not in {WORKER, VERSION, MANIFEST}:
            return Response(status_code=404)
        try:
            current = request.app.state.web_bundle()
        except (OSError, ValueError):
            return Response(status_code=503)
        headers = {"Cache-Control": "no-store", "X-Snow-Web-Release": current.release}
        if path == MANIFEST:
            body, mime = current.manifest, "application/manifest+json"
        elif path == VERSION:
            body = _json({"release": current.release, "worker_ready": current.worker is not None})
            mime = "application/json"
        elif path == WORKER:
            if current.worker is None:
                return Response(status_code=404, headers=headers)
            headers.update({"Service-Worker-Allowed": "/", "Content-Security-Policy": WORKER_CSP})
            body, mime = current.worker, "text/javascript"
        else:
            body, mime = current.icons[ICON_PATHS[path]], "image/png"
        headers["Content-Length"] = str(len(body))
        return Response(b"" if request.method == "HEAD" else body, media_type=mime, headers=headers)

    for path in (MANIFEST, WORKER, "/pwa", "/pwa/{resource:path}"):
        app.add_api_route(path, resource, methods=["GET", "HEAD"], include_in_schema=False)
