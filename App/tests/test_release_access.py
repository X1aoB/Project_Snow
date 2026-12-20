"""Public and restricted audiences on the real isolated gateway, using synthetic files."""
from contextlib import closing
from hashlib import sha256
from http.client import HTTPConnection
import json
import shutil

import pytest

from ops import owner_access
from ops.release_access import APK, FILMS, FORMAL_APK, LAST_APK, OLD_APK, POSTER, Audience, render
from scripts.open_owner_console import COOKIE
from tests.test_owner_deployment import APP, FIXTURE, HOST, SAMPLE, gateway, request
from tests.test_private_routes import MIME, SITE, SITE_CSP

VALID = f"{COOKIE}={SAMPLE}"
STALE = f"{COOKIE}={'0' * 64}"
INDEX = "/downloads/android/current.json"


@pytest.fixture
def fixtures(monkeypatch, tmp_path):
    monkeypatch.setattr(owner_access, "STICKER_DIGEST", sha256(FIXTURE).hexdigest())
    files = {"/official/" + name: ("synthetic:" + name).encode() for name in SITE}
    files.update({INDEX: b'{"code":10}', APK: b"package-11", OLD_APK: b"package-9", LAST_APK: b"package-10"})
    for key, body in files.items():
        dest = tmp_path / "private" / key[1:]
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(body)
    return files


def policy(audience):
    return render(APP / "infra", FIXTURE, SAMPLE, audience=audience)


def test_publication_is_explicit_and_only_changes_the_sealed_policy(tmp_path, fixtures):
    original = owner_access.render(APP / "infra", FIXTURE, SAMPLE)
    for mode in Audience:
        files = policy(mode)
        assert files.keys() == original.keys()
        assert {k for k in files if files[k] != original[k]} == {"access.caddy", "sealed.json"}
        assert json.loads(files["sealed.json"]) == {
            k: sha256(v).hexdigest() for k, v in files.items() if k != "sealed.json"
        }
        assert [k for k, v in files.items() if SAMPLE.encode() in v] == ["access.caddy"]
    assert policy(Audience.RESTRICTED)["access.caddy"].replace(f", '{APK}'".encode(), b"") == original["access.caddy"]
    for invalid in (None, False, "public", 1):
        with pytest.raises(ValueError):
            policy(invalid)
    for name in ("owner-access.caddy", "owner-waiting.html", "Caddyfile"):
        shutil.copyfile(APP / "infra" / name, tmp_path / name)
    for name in ("owner-access.caddy", "Caddyfile"):
        src = tmp_path / name
        saved = src.read_bytes()
        src.write_bytes(saved + b"\n")
        with pytest.raises(ValueError):
            render(tmp_path, FIXTURE, SAMPLE, audience=Audience.PUBLIC)
        src.write_bytes(saved)


def fetch(port, path, cookie="", method="GET", **headers):
    with closing(HTTPConnection("127.0.0.1", port, timeout=5)) as http:
        actual = {"Host": HOST, **headers}
        if cookie:
            actual["Cookie"] = cookie
        http.request(method, path, headers=actual)
        response = http.getresponse()
        return response.status, response.headers, response.read()


def test_restricted_stage_keeps_release_11_and_site_behind_the_gate(tmp_path, fixtures):
    with gateway(tmp_path, rendered=policy(Audience.RESTRICTED)) as (port, calls):
        for path in ("/", "/public/v1/config", "/official/", *fixtures):
            for cookie in ("", STALE):
                status, headers, body = fetch(port, path, cookie)
                assert status == 503 and "no-store" in headers["Cache-Control"]
                assert b"package-" not in body and b"synthetic:" not in body
            if path in fixtures:
                assert fetch(port, path, VALID)[::2] == (200, fixtures[path])
        assert not calls


def test_public_play_without_pairing_and_no_owner_handoff_for_guests(tmp_path, fixtures):
    with gateway(tmp_path, rendered=policy(Audience.PUBLIC)) as (port, calls):
        for cookie in ("", STALE, VALID):
            calls.clear()
            for path in ("/", "/index.html", "/announcements.json", "/public/v1/config",
                         "/public/v1/health/live", "/public/v2/account", "/public/v1/characters",
                         "/downloads/snow-codex-connector.mjs"):
                status, headers, body = fetch(port, path, cookie)
                assert status == 200 and json.loads(body)["version"] == "2.0.0"
                assert "no-store" in headers["Cache-Control"] and not headers["Set-Cookie"]
                assert not headers["Retry-After"] and not headers["Location"]
                assert calls[-1] == (path, "")
            for path in ("/app.6d125ef8d8ea621e.js", "/ui/voices.0123456789abcdef.js"):
                status, headers, _ = fetch(port, path, cookie)
                assert status == 200 and "immutable" in headers["Cache-Control"]
                assert headers["CDN-Cache-Control"] == "no-store"
            for path in ("/public/v2/records/push", "/public/v1/byok/session",
                         "/public/v1/subscription/pair", "/public/v1/subscription/connector/poll"):
                attached = "acct=1; " + (cookie + "; " if cookie else "") + "lang=zh"
                assert request(port, path, attached, "POST")[0] == 200
                assert calls[-1] == (path, "acct=1; lang=zh")
        calls.clear()
        for path in ("/api/v1/config", "/admin/v1/feedback", "/internal", "/docs",
                     "/public/v1/health/ready", "/public/v1/health/full"):
            assert fetch(port, path)[0] == 404
        for cookie in ("", STALE):
            assert fetch(port, "/_owner/prepare", cookie, "POST", Origin="https://" + HOST,
                         **{"X-Snow-Owner-Flow": "prepare", "Content-Type": "application/json"})[0] == 404
            assert fetch(port, "/_owner/enter", cookie)[0] == 404
        assert fetch(port, "/", Host="test.invalid")[0] == 421
        assert fetch(port, "/public/v2/records/push", method="POST", Origin="https://test.invalid")[0] == 403
        assert fetch(port, "/public/v2/records/push", method="POST", Origin="https://" + HOST)[0] == 415
        assert not calls
        assert request(port, "/_owner/prepare", VALID, "POST")[0] == 200
        assert calls == [("/_owner/prepare", "")]


