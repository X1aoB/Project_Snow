"""Exercise the sealed policy, including the gate before every reviewed static path."""
from contextlib import closing
from hashlib import sha256
from http.client import HTTPConnection

from ops import owner_access
from tests.test_owner_deployment import APP, FIXTURE, HOST, SAMPLE, gateway, request


WEB = ("index.html", "main.css", "main.js", "access.css", "access.js", "media/xiaoji.png",
       "media/mia.webp", "media/summit.webp", *(f"media/screens/{name}.webp" for name in
       ("web-home", "web-map", "web-scenery", "web-poll", "android-home", "android-wardrobe", "android-activities")))
SITE = (*WEB, "stage.js", "stage.css", *(f"media/screens/{name}.webp" for name in
        ("android-chat", "android-group", "web-face", "web-gathering", "web-journal")),
        "media/stage/controller.mjs", "media/stage/spine-webgl-3.8.95.mjs",
        *(f"media/stage/{name}.{ext}" for name in ("mia", "fenny", "tess") for ext in ("webp", "json")))
ANDROID = ("/downloads/android/current.json", "/downloads/android/Xiaoji-2.0.0-9.apk",
           "/downloads/android/Xiaoji-2.0.0-10.apk")
MIME = {"html": "text/html", "css": "text/css", "js": "text/javascript", "mjs": "text/javascript",
        "webp": "image/webp", "png": "image/png", "json": "application/json",
        "apk": "application/vnd.android.package-archive"}
SITE_CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; worker-src 'none'")


