"""Run the sealed gateway with only synthetic HTTP responses on loopback."""
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient

from backend.snow_app import pwa
from ops import owner_access
from ops.release_access import Audience
from tests.test_owner_deployment import FIXTURE, gateway
from tests.test_pwa import APP, BRAND, SOURCE, app_for
from tests.test_release_access import NOINDEX, fetch, policy


def reproduce(response):
    def send(handler):
        handler.send_response(response.status_code)
        for name, value in response.headers.items():
            if name.lower() not in {"connection", "content-length", "transfer-encoding"}:
                handler.send_header(name, value)
        handler.send_header("Content-Length", str(len(response.content)))
        handler.end_headers()
        if handler.command != "HEAD":
            handler.wfile.write(response.content)

    return send


@pytest.mark.parametrize("audience", [Audience.PUBLIC, Audience.RESTRICTED])
def test_pwa_metadata_never_overrides_access_or_indexing(tmp_path, monkeypatch, audience):
    """The live Caddy binary reads an isolated copy of the release profile."""
    monkeypatch.setattr(owner_access, "STICKER_DIGEST", sha256(FIXTURE).hexdigest())
    app = app_for()
    bundle = pwa.WebBundle.build(APP / "public_frontend", BRAND, None, SOURCE)
    app.state.web_bundle = lambda: bundle
    assets = [pwa.MANIFEST, pwa.WORKER, pwa.VERSION, *pwa.ICON_PATHS]
    paths = ["/", "/privacy/", "/public/v1/config", *assets]
    with TestClient(app) as client:
        originals = {path: client.get(path) for path in paths}
    responses = {path: reproduce(response) for path, response in originals.items()}
    with gateway(tmp_path, rendered=policy(audience), responses=responses) as (port, calls):
        for path in paths:
            for method in ("GET", "HEAD"):
                status, headers, body = fetch(port, path, method=method)
                assert all("no-store" in headers[key] for key in (
                    "Cache-Control", "CDN-Cache-Control", "Cloudflare-CDN-Cache-Control"))
                assert not headers.get("Set-Cookie")
                if audience is Audience.RESTRICTED:
                    assert status == 503 and headers.get_all("X-Robots-Tag") == NOINDEX
                    assert headers.get("Service-Worker-Allowed") is None
                    assert body != bundle.worker
                    continue
                assert status == 200
                assert headers.get_all("X-Robots-Tag") == (None if path in {"/", "/privacy/"} else NOINDEX)
                assert headers["Content-Type"] == originals[path].headers["content-type"]
                assert body == (originals[path].content if method == "GET" else b"")
                assert set(headers.get_all("Permissions-Policy")) == {pwa.PERMISSIONS}
                if path == pwa.WORKER:
                    assert headers["Service-Worker-Allowed"] == "/"
                    assert pwa.WORKER_CSP in headers.get_all("Content-Security-Policy")
                if path == "/":
                    assert "default-src 'self'" in headers["Content-Security-Policy"]
        if audience is Audience.RESTRICTED:
            assert not calls
