"""Local-only rehearsal of the sealed Caddy policy. No live credentials or host configuration.

Use a new TemporaryDirectory and an isolated, disposable browser context.
Start Caddy with cwd=root, output suppressed and its admin API disabled (below).
The application must require X-Snow-Preview-Upstream on *every* route.
"""
from __future__ import annotations

from base64 import b64encode
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
import re
import secrets
import shutil
from urllib.parse import urlsplit

INFRA = Path(__file__).resolve().parent
OFFICIAL = frozenset(("index.html", "main.css", "main.js", "access.css", "access.js", "media/xiaoji.png",
                      "media/mia.webp", "media/summit.webp", *(f"media/screens/{name}.webp" for name in
                      ("web-home", "web-map", "web-scenery", "web-poll", "android-home", "android-wardrobe",
                       "android-activities"))))
# Deliberately un-installable, approved dummy. No arbitrary package can be previewed.
SIGNER = "503d1b127919245b48662d0a325fb4db5f5905fb2e5fb15f905112795d4ad5ce"
FIXTURE_DIGEST = "bd5ad228bb0a88bb4a74cfbae8d7e2f142490d20b55a17b511ac9cff9da55e1a"
ACCESS = "X-Snow-Preview-Access"
UPSTREAM = "X-Snow-Preview-Upstream"


def _checked_path(folder: Path, name: str) -> Path:
    file = folder / name
    current = folder
    for part in ("", *Path(name).parts):
        current /= part
        if current.is_symlink() or getattr(current, "is_junction", lambda: False)():
            raise ValueError("links are not review inputs")
    if not file.is_file() or not file.resolve().is_relative_to(folder.resolve()):
        raise ValueError("expected a regular file")
    return file


def _unique(items):
    if len(dict(items)) != len(items):
        raise ValueError("duplicate field")
    return dict(items)


def verify_android(folder: Path, *, code: int, digest: str, signer: str) -> tuple[Path, bytes]:
    """Compare release files with an independent receipt. Does not replace apksigner."""
    feed = _checked_path(folder, "current.json")
    with feed.open("rb") as source:
        document = source.read(16385)
    if len(document) > 16384 or type(code) is not int or code not in (8, 9) or not re.fullmatch("[a-f0-9]{64}", signer):
        raise ValueError("unreviewed Android release")
    manifest = json.loads(document.decode("utf-8"), object_pairs_hook=_unique)
    package = _checked_path(folder, f"Xiaoji-2.0.0-{code}.apk")
    size = package.stat().st_size
    expected = {"version": "2.0.0", "package": "com.projectsnow.mobile", "code": code, "apk_bytes": size,
                "signer_sha256": signer, "sha256": digest, "debuggable": False}
    if not (0 < size <= 768 * 1024 * 1024) or manifest != expected or any(
            type(manifest[k]) is not type(v) for k, v in expected.items()):
        raise ValueError("release metadata mismatch")
    with package.open("rb") as source:
        checksum = sha256()
        for block in iter(lambda: source.read(1024 * 1024), b""):
            checksum.update(block)
    if checksum.hexdigest() != digest:
        raise ValueError("package digest mismatch")
    return package, document


@dataclass(frozen=True)
class Preview:
    origin: str
    config: Path
    upstream_key: str = field(repr=False)
    _access: str = field(repr=False)

    def authorize(self, context):
        """Only for a fresh Playwright context with service_workers='block'."""
        def allow(route):
            url = urlsplit(route.request.url)
            if f"{url.scheme}://{url.netloc}" != self.origin:
                return route.abort()
            return route.continue_(headers={**route.request.headers, ACCESS: self._access})
        context.route("**/*", allow)