def test_authorized_exact_files_only_and_no_upstream_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(owner_access, "STICKER_DIGEST", sha256(FIXTURE).hexdigest())
    assert len(set(WEB)) == 15 and len(set(SITE)) == 30
    paths = ["/official/" + file for file in SITE] + list(ANDROID)
    extra = ("/official/other.js", "/official/media/secret.png", "/downloads/android/Xiaoji-2.0.0-11.apk",
             "/downloads/android/Xiaoji-2.0.0-010.apk", "/downloads/android/Xiaoji-2.0.0-10.apk.bak",
             "/downloads/android/release.json", "/downloads/android/current.json.bak",
             "/downloads/android/Xiaoji-2.0.0-8.apk", "/official/media/stage/other.json",
             "/official/media/stage/controller.js", "/official/media/screens/web-other.webp",
             "/official/site.sha256", "/official/mount.json", "/official/media/stage/mia.json.bak")
    for uri in [*paths, *extra]:
        file = tmp_path / "private" / uri[1:]
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(("private:" + uri).encode())
    owner = "__Host-snow-owner=" + SAMPLE
    with gateway(tmp_path) as (port, calls):
        for uri in ["/official/", *paths]:
            canonical = uri + "index.html" if uri.endswith("/") else uri
            for cookie in ("", "other=" + owner, "__Host-snow-owner=" + "0" * 64):
                status, headers, body = request(port, uri, cookie)
                assert status == 503 and b"private:" not in body and "no-store" in headers["Cache-Control"]
                assert not headers["Location"] and not headers["Set-Cookie"]
                if uri.startswith("/official/"):
                    policy = headers["Content-Security-Policy"]
                    assert "sha256-" in policy and "script-src" not in policy
                else:
                    assert body == b'{"code":"site_waiting"}'
            assert request(port, uri, method="HEAD")[::2] == (503, b"")
            status, headers, body = request(port, uri, owner)
            assert status == 200 and body == ("private:" + canonical).encode()
            assert headers["Content-Type"].split(";")[0] == MIME[canonical.split(".")[-1]]
            assert not headers["Location"] and not headers["Set-Cookie"]
            assert headers.get_all("Cache-Control") == ["private, no-store, max-age=0"]
            assert headers["Cloudflare-CDN-Cache-Control"] == headers["CDN-Cache-Control"] == "no-store"
            assert headers["X-Content-Type-Options"] == "nosniff"
            assert headers["Referrer-Policy"] == "no-referrer"
            assert not headers["X-Snow-Preview"]
            if uri.startswith("/official/"):
                assert headers.get_all("Content-Security-Policy") == [SITE_CSP]
                if canonical.endswith((".js", ".mjs", ".json", ".css", ".html")):
                    assert headers.get_content_charset() == "utf-8"
            else:
                assert "style-src-attr 'unsafe-inline'" in headers["Content-Security-Policy"]
            if canonical.endswith(".apk"):
                assert "attachment" in headers["Content-Disposition"]
            status, head, body = request(port, uri, owner, method="HEAD")
            assert status == 200 and not body and head["Content-Type"] == headers["Content-Type"]
            assert head["Cache-Control"] == headers["Cache-Control"]
            assert request(port, uri, owner, method="POST")[0] == 405
            for suffix in ("?", "?v=1", ".bak"):
                status, denied, data = request(port, uri + suffix, owner)
                assert status == 404 and not denied["Location"] and b"private:" not in data
                assert "no-store" in denied["Cache-Control"]
        for uri in (*extra, "/official", "/official/media/", "/downloads/android/", "/downloads/android",
                    "/downloads/android/current.json/", "/official/MAIN.js", "/official/media/stage/",
                    "/official/./main.js", "/official//main.js", "/official/../", "/x/../official/main.js",
                    "/official/main%2Ejs", "/%6Ffficial/main.js", "/official%2Fmain.js", "/official/index.html/",
                    "/downloads/android//current.json", "/downloads/android/../", "/downloads/android/%63urrent.json",
                    "/downloads/android/Xiaoji-2.0.0-9.apk/", "/downloads/android/./Xiaoji-2.0.0-9.apk",
                    "/downloads/android/Xiaoji-2.0.0-10.apk/", "/downloads/android/./Xiaoji-2.0.0-10.apk",
                    "/downloads/android/Xiaoji-2.0.0-%310.apk"):
            status, headers, body = request(port, uri, owner)
            assert status == 404 and not headers["Location"] and b"private:" not in body
            assert "no-store" in headers["Cache-Control"]
        (tmp_path / "private/downloads/android/current.json").unlink()
        assert request(port, "/downloads/android/current.json", owner)[0] == 404
        (tmp_path / "private/official/stage.js").unlink()
        assert request(port, "/official/stage.js", owner)[0] == 404
        assert not calls
        for uri in ("/", "/official-news", "/downloads/android-help"):
            status, headers, _ = request(port, uri, owner)
            assert status == 200 and "style-src-attr 'unsafe-inline'" in headers["Content-Security-Policy"]
            assert calls[-1] == (uri, "")


def test_rendered_private_policy_never_includes_local_preview_authorization(tmp_path, monkeypatch):
    monkeypatch.setattr(owner_access, "STICKER_DIGEST", sha256(FIXTURE).hexdigest())
    rendered = owner_access.render(APP / "infra", FIXTURE, SAMPLE)
    for name in ("Caddyfile", "access.caddy"):
        assert b"x-snow-preview" not in rendered[name].lower()
    headers = {"Host": HOST, "X-Snow-Preview-Access": SAMPLE, "X-Snow-Preview-Upstream": SAMPLE}
    with gateway(tmp_path) as (port, calls):
        for uri in ("/", "/official/", "/official/media/stage/controller.mjs", *ANDROID):
            with closing(HTTPConnection("localhost", port, timeout=3)) as client:
                client.request("GET", uri, headers=headers)
                response = client.getresponse()
                assert response.status == 503 and not response.getheader("Set-Cookie")
                assert not response.getheader("Location") and "no-store" in response.getheader("Cache-Control")
                response.read()
        assert not calls


