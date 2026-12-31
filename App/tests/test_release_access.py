"""Public and restricted audiences on the real isolated gateway, using synthetic files."""
from base64 import b64encode
from contextlib import closing
from hashlib import sha256
from http.client import HTTPConnection
import json
import shutil
import subprocess

import pytest

from ops import owner_access, release_access, smoke_audience
from ops.release_access import APK, FILMS, FORMAL_APK, LAST_APK, OLD_APK, POSTER, Audience, render
from scripts.fingerprint_public_frontend import ANDROID_LETTER_FALLBACK
from scripts.open_owner_console import COOKIE
from tests.test_owner_deployment import APP, FIXTURE, HOST, SAMPLE, gateway, request
from tests.test_private_routes import MIME, SITE, SITE_CSP

VALID = f"{COOKIE}={SAMPLE}"
STALE = f"{COOKIE}={'0' * 64}"
INDEX = "/downloads/android/current.json"
NOINDEX = ["noindex, nofollow, noarchive"]
INSTALLER_TYPES = {
    "/downloads/android/Xiaoji-2.1.0-13.apk": MIME["apk"],
    "/downloads/desktop/Xiaoji-2.1.0-win32-x64.exe": "application/vnd.microsoft.portable-executable",
    "/downloads/desktop/Xiaoji-2.1.0-darwin-arm64.dmg": "application/x-apple-diskimage",
    "/downloads/desktop/Xiaoji-2.1.0-darwin-x64.dmg": "application/x-apple-diskimage",
}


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


@pytest.mark.parametrize("formal,restricted_hash,public_hash", [
    (False, "8aa2d146002a93691c35d0c767ea47babe98b6728f4d93b158de49b5da8eb6d9",
     "c4f70c0c111632131cde6eff7187dace8d02b4da22e7a4465173ffd58565390c"),
    (True, "7b64723edb4e60e6121a131dfd130900f05ea97f876210664fed829eaf079896",
     "8f346efd15a2312bf2adcddc766f3409a656ba6f55cd4998775971dbee8d8d66"),
])
def test_exact_rollback_profiles_remain_recognizable(fixtures, formal, restricted_hash, public_hash):
    # Synthetic policies rendered at fc748950, before the public document exception.
    restricted = render(APP / "infra", FIXTURE, SAMPLE, audience=Audience.RESTRICTED, formal=formal)
    previous = render(APP / "infra", FIXTURE, SAMPLE, audience=Audience.PUBLIC, formal=formal, legacy_public=True)
    assert sha256(restricted["access.caddy"]).hexdigest() == restricted_hash
    assert sha256(previous["access.caddy"]).hexdigest() == public_hash
    assert smoke_audience.identify(restricted) == "restricted"
    assert smoke_audience.identify(previous) == "public"
    current = render(APP / "infra", FIXTURE, SAMPLE, audience=Audience.PUBLIC, formal=formal)
    assert current["access.caddy"].endswith(previous["access.caddy"])
    assert smoke_audience.identify(current) == "public"
    current["access.caddy"] = current["access.caddy"].replace(b"'/privacy/'", b"'/official/'")
    seals = json.loads(current["sealed.json"])
    seals["access.caddy"] = sha256(current["access.caddy"]).hexdigest()
    current["sealed.json"] = (json.dumps(seals, sort_keys=True) + "\n").encode()
    with pytest.raises(ValueError, match="Unrecognized"):
        smoke_audience.identify(current)


def document(handler):
    status = int(handler.headers.get("Test-Status", "200"))
    handler.send_response(status)
    handler.send_header("Content-Type", handler.headers.get("Test-Type", "text/html; charset=utf-8"))
    handler.send_header("X-Robots-Tag", "noindex")
    handler.send_header("Cache-Control", "public, max-age=31536000")
    if status in (301, 302, 307, 308):
        handler.send_header("Location", "/privacy/")
    handler.end_headers()
    if handler.command != "HEAD" and status not in (204, 304):
        handler.wfile.write(b"<title>synthetic</title>")