def test_public_site_and_update_whitelist_and_rollback(tmp_path, fixtures):
    # The old feed is withdrawn under restricted access. Never offer 10 to an unpaired app.
    target = tmp_path / "private" / INDEX[1:]
    preserved = tmp_path / "rollback.json"
    target.rename(preserved)
    with gateway(tmp_path, rendered=policy(Audience.PUBLIC)) as (port, calls):
        calls.clear()
        for path in (OLD_APK, LAST_APK):
            for cookie in ("", STALE):
                assert fetch(port, path, cookie)[0] == 404
            assert fetch(port, path, VALID)[::2] == (200, fixtures[path])
        assert preserved.read_bytes() == fixtures[INDEX]
        for cookie in ("", STALE, VALID):
            assert fetch(port, INDEX, cookie)[0] == 404
        # The new handset gets a public application before any update is announced.
        assert fetch(port, "/")[0] == 200
        calls.clear()
        assert fetch(port, APK)[::2] == (200, fixtures[APK])
        fixtures[INDEX] = b'{"code":11}'
        staged = tmp_path / "next.json"
        staged.write_bytes(fixtures[INDEX])
        staged.rename(target)
        for path in ("/official/", *("/official/" + n for n in SITE), INDEX, APK):
            canonical = path + "index.html" if path.endswith("/") else path
            for cookie in ("", STALE, VALID):
                status, headers, body = fetch(port, path, cookie, Range="bytes=0-1")
                assert status == 200 and body == fixtures[canonical]
                assert headers["Content-Type"].split(";")[0] == MIME[canonical.split(".")[-1]]
                assert headers.get_all("Cache-Control") == ["private, no-store, max-age=0"]
                assert headers["CDN-Cache-Control"] == headers["Cloudflare-CDN-Cache-Control"] == "no-store"
                assert not headers["Content-Range"] and headers["Accept-Ranges"] == "none"
                assert not headers["Location"] and not headers["Set-Cookie"]
                if path.startswith("/official/"):
                    assert headers.get_all("Content-Security-Policy") == [SITE_CSP]
                if path == APK:
                    assert headers["Content-Disposition"] == "attachment"
                assert fetch(port, path, cookie, "HEAD")[::2] == (200, b"")
        for path in ("/official/site.sha256", "/official/other.js", "/official/media/",
                     "/downloads/android/", INDEX + "?next=1", APK + ".bak", APK.replace("-11.", "-12.")):
            assert fetch(port, path)[0] == 404
        assert request(port, APK, method="POST")[0] == 405
        assert not calls
        # Withdrawal does not require the unpaired app to obtain an owner cookie.
        target.rename(staged)
        assert fetch(port, INDEX)[0] == 404
        assert fetch(port, "/")[0] == 200
        assert fetch(port, "/official/")[0] == 200
        assert fetch(port, "/public/v1/config")[0] == 200


@pytest.fixture
def formal_files(tmp_path, fixtures):
    assert FORMAL_APK == "/downloads/android/Xiaoji-2.0.0-12.apk"
    assert len(SITE) + len(FILMS) + 1 == 33
    release = {
        INDEX: b'{"code":11}',
        FORMAL_APK: b"new-synthetic-package",
        POSTER: b"new-synthetic-poster",
        **{name: name.encode() + bytes(range(256)) * 32 for name in FILMS},
    }
    for key, payload in release.items():
        dest = tmp_path / "private" / key[1:]
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload)
    return {**fixtures, **release}


def formal_policy(audience):
    result = render(APP / "infra", FIXTURE, SAMPLE, audience=audience, formal=True)
    original = policy(audience)
    assert {k for k, v in result.items() if v != original[k]} == {"sealed.json", "access.caddy"}
    assert json.loads(result["sealed.json"]) == {
        k: sha256(v).hexdigest() for k, v in result.items() if k != "sealed.json"
    }
    return result


def no_shared_caching(headers):
    assert "no-store" in headers["Cache-Control"]
    assert headers["CDN-Cache-Control"] == headers["Cloudflare-CDN-Cache-Control"] == "no-store"
    assert not headers["Location"] and not headers["Set-Cookie"]


