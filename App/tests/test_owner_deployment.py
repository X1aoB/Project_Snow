"""Exercise the actual Caddy binary against a disposable loopback application."""
from __future__ import annotations

from base64 import b64encode
from contextlib import contextmanager, closing
from hashlib import sha256
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
from socket import socket
import subprocess
import threading
import time

import pytest

from infra import public_smoke
from ops import owner_access, release_access, smoke_audience

APP = Path(__file__).resolve().parents[1]
FIXTURE = b"synthetic sticker"
SAMPLE = "ab" * 32
HOST = "snow.xiaob.dev"


def test_launcher_never_adds_an_origin_wide_header_or_a_persistent_cookie():
    from scripts import open_owner_console as launcher
    saved = []

    class Session:
        def add_cookies(self, values):
            saved.extend(values)

    launcher.authorize(Session(), SAMPLE)
    assert saved == [{"name": "__Host-snow-owner", "value": SAMPLE, "url": "https://snow.xiaob.dev/",
                      "secure": True, "httpOnly": True, "sameSite": "Strict"}]
    with pytest.raises(ValueError):
        launcher.authorize(Session(), SAMPLE + "; another=value")


def test_asset_and_owner_identity_are_bound(monkeypatch):
    with pytest.raises(ValueError, match="sticker"):
        owner_access.render(APP / "infra", FIXTURE, SAMPLE)
    monkeypatch.setattr(owner_access, "STICKER_DIGEST", sha256(FIXTURE).hexdigest())
    for value in ("", "a" * 63, "a" * 63 + ".", SAMPLE + "\n"):
        with pytest.raises(ValueError, match="secret"):
            owner_access.render(APP / "infra", FIXTURE, value)
    files = owner_access.render(APP / "infra", FIXTURE, SAMPLE)
    assert [key for key, content in files.items() if SAMPLE.encode() in content] == ["access.caddy"]
    page = files["page/waiting.html"]
    assert "分析员，请等待服务器开放喵~" in page.decode().replace("<span>", "").replace("</span>", "")
    assert b"<script" not in page and b64encode(FIXTURE) in page
    css = page.split(b"<style>")[1].split(b"</style>")[0]
    assert b64encode(sha256(css).digest()) in files["access.caddy"]
    seals = json.loads(files["sealed.json"])
    assert seals == {key: sha256(data).hexdigest() for key, data in files.items() if key != "sealed.json"}


def request(port, path, cookie="", method="GET", host=HOST):
    with closing(HTTPConnection("127.0.0.1", port, timeout=3)) as client:
        client.request(method, path, headers={"Host": host, "Cookie": cookie,
                       "Origin": "https://" + HOST, "Content-Type": "application/json"})
        response = client.getresponse()
        return response.status, response.headers, response.read()