def test_android_recovery_is_bound_to_one_boot_script_and_a_public_installer_seal(fixtures):
    pin = "sha256-" + b64encode(sha256(ANDROID_LETTER_FALLBACK.encode()).digest()).decode()
    assert pin == release_access.ANDROID_LETTER_HASH
    old = render(APP / "infra", FIXTURE, SAMPLE, audience=Audience.PUBLIC, formal=True, installers_210=True)
    new = render(APP / "infra", FIXTURE, SAMPLE, audience=Audience.PUBLIC, formal=True, installers_210=True,
                 android_letters=True)
    assert smoke_audience.identify(old) == smoke_audience.identify(new) == "public"
    assert new["access.caddy"].endswith(old["access.caddy"])
    assert {k for k in new if old[k] != new[k]} == {"access.caddy", "sealed.json"}
    for audience, enabled in [(Audience.RESTRICTED, True), (Audience.PUBLIC, False)]:
        with pytest.raises(ValueError, match="Android letter"):
            render(APP / "infra", FIXTURE, SAMPLE, audience=audience, formal=True, installers_210=enabled,
                   android_letters=True)


def test_android_boot_hash_only_on_app_html_never_api_downloads_or_errors(tmp_path, fixtures):
    files = render(APP / "infra", FIXTURE, SAMPLE, audience=Audience.PUBLIC, formal=True, installers_210=True,
                   android_letters=True)
    base, = [line.strip().split('"')[1] for line in files["Caddyfile"].decode().splitlines()
             if line.strip().startswith("Content-Security-Policy ")]
    allowed = release_access.android_letter_policy(files["Caddyfile"])
    assert allowed.replace(" '" + release_access.ANDROID_LETTER_HASH + "'", "") == base
    documents = ("/", "/index.html")
    other = ("/privacy/", "/public/v1/config", "/app.0123456789abcdef.js")
    with gateway(tmp_path, rendered=files, responses=dict.fromkeys(documents + other, document)) as (port, _):
        for path in documents + other:
            for method in ("GET", "HEAD"):
                for mime, code in (("text/html", 200), ("text/html; charset=utf-8", 200),
                                   ("application/json", 200), ("text/html", 503)):
                    status, headers, _ = fetch(port, path, method=method,
                                                **{"Test-Type": mime, "Test-Status": str(code)})
                    assert status == code
                    actual = path in documents and mime.startswith("text/html") and code == 200
                    assert headers.get_all("Content-Security-Policy") == [allowed if actual else base]
                    indexable = path in ("/", "/privacy/") and code == 200 and mime.startswith("text/html")
                    assert headers.get_all("X-Robots-Tag") == (None if indexable else NOINDEX)


@pytest.mark.parametrize("audience", list(Audience))
def test_previous_sealed_gateway_is_recognized_only_with_its_exact_policy(fixtures, monkeypatch, audience):
    previous = policy(audience)
    previous["Caddyfile"] = b"synthetic reviewed 2.0 gateway"
    digest = sha256(previous["Caddyfile"]).hexdigest()
    monkeypatch.setattr(release_access, "GATEWAY_2_0", digest)
    with pytest.raises(ValueError, match="Unrecognized"):
        smoke_audience.identify(previous)
    seals = json.loads(previous["sealed.json"])
    seals["Caddyfile"] = digest
    previous["sealed.json"] = (json.dumps(seals, sort_keys=True) + "\n").encode()
    assert smoke_audience.identify(previous) == audience.value
    previous["Caddyfile"] += b"\n"
    seals["Caddyfile"] = sha256(previous["Caddyfile"]).hexdigest()
    previous["sealed.json"] = (json.dumps(seals, sort_keys=True) + "\n").encode()
    with pytest.raises(ValueError, match="Unrecognized"):
        smoke_audience.identify(previous)


@pytest.mark.parametrize("audience", list(Audience))
def test_image_binary_transport_is_isolated_and_respects_sealed_access(tmp_path, fixtures, audience):
    image = "/public/v2/chat/image/stream"
    check = "/public/v2/chat/image/check"
    origin = "https://" + HOST
    binary = {"Content-Type": "application/octet-stream"}
    cookie = VALID if audience is Audience.RESTRICTED else ""
    with gateway(tmp_path, rendered=policy(audience)) as (port, calls):
        calls.clear()  # gateway() checks readiness with GET /
        if audience is Audience.RESTRICTED:
            assert fetch(port, image, method="POST", Origin=origin, **binary)[0] != 200
        assert fetch(port, image, cookie, "POST", Origin="https://invalid.example", **binary)[0] == 403
        assert request(port, image, cookie, "POST")[0] == 415
        for path in (check, "/public/v1/chat/stream", "/public/v2/records/push", image + "/"):
            assert fetch(port, path, cookie, "POST", Origin=origin, **binary)[0] == 415
        assert not calls
        for status, headers, _ in (request(port, check, cookie, "POST"),
                                   fetch(port, image, cookie, "POST", Origin=origin, **binary)):
            assert status == 200 and "no-store" in headers["Cache-Control"]
            assert headers.get_all("X-Robots-Tag") == NOINDEX
        assert calls == [(check, ""), (image, "")]