@pytest.mark.parametrize("audience", list(Audience))
def test_only_two_trailer_files_allow_seeking(tmp_path, formal_files, audience):
    with gateway(tmp_path, rendered=formal_policy(audience)) as (port, calls):
        calls.clear()
        if audience is Audience.RESTRICTED:
            for path in (*FILMS, POSTER, FORMAL_APK):
                for cookie in ("", STALE):
                    status, headers, body = fetch(port, path, cookie, Range="bytes=0-1")
                    assert status == 503 and not headers["Content-Range"] and formal_files[path] not in body
                    assert body == fetch(port, path, cookie)[2]
                    no_shared_caching(headers)
        cookies = ("", STALE, VALID) if audience is Audience.PUBLIC else (VALID,)
        for cookie in cookies:
            for name in FILMS:
                expected = formal_files[name]
                for method in ("GET", "HEAD"):
                    status, h, data = fetch(port, name, cookie, method, **{"Accept-Encoding": "gzip, zstd"})
                    no_shared_caching(h)
                    assert status == 200 and data == (expected if method == "GET" else b"")
                    assert int(h["Content-Length"]) == len(expected) and h["Accept-Ranges"] == "bytes"
                    assert h["Content-Type"] == "video/mp4" and not h["Content-Encoding"]
                    assert not h["Content-Disposition"] and not h["Content-Range"]
                for value, start, stop in (("0-1", 0, 2), ("239-1803", 239, 1804),
                                           ("-37", len(expected) - 37, len(expected)), ("7000-", 7000, len(expected))):
                    status, h, data = fetch(port, name, cookie, Range=f"bytes={value}")
                    no_shared_caching(h)
                    assert status == 206 and data == expected[start:stop]
                    assert h["Content-Type"] == "video/mp4" and h["Accept-Ranges"] == "bytes"
                    assert int(h["Content-Length"]) == stop - start
                    assert h["Content-Range"] == f"bytes {start}-{stop - 1}/{len(expected)}"
                    assert not h["Content-Encoding"] and not h["Content-Disposition"]
                status, h, data = fetch(port, name, cookie, Range=f"bytes={len(expected)}-")
                assert status == 416 and not data.startswith(expected[:16])
                assert h["Content-Range"] == f"bytes */{len(expected)}"
                no_shared_caching(h)
                status, h, data = fetch(port, name, cookie, Range="bytes=0-3", **{"If-Range": '"old-etag"'})
                assert status == 200 and data == expected
                assert fetch(port, name, cookie, method="POST")[0] == 405
            for path in (FILMS[0] + "?variant=1", FILMS[0].replace("720p", "720P"), FILMS[1].replace("1080", "%31080"),
                         POSTER + ".bak", "/official/media/film/other.mp4", "/official/media/film/",
                         FORMAL_APK.replace("-12.", "-13."), FORMAL_APK + "?next=1"):
                assert fetch(port, path, cookie, Range="bytes=1-2")[0] == 404
        assert not calls


def test_formal_manifest_swap_and_public_rollback_keep_the_old_client_working(tmp_path, formal_files):
    with gateway(tmp_path, rendered=formal_policy(Audience.PUBLIC)) as (port, calls):
        calls.clear()
        current = tmp_path / "private" / INDEX[1:]
        for path, expected in formal_files.items():
            if path in (LAST_APK, OLD_APK):
                assert fetch(port, path)[0] == 404
                continue
            if path in FILMS:
                continue
            status, headers, body = fetch(port, path, Range="bytes=0-1")
            no_shared_caching(headers)
            assert status == 200 and body == expected
            assert headers["Accept-Ranges"] == "none" and not headers["Content-Range"]
            assert headers["Content-Type"].split(";")[0] == MIME[path.split(".")[-1]]
            if path.startswith("/official/"):
                assert headers.get_all("Content-Security-Policy") == [
                    SITE_CSP.replace("connect-src 'self';", "connect-src 'self'; media-src 'self';")]
            if path == FORMAL_APK:
                assert headers["Content-Disposition"] == "attachment; filename=Xiaoji-2.0.0.apk"
            assert fetch(port, path, method="HEAD")[::2] == (200, b"")
        # Keep 11 available until its replacement can be downloaded in full.
        assert fetch(port, "/official/")[2] == formal_files["/official/index.html"]
        assert not calls
        for code in (11, 12, 11):
            if code != 11 or json.loads(current.read_bytes())["code"] != 11:
                staged = tmp_path / "current.next"
                staged.write_bytes(json.dumps({"code": code}).encode())
                staged.replace(current)
            for cookie in ("", STALE, VALID):
                status, headers, body = fetch(port, INDEX, cookie)
                assert status == 200 and json.loads(body)["code"] == code
                no_shared_caching(headers)
                path = f"/downloads/android/Xiaoji-2.0.0-{code}.apk"
                assert fetch(port, path, cookie)[::2] == (200, formal_files[path])
            assert fetch(port, "/")[0] == 200
            assert fetch(port, "/_owner/prepare")[0] == 404