def test_private_files_stay_uncacheable_during_staging_and_withdrawal(tmp_path, monkeypatch):
    monkeypatch.setattr(owner_access, "STICKER_DIGEST", sha256(FIXTURE).hexdigest())
    owner = "__Host-snow-owner=" + SAMPLE
    paths = ("/official/", *("/official/" + name for name in SITE), *ANDROID)
    files = {tmp_path / "private" / uri[1:] for uri in paths[1:]}

    def private_headers(headers):
        assert headers.get_all("Cache-Control") == ["private, no-store, max-age=0"]
        assert headers["CDN-Cache-Control"] == headers["Cloudflare-CDN-Cache-Control"] == "no-store"
        assert "Cookie" in headers.get_all("Vary", [])
        assert not headers["Location"] and not headers["Set-Cookie"]

    def check_missing():
        for uri in paths:
            for method in ("GET", "HEAD"):
                status, headers, body = request(port, uri, owner, method=method)
                assert (status, body) == (404, b"")
                private_headers(headers)
                status, headers, _ = request(port, uri, method=method)
                assert status == 503
                private_headers(headers)
        assert not calls

    with gateway(tmp_path) as (port, calls):
        check_missing()
        for file in files:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"reviewed")
        with closing(HTTPConnection("localhost", port, timeout=3)) as client:
            for uri in ANDROID:
                client.request("GET", uri, headers={"Host": HOST, "Range": "bytes=0-2"})
                denied = client.getresponse()
                assert denied.status == 503 and denied.read() == b'{"code":"site_waiting"}'
                assert denied.getheader("Content-Range") is None
                private_headers(denied.headers)
            for uri in paths:
                for method in ("GET", "HEAD"):
                    status, headers, body = request(port, uri, owner, method=method)
                    assert status == 200 and body == (b"reviewed" if method == "GET" else b"")
                    assert headers.get_all("Accept-Ranges") == ["none"] and not headers["Content-Range"]
                    private_headers(headers)
                assert headers["ETag"]
                ranged = {"Host": HOST, "Cookie": owner, "Range": "bytes=0-2"}
                for method, extra in (("GET", {}), ("GET", {"If-Range": headers["ETag"]}), ("HEAD", {})):
                    client.request(method, uri, headers={**ranged, **extra})
                    response = client.getresponse()
                    assert response.status == 200
                    assert response.read() == (b"reviewed" if method == "GET" else b"")
                    assert response.getheader("Content-Length") == "8"
                    assert response.getheader("Content-Range") is None
                    assert response.headers.get_all("Accept-Ranges") == ["none"]
                    assert response.getheader("Content-Security-Policy") == headers["Content-Security-Policy"]
                    private_headers(response.headers)
        for file in files:
            file.unlink()
        check_missing()
        # An unexpected directory at the exact file path must not expose its own index.
        for file in files:
            file.mkdir()
            (file / "index.html").write_bytes(b"not a reviewed file")
        check_missing()


def test_range_headers_still_reach_an_unrelated_upstream_download(tmp_path, monkeypatch):
    monkeypatch.setattr(owner_access, "STICKER_DIGEST", sha256(FIXTURE).hexdigest())
    observed = []

    def download(handler):
        observed.append((handler.headers.get("Range"), handler.headers.get("If-Range")))
        handler.send_response(206)
        handler.send_header("Accept-Ranges", "bytes")
        handler.send_header("Content-Range", "bytes 0-2/8")
        handler.send_header("Content-Length", "3")
        handler.end_headers()
        handler.wfile.write(b"rev")

    # The existing synthetic upstream only dispatches test callbacks under /_owner/.
    with gateway(tmp_path, handoff=download) as (port, calls):
        with closing(HTTPConnection("localhost", port, timeout=3)) as client:
            headers = {"Host": HOST, "Range": "bytes=0-2", "If-Range": '"other"'}
            client.request("GET", "/downloads/android/current.json", headers=headers)
            denied = client.getresponse()
            assert denied.status == 503 and b"site_waiting" in denied.read() and not calls
            headers["Cookie"] = "__Host-snow-owner=" + SAMPLE
            client.request("GET", "/_owner/test-download", headers=headers)
            response = client.getresponse()
            assert response.status == 206 and response.read() == b"rev"
            assert response.headers.get_all("Accept-Ranges") == ["bytes"]
            assert response.getheader("Content-Range") == "bytes 0-2/8"
            assert observed == [("bytes=0-2", '"other"')]