@pytest.mark.parametrize("formal,installers_210", [(False, False), (True, False), (True, True)])
def test_only_public_successful_canonical_html_is_indexable(tmp_path, fixtures, formal, installers_210):
    files = render(APP / "infra", FIXTURE, SAMPLE, audience=Audience.PUBLIC, formal=formal,
                   installers_210=installers_210)
    canonical = ("/", "/privacy/")
    excluded = ("/index.html", "/privacy", "/privacy/index.html", "/Privacy/", "/%70rivacy/",
                "/privacy//", "/privacy/../", "/?x=1", "/privacy/?x=1", "/public/v1/config", "/sitemap.xml")
    with gateway(tmp_path, rendered=files, responses=dict.fromkeys(canonical + excluded, document)) as (port, calls):
        for method in ("GET", "HEAD"):
            for path in canonical:
                for mime in ("text/html", "text/html; charset=utf-8"):
                    status, headers, body = fetch(port, path, method=method, **{"Test-Type": mime})
                    assert status == 200 and headers.get_all("X-Robots-Tag") is None
                    assert body == (b"" if method == "HEAD" else b"<title>synthetic</title>")
                    assert headers["Content-Type"] == mime
                    assert headers.get_all("Cache-Control") == ["private, no-store, max-age=0"]
                    assert "Cookie" in headers.get_all("Vary")
                    no_shared_caching(headers)
                for code in (204, 206, 301, 302, 304, 307, 308, 403, 404, 500, 503):
                    status, headers, _ = fetch(port, path, method=method, **{"Test-Status": str(code)})
                    assert status == code and headers.get_all("X-Robots-Tag") == NOINDEX
                    if code in (301, 302, 307, 308):
                        assert headers["Location"] == "/privacy/"
                for mime in ("application/json", "text/htmlx", "text/plain"):
                    status, headers, _ = fetch(port, path, method=method, **{"Test-Type": mime})
                    assert status == 200 and headers.get_all("X-Robots-Tag") == NOINDEX
            for path in (*excluded, "/official/", APK, "/app.6d125ef8d8ea621e.js"):
                status, headers, _ = fetch(port, path, method=method)
                assert status == 200 and headers.get_all("X-Robots-Tag") == NOINDEX
            for path in ("/internal", "/api", "/_owner/prepare", LAST_APK):
                status, headers, _ = fetch(port, path, method=method)
                assert status == 404 and headers.get_all("X-Robots-Tag") == NOINDEX
        for path in canonical:
            status, headers, _ = request(port, path, method="POST")
            assert status == 200 and headers.get_all("X-Robots-Tag") == NOINDEX


@pytest.mark.parametrize("audience", list(Audience))
def test_restricted_and_previous_public_pages_keep_noindex(tmp_path, fixtures, audience):
    files = render(APP / "infra", FIXTURE, SAMPLE, audience=audience, formal=True,
                   legacy_public=audience is Audience.PUBLIC)
    pages = {"/": document, "/privacy/": document}
    with gateway(tmp_path, rendered=files, responses=pages) as (port, calls):
        for path in pages:
            for cookie in ("", VALID):
                for method in ("GET", "HEAD"):
                    status, headers, _ = fetch(port, path, cookie, method)
                    assert status == (503 if audience is Audience.RESTRICTED and not cookie else 200)
                    assert headers.get_all("X-Robots-Tag") == NOINDEX
                    no_shared_caching(headers)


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


def formal_policy(audience, *, installers_210=False):
    result = render(APP / "infra", FIXTURE, SAMPLE, audience=audience, formal=True,
                    installers_210=installers_210)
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


