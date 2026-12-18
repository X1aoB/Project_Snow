"""All service processes here use fresh, disposable credentials and loopback sockets."""
from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
from socket import socket
import subprocess
import threading
import time

import pytest

from infra.private_preview import ACCESS, UPSTREAM, prepare, verify_android
from tests.test_private_routes import WEB


def android_fixture(folder):
    folder.mkdir()
    payload = b"NOT-AN-APK. LOCAL FIXTURE ONLY. "
    (folder / "Xiaoji-2.0.0-9.apk").write_bytes(payload)
    manifest = dict(version="2.0.0", package="com.projectsnow.mobile", code=9, sha256=sha256(payload).hexdigest(),
                    signer_sha256="0" * 64, debuggable=False, apk_bytes=len(payload))
    (folder / "current.json").write_text(json.dumps(manifest))
    return manifest


def test_refuses_unsigned_changes_or_metadata_substitution(tmp_path):
    folder = tmp_path / "android"
    manifest = android_fixture(folder)
    args = dict(code=9, digest=manifest["sha256"], signer=manifest["signer_sha256"])
    verify_android(folder, **args)
    for change in (dict(debuggable=0), dict(code=8), dict(version="2.0.1"), dict(sha256="f" * 64),
                   dict(signer_sha256="a" * 64), dict(package="other"), dict(apk_bytes=100), dict(url="/")):
        (folder / "current.json").write_text(json.dumps({**manifest, **change}))
        with pytest.raises(ValueError):
            verify_android(folder, **args)
    (folder / "current.json").write_text(json.dumps(manifest))
    (folder / "Xiaoji-2.0.0-9.apk").write_bytes(b"x" * 32)
    with pytest.raises(ValueError):
        verify_android(folder, **args)


@contextmanager
def local_caddy(preview):
    binary = os.environ.get("SNOW_TEST_CADDY_BIN") or shutil.which("caddy")
    if not binary:
        pytest.skip("set SNOW_TEST_CADDY_BIN for real Caddy tests")
    root = preview.config.parent
    env = {**os.environ, **dict.fromkeys(["APPDATA", "LOCALAPPDATA", "HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME"], str(root))}
    proc = subprocess.Popen([str(Path(binary).resolve()), "run", "--config", "Caddyfile", "--adapter", "caddyfile"],
                            cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        for _ in range(100):
            assert proc.poll() is None
            try:
                fetch(preview.origin, "/")
                break
            except OSError:
                time.sleep(.05)
        else:
            pytest.fail("gateway timeout")
        yield
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=10)


def fetch(origin, path, headers=None):
    client = HTTPConnection("127.0.0.1", int(origin.split(":")[-1]), timeout=3)
    try:
        client.request("GET", path, headers=headers or {})
        reply = client.getresponse()
        return reply.status, reply.read()
    finally:
        client.close()


def test_loopback_requires_both_boundaries(tmp_path):
    site = tmp_path / "site"
    receipt = {}
    for name in WEB:
        target = site / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(name.encode())
        receipt[name] = sha256(target.read_bytes()).hexdigest()
    (site / "notes.txt").write_bytes(b"not for preview")
    android_fixture(tmp_path / "android")
    root = tmp_path / "gateway"
    root.mkdir()
    access_seen = []

    class App(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            access_seen.append(bool(self.headers.get(ACCESS) or self.headers.get("Cookie", "").strip("; ")))
            signed = secrets.compare_digest(self.headers.get(UPSTREAM, ""), preview.upstream_key)
            self.send_response(200 if signed else 403)
            self.end_headers()

    with ThreadingHTTPServer(("127.0.0.1", 0), App) as server:
        with socket() as local:
            local.bind(("127.0.0.1", 0))
            port = local.getsockname()[1]
        preview = prepare(root, port=port, upstream_port=server.server_port,
                          official=site, approved=receipt, android=tmp_path / "android")
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with local_caddy(preview):
                auth = {ACCESS: preview._access}
                assert fetch(f"http://127.0.0.1:{server.server_port}", "/")[0] == 403
                for path in ("/", "/official/", "/downloads/android/current.json", "/downloads/android/Xiaoji-2.0.0-9.apk"):
                    assert fetch(preview.origin, path, {UPSTREAM: "wrong"})[0] == 503
                    assert fetch(preview.origin, path, auth)[0] == 200
                assert fetch(preview.origin, "/official/notes.txt", auth)[0] == 404
                assert not (root / "private/official/notes.txt").exists()
                assert not any(access_seen)
                assert fetch(preview.origin, "/_owner/enter", auth)[0] == 404
                assert fetch(preview.origin, "/", {**auth, "Host": "elsewhere.invalid"})[0] == 421
        finally:
            server.shutdown()
            worker.join(timeout=3)


def test_release_preview_requires_the_reviewed_feed_and_package(tmp_path):
    from infra.private_preview import SIGNER
    source = tmp_path / "accepted"
    manifest = android_fixture(source)
    package = source / "Xiaoji-2.0.0-9.apk"
    package.write_bytes(b"synthetic content, not an installer")
    digest = sha256(package.read_bytes()).hexdigest()
    manifest.update(sha256=digest, signer_sha256=SIGNER, apk_bytes=package.stat().st_size)
    feed = source / "current.json"
    feed.write_text(json.dumps(manifest))
    pins = (digest, sha256(feed.read_bytes()).hexdigest(), SIGNER)
    for n, pin in enumerate((None, (digest, "f" * 64, SIGNER), (*pins[:2], "0" * 64))):
        root = tmp_path / str(n)
        root.mkdir()
        with pytest.raises(ValueError):
            prepare(root, port=10999, upstream_port=11000, android=source, android_pin=pin)
        assert not (root / "private/downloads/android/current.json").exists()
    root = tmp_path / "pinned"
    root.mkdir()
    prepare(root, port=10999, upstream_port=11000, android=source, android_pin=pins)
    assert (root / "private/downloads/android/current.json").read_bytes() == feed.read_bytes()