def prepare(root: Path, *, port: int, upstream_port: int, official: Path | None = None,
            approved: dict[str, str] | None = None, android: Path | None = None,
            android_pin: tuple[str, str, str] | None = None) -> Preview:
    """Prepare an offline snapshot. Real APKs require external acceptance pins (APK, JSON, signer)."""
    root = root.resolve()
    if (any(type(p) is not int or not 1024 <= p <= 65535 for p in (port, upstream_port)) or port == upstream_port
            or not re.fullmatch(r"[\w.:/\-]+", root.as_posix()) or any(root.iterdir())):
        raise ValueError("use distinct ephemeral ports and a new temporary folder")
    if official is not None:
        if not approved or set(approved) != OFFICIAL:
            raise ValueError("expected the exact reviewed site receipt")
        for name in OFFICIAL:
            source = _checked_path(official, name)
            copied = root / "private/official" / name
            copied.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, copied)
            if sha256(copied.read_bytes()).hexdigest() != approved[name]:
                raise ValueError("site receipt mismatch")
    if android_pin is not None and (android is None or len(android_pin) != 3 or android_pin[2] != SIGNER
                                    or any(not re.fullmatch("[a-f0-9]{64}", x) for x in android_pin)):
        raise ValueError("Android acceptance receipt required")
    if android is not None:
        dest = root / "private/downloads/android"
        dest.mkdir(parents=True)
        digest, feed_digest, signer = android_pin or (FIXTURE_DIGEST, "", "0" * 64)
        apk, manifest = verify_android(android, code=9, digest=digest, signer=signer)
        if android_pin and (digest == FIXTURE_DIGEST or sha256(manifest).hexdigest() != feed_digest):
            raise ValueError("unreviewed Android feed")
        staged = dest / apk.name
        shutil.copyfile(apk, staged)
        with staged.open("rb") as copied:
            checksum = sha256()
            for block in iter(lambda: copied.read(1024 * 1024), b""):
                checksum.update(block)
        if checksum.hexdigest() != digest:
            raise ValueError("Android file changed while staging")
        # The feed is visible last, and only beside an exact independently verified APK.
        (dest / "current.json").write_bytes(manifest)

    host = f"127.0.0.1:{port}"
    preview = Preview("http://" + host, root / "Caddyfile", secrets.token_hex(32), secrets.token_hex(32))
    owner = secrets.token_hex(32)
    template = (INFRA / "owner-waiting.html").read_text(encoding="utf-8")
    css = template.split("<style>", 1)[1].split("</style>", 1)[0]
    # A one-pixel placeholder avoids requiring production files.
    placeholder = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
                   "+M/wHwAF/gL+Xw9xGQAAAABJRU5ErkJggg==")
    page = root / "owner/page"
    page.mkdir(parents=True)
    (page / "waiting.html").write_bytes(template.replace("__STICKER__", placeholder).encode())
    policy = (INFRA / "owner-access.caddy").read_text(encoding="utf-8").replace("__OWNER_TOKEN__", owner)
    policy = policy.replace("__STYLE_HASH__", b64encode(sha256(css.encode()).digest()).decode())
    config = (INFRA / "Caddyfile").read_text(encoding="utf-8")
    gate = "import /etc/project-snow-routing/owner/access.caddy"
    if config.count(gate) != 1 or config.count(":8080 {") != 1 or config.count("admin 127.0.0.1:2019") != 1:
        raise ValueError("unknown Caddy template")
    config = (config.replace("admin 127.0.0.1:2019", "admin off")
              .replace(":8080 {", f"http://:{port} {{\n\tbind 127.0.0.1")
              .replace("not host snow.xiaob.dev", "not host 127.0.0.1")
              .replace("https://snow.xiaob.dev", preview.origin)
              .replace("https://stats.xiaob.dev", "").replace("https://challenges.cloudflare.com", ""))
    # Scope the credential to a single origin, never the shared loopback cookie jar.
    # Reject the real launcher's entry points. Do not forward redirects with the preview header.
    config = config.replace(gate, f"""@launcher path /_owner/*
        respond @launcher 404
        @preview header {ACCESS} {preview._access}
        request_header @preview Cookie "__Host-snow-owner={owner}; {{http.request.header.Cookie}}"
        request_header -{ACCESS}
        request_header -{UPSTREAM}
        {gate}""")
    files = {"Caddyfile": config, "owner/access.caddy": policy,
             "upstream.caddy": f"to 127.0.0.1:{upstream_port}\nheader_up {UPSTREAM} {preview.upstream_key}\nheader_down -Location\n"}
    for name, source in files.items():
        (root / name).write_bytes(source.replace("/etc/project-snow-routing/", root.as_posix() + "/").encode())
    return preview