def test_installer_profile_requires_an_explicit_current_formal_release(fixtures):
    assert release_access.INSTALLERS_210 == tuple(INSTALLER_TYPES)
    for options in ({"formal": False, "installers_210": True},
                    {"formal": True, "legacy_public": True, "installers_210": True},
                    {"formal": True, "installers_210": 1},
                    {"formal": True, "installers_210": "false"}):
        with pytest.raises(ValueError, match="installer profile"):
            render(APP / "infra", FIXTURE, SAMPLE, audience=Audience.PUBLIC, **options)


def resealed(files, name, data):
    seals = json.loads(files["sealed.json"])
    seals[name] = sha256(data).hexdigest()
    return {**files, name: data, "sealed.json": (json.dumps(seals, sort_keys=True) + "\n").encode()}


@pytest.mark.parametrize("audience,old_seal", [
    (Audience.RESTRICTED, "e6a1945331d1990d4904c30a1ef4e9e48cbb2ce6b8a9f6a665a110027d229bdb"),
    (Audience.PUBLIC, "43456da360a29c7dc72bc0f3f6e946400cc54544d0392441747657b0a1e0af33"),
])
def test_installer_profile_and_genuine_rollback_seals_cannot_be_mixed(fixtures, audience, old_seal):
    # Pinned synthetic seals produced by the 2.0.0 renderer and its actual gateway.
    revision = "fc74895023d46093d51fa695264dbb482815ef33"
    old_gateway = subprocess.check_output(["git", "show", revision + ":App/infra/Caddyfile"], cwd=APP.parent)
    assert sha256(old_gateway).hexdigest() == release_access.GATEWAY_2_0
    previous = render(APP / "infra", FIXTURE, SAMPLE, audience=audience, formal=True,
                      legacy_public=audience is Audience.PUBLIC)
    rollback = resealed(previous, "Caddyfile", old_gateway)
    assert sha256(rollback["sealed.json"]).hexdigest() == old_seal
    current = formal_policy(audience, installers_210=True)
    for files in (rollback, current, rollback):
        assert smoke_audience.identify(files) == audience.value
    widened = current["access.caddy"].replace(b"-arm64.dmg", b"-arm64-adhoc.dmg")
    for mixed in (resealed(current, "Caddyfile", old_gateway), resealed(current, "access.caddy", widened)):
        with pytest.raises(ValueError, match="Unrecognized"):
            smoke_audience.identify(mixed)


@pytest.mark.parametrize("audience", list(Audience))
def test_installer_downloads_are_exact_whole_files_behind_the_selected_gate(tmp_path, formal_files, audience):
    files = formal_policy(audience, installers_210=True)
    restricted = audience is Audience.RESTRICTED
    cookies = (VALID,) if restricted else ("", STALE, VALID)
    with gateway(tmp_path, rendered=files, responses={"/": document, "/privacy/": document}) as (port, calls):
        if restricted:
            for path in ("/", "/privacy/"):
                for cookie in ("", VALID):
                    status, headers, _ = fetch(port, path, cookie)
                    assert status == (200 if cookie else 503) and headers.get_all("X-Robots-Tag") == NOINDEX
        calls.clear()
        for path, mime in INSTALLER_TYPES.items():
            dest = tmp_path / "private" / path[1:]
            dest.parent.mkdir(parents=True, exist_ok=True)
            payload = bytes(range(256)) * 8 + path.encode()
            assert fetch(port, path, cookies[0])[0] == 404
            dest.write_bytes(payload)
            if restricted:
                for cookie in ("", STALE):
                    status, headers, body = fetch(port, path, cookie, Range="bytes=0-1")
                    assert status == 503 and body == b'{"code":"site_waiting"}'
                    assert headers.get_all("X-Robots-Tag") == NOINDEX and not headers["Content-Range"]
                    no_shared_caching(headers)
            for cookie in cookies:
                for method in ("GET", "HEAD"):
                    status, headers, body = fetch(port, path, cookie, method, Range="bytes=0-1",
                                                  **{"Accept-Encoding": "gzip, zstd"})
                    assert status == 200 and body == (payload if method == "GET" else b"")
                    assert headers.get_all("Content-Type") == [mime]
                    assert headers.get_all("Content-Disposition") == [f"attachment; filename={dest.name}"]
                    assert headers.get_all("X-Robots-Tag") == NOINDEX
                    assert headers["X-Content-Type-Options"] == "nosniff"
                    assert int(headers["Content-Length"]) == len(payload) and not headers["Content-Encoding"]
                    assert headers["Accept-Ranges"] == "none" and not headers["Content-Range"]
                    no_shared_caching(headers)
                assert request(port, path, cookie, "POST")[0] == 405
            for alias in (path + "?", path + "?x=1", path + "/", path.lower(), path.replace(".", "%2E", 1),
                          path.replace("/Xiaoji", "//Xiaoji"), path.replace("/Xiaoji", "/./Xiaoji"),
                          path.replace("/Xiaoji", "%2FXiaoji"), "/other/.." + path):
                assert fetch(port, alias, cookies[0])[0] == 404
            dest.unlink()
            assert fetch(port, path, cookies[0])[0] == 404
            dest.mkdir()
            (dest / "index.html").write_bytes(b"unreviewed directory index")
            assert fetch(port, path, cookies[0])[0] == 404
        assert not calls