@contextmanager
def gateway(root, sticker=FIXTURE, *, handoff=None, rendered=None, responses=None):
    binary = os.getenv("SNOW_TEST_CADDY_BIN") or shutil.which("caddy")
    if not binary:
        pytest.skip("use SNOW_TEST_CADDY_BIN to run the isolated gateway test")
    calls = []

    class Application(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            calls.append((self.path, self.headers.get("Cookie", "")))
            if handoff and self.path.startswith("/_owner/"):
                handoff(self)
                return
            body = (responses or {}).get(self.path, b'{"status":"ok","version":"2.0.0"}')
            if callable(body):
                body(self)
                return
            self.send_response(404 if self.path.startswith("/missing.") else 200)
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        do_HEAD = do_GET
        do_POST = do_GET

    with socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with ThreadingHTTPServer(("127.0.0.1", 0), Application) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        folder = root / "owner"
        (folder / "page").mkdir(parents=True)
        (root / "upstream.caddy").write_bytes(f"to 127.0.0.1:{server.server_port}\n".encode())
        if rendered is None:
            rendered = owner_access.render(APP / "infra", sticker, SAMPLE)
        for name, payload in rendered.items():
            if name in ("access.caddy", "Caddyfile"):
                payload = (payload.replace(b"/etc/project-snow-routing/", root.as_posix().encode() + b"/")
                           .replace(b"admin 127.0.0.1:2019", b"admin off")
                           .replace(b":8080 {", f"http://:{port} {{\n bind 127.0.0.1".encode()))
            (folder / name).write_bytes(payload)
        env = {**os.environ, "XDG_DATA_HOME": str(root), "XDG_CONFIG_HOME": str(root),
               "APPDATA": str(root), "LOCALAPPDATA": str(root), "HOME": str(root)}
        with (root / "caddy.log").open("wb") as log:
            process = subprocess.Popen([str(Path(binary).resolve()), "run", "--config", "owner/Caddyfile",
                                        "--adapter", "caddyfile"], cwd=root, env=env,
                                       stdout=log, stderr=log, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                for _ in range(100):
                    if process.poll() is not None:
                        raise RuntimeError("test gateway exited during startup")
                    try:
                        request(port, "/")
                        break
                    except OSError:
                        time.sleep(.05)
                else:
                    raise RuntimeError("test gateway did not start")
                yield port, calls
            finally:
                if process.poll() is None:
                    process.terminate()
                process.wait(timeout=10)
                server.shutdown()
                worker.join(timeout=3)


def smoke_arguments(tmp_path, expected, observed, overlay="true", legacy=0, fail=0):
    """Exercise the real promotion branch, replacing the container call only."""
    shell = shutil.which("sh")
    if not shell:
        pytest.skip("post-switch dispatch requires a POSIX shell")
    script = (APP / "ops/promote.sh").read_text(encoding="utf-8")
    section = script[script.index("post_switch_smoke_ok=1"):script.index('if [ "$post_switch_smoke_ok"')]
    command = """
set -eu
service=synthetic
smoke_script=/dev/null
expected_audience=$1
edge_owner_only=$3
legacy_rollback_compat=$4
observed=$2
fail=$5
smoke_audience() { printf '%s' "$observed"; }
compose() { printf '%s' "$*"; return "$fail"; }
""" + section + '\n[ "$post_switch_smoke_ok" = 1 ]\n'
    return subprocess.run([shell, "-c", command, "smoke", expected, observed, overlay, str(legacy), str(fail)],
                          cwd=tmp_path, text=True, capture_output=True, timeout=10)


@pytest.mark.parametrize("formal,installers_210", [(False, False), (True, False), (True, True)])
@pytest.mark.parametrize("audience", list(release_access.Audience))
def test_overlay_promotion_checks_the_actual_audience(
    tmp_path, monkeypatch, formal, installers_210, audience
):
    monkeypatch.setattr(owner_access, "STICKER_DIGEST", sha256(FIXTURE).hexdigest())
    files = release_access.render(APP / "infra", FIXTURE, SAMPLE, audience=audience, formal=formal,
                                  installers_210=installers_210)
    mode = smoke_audience.identify(files)
    assert mode == audience.value
    result = smoke_arguments(tmp_path, mode, mode, legacy=1)
    restricted = audience is release_access.Audience.RESTRICTED
    assert result.returncode == 0
    assert result.stdout == ("exec -T synthetic python - http://caddy:8080 --mode public" +
                             (" --owner-only" if restricted else ""))
    responses = {"/public/v1/config": b'{"history_policy":"browser_indexeddb_plaintext"}',
                 "/public/v1/characters": b'{"count":22}'}
    with gateway(tmp_path, rendered=files, responses=responses) as (port, calls):
        calls.clear()
        base = f"http://127.0.0.1:{port}"
        public_smoke.run(base=base, mode="public", owner_only="--owner-only" in result.stdout)
        assert [path for path, _ in calls] == (["/public/v1/health/live"] if restricted else [
            "/public/v1/health/live", "/public/v1/config", "/public/v1/characters"])
        with pytest.raises(public_smoke.SmokeFailure):
            public_smoke.run(base=base, mode="public", owner_only=not restricted)


def test_unknown_or_mismatched_overlay_and_failed_smoke_block_promotion(tmp_path, monkeypatch):
    monkeypatch.setattr(owner_access, "STICKER_DIGEST", sha256(FIXTURE).hexdigest())
    files = owner_access.render(APP / "infra", FIXTURE, SAMPLE)
    assert smoke_audience.identify(files) == "restricted"
    for name, data in (("access.caddy", files["access.caddy"] + b"\n"),
                       ("access.caddy", files["access.caddy"].replace(SAMPLE.encode(), b"0" * 64, 1)),
                       ("page/waiting.html", files["page/waiting.html"] + b"\n")):
        other = dict(files)
        other[name] = data
        hashes = json.loads(files["sealed.json"])
        hashes[name] = sha256(data).hexdigest()
        other["sealed.json"] = (json.dumps(hashes, sort_keys=True) + "\n").encode()
        with pytest.raises(ValueError) as error:
            smoke_audience.identify(other)
        assert SAMPLE not in str(error.value)
    for expected, actual, overlay in (("public", "restricted", "true"), ("public", "public", "false"),
                                      ("unknown", "unknown", "true"), ("plain", "plain", "true")):
        result = smoke_arguments(tmp_path, expected, actual, overlay)
        assert result.returncode != 0 and not result.stdout
    for mode in ("public", "restricted"):
        assert smoke_arguments(tmp_path, mode, mode, fail=1).returncode != 0
    for legacy in (0, 1):
        result = smoke_arguments(tmp_path, "plain", "plain", "false", legacy)
        assert result.returncode == 0 and "--mode public" in result.stdout
        assert ("--allow-private-health" in result.stdout) == bool(legacy)


def test_guest_owner_cache_and_smoke(tmp_path, monkeypatch):
    monkeypatch.setattr(owner_access, "STICKER_DIGEST", sha256(FIXTURE).hexdigest())
    with gateway(tmp_path) as (port, calls):
        owner = "__Host-snow-owner=" + SAMPLE
        for value in ("", "x" + owner, owner + "0", owner[:-1], "note=" + owner, "role=owner"):
            status, headers, body = request(port, "/?role=owner", value)
            assert status == 503 and b"data:image/png" in body
            assert headers["Retry-After"] == "3600" and "sha256-" in headers["Content-Security-Policy"]
            assert "no-store" in headers["Cache-Control"] and not headers["Set-Cookie"]
        assert request(port, "/", owner, host="example.invalid")[0] == 421
        assert request(port, "/public/v1/health/full", owner)[0] == 404
        assert request(port, "/public/v2/records/push", method="POST")[0] == 503
        assert request(port, "/public/v1/health/live", method="POST")[0] == 503
        for path in ("/media/test.webp", "/wardrobe/v1/objects/test.png", "/public/v1/config"):
            status, headers, body = request(port, path)
            assert status == 503 and json.loads(body) == {"code": "site_waiting"}
            assert headers["Cache-Control"].startswith("private")
        assert not calls
        public_smoke.run(base=f"http://127.0.0.1:{port}", mode="public", owner_only=True)
        assert calls == [("/public/v1/health/live", "")]
        for path in ("/", "/app.12345678.js", "/media/test.webp", "/public/v1/characters"):
            status, headers, body = request(port, path, "acct=1; " + owner + "; lang=zh")
            assert status == 200 and json.loads(body)["version"] == "2.0.0"
            assert headers.get_all("Cache-Control") == ["private, no-store, max-age=0"]
            assert headers["CDN-Cache-Control"] == "no-store" and "Cookie" in str(headers.get_all("Vary"))
            assert calls[-1] == (path, "acct=1; lang=zh")
            assert request(port, path)[0] == 503
        digest = "1234567890abcdef"
        for path in (f"/app.{digest}.js", f"/ui/voices.{digest}.js", f"/modules/character-stage/model.{digest}.mjs",
                     f"/wardrobe/2026.12.13.3/objects/{digest * 4}.webp", f"/spine-stage/objects/{digest * 4}.atlas",
                     f"/media/2026.10.18.character.webp92.2/expressions/a/stage/neutral.stage.{digest}.webp"):
            status, headers, _ = request(port, path, owner)
            assert status == 200
            assert headers.get_all("Cache-Control") == ["private, max-age=86400, immutable"]
            assert headers["CDN-Cache-Control"] == headers["Cloudflare-CDN-Cache-Control"] == "no-store"
            assert "Cookie" in str(headers.get_all("Vary"))
            status, headers, _ = request(port, path)
            assert status == 503 and "no-store" in headers["Cache-Control"]
            assert "no-store" in request(port, path, owner, "POST")[1]["Cache-Control"]
        for path in ("/", "/index.html", "/announcements.json", "/spine-stage/index.json", "/public/v2/account",
                     f"/public/v2/records/{digest}.json", f"/public/v1/messages.{digest}.js",
                     f"/media/2026.10.18.character.webp92.2/../../public/v2/account", f"/missing.{digest}.js"):
            assert "no-store" in request(port, path, owner)[1]["Cache-Control"]
        assert request(port, "/public/v2/records/push", owner, "POST")[0] == 200
        assert calls[-1][1] == ""
    assert SAMPLE not in (tmp_path / "caddy.log").read_text(encoding="utf-8")