def test_unapproved_files_never_fall_through_to_the_application(tmp_path, formal_files):
    unlisted = (
        "/downloads/desktop/Xiaoji-2.1.0-win32-x64-unsigned.exe",
        "/downloads/desktop/Xiaoji-2.1.0-darwin-arm64-adhoc.dmg",
        "/downloads/desktop/Xiaoji-2.1.0-darwin-x64-adhoc.dmg",
        "/downloads/desktop/Xiaoji-2.1.0-darwin-x64.dmg.json",
        "/downloads/desktop/Xiaoji-2.1.0-win32-x64.exe.part",
        "/downloads/desktop/win32/x64/current.json",
        "/downloads/desktop/darwin/arm64/current.json",
        "/downloads/android/Xiaoji-2.1.0-13-unsigned.apk",
        "/downloads/android/Xiaoji-2.1.0-14.apk",
        "/downloads/android/current.json.next",
    )
    for path in unlisted:
        dest = tmp_path / "private" / path[1:]
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"unreviewed")
    with gateway(tmp_path, rendered=formal_policy(Audience.PUBLIC, installers_210=True)) as (port, calls):
        calls.clear()
        for path in (*unlisted, "/downloads/desktop", "/downloads/desktop/", "/downloads/desktop/../"):
            for cookie in ("", VALID):
                status, headers, body = fetch(port, path, cookie)
                assert status == 404 and not body and headers.get_all("X-Robots-Tag") == NOINDEX
                no_shared_caching(headers)
        assert not calls
        connector = "/downloads/snow-codex-connector.mjs"
        assert fetch(port, connector, VALID)[0] == 200
        assert calls == [(connector, "")]


@pytest.mark.parametrize("audience", list(Audience))
@pytest.mark.parametrize("installers_210", [False, True])
def test_only_two_trailer_files_allow_seeking(tmp_path, formal_files, audience, installers_210):
    files = formal_policy(audience, installers_210=installers_210)
    with gateway(tmp_path, rendered=files) as (port, calls):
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


@pytest.mark.parametrize("installers_210", [False, True])
def test_formal_manifest_swap_and_public_rollback_keep_the_old_client_working(
    tmp_path, formal_files, installers_210
):
    files = formal_policy(Audience.PUBLIC, installers_210=installers_210)
    apk = release_access.INSTALLERS_210[0]
    if installers_210:
        formal_files[apk] = b"synthetic-package-13"
        (tmp_path / "private" / apk[1:]).write_bytes(formal_files[apk])
    with gateway(tmp_path, rendered=files) as (port, calls):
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
        # Keep the previous releases available across the feed change and rollback.
        assert fetch(port, "/official/")[2] == formal_files["/official/index.html"]
        assert not calls
        for code in ((12, 13, 12) if installers_210 else (11, 12, 11)):
            if json.loads(current.read_bytes())["code"] != code:
                staged = tmp_path / "current.next"
                staged.write_bytes(json.dumps({"code": code}).encode())
                staged.replace(current)
            for cookie in ("", STALE, VALID):
                status, headers, body = fetch(port, INDEX, cookie)
                assert status == 200 and json.loads(body)["code"] == code
                no_shared_caching(headers)
                path = apk if code == 13 else f"/downloads/android/Xiaoji-2.0.0-{code}.apk"
                assert fetch(port, path, cookie)[::2] == (200, formal_files[path])
            assert fetch(port, "/")[0] == 200
            assert fetch(port, "/_owner/prepare")[0] == 404
