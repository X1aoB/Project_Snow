"""Compare the exact release policies with the same read-only public probes."""
import json
from email.message import Message
from hashlib import sha256

import pytest

from ops import owner_access, release_access
from scripts import check_public_indexing as probe
from tests.test_owner_deployment import APP, FIXTURE, SAMPLE, gateway

SITE = APP / "public_frontend"


def serve(handler):
    path = handler.path
    handler.send_response(308 if path == "/privacy" else 200)
    if path == "/privacy":
        handler.send_header("Location", "/privacy/")
    media = {"/sitemap.xml": "application/xml", "/robots.txt": "text/plain"}.get(path, "text/html")
    handler.send_header("Content-Type", media + "; charset=utf-8")
    handler.end_headers()
    if handler.command == "GET" and path != "/privacy":
        file = SITE / path.lstrip("/")
        handler.wfile.write((file / "index.html" if file.is_dir() else file).read_bytes())


@pytest.mark.parametrize("legacy,installers_210", [(True, False), (False, False), (False, True)])
def test_two_canonical_documents_on_a_real_formal_gateway(tmp_path, monkeypatch, legacy, installers_210):
    monkeypatch.setattr(owner_access, "STICKER_DIGEST", sha256(FIXTURE).hexdigest())
    private = tmp_path / "private" / "official"
    private.mkdir(parents=True)
    (private / "index.html").write_bytes(b"synthetic")
    config = release_access.render(APP / "infra", FIXTURE, SAMPLE, formal=True, installers_210=installers_210,
                                   audience=release_access.Audience.PUBLIC, legacy_public=legacy)
    responses = dict.fromkeys((*probe.DOCUMENTS, "/privacy", "/robots.txt", "/sitemap.xml"), serve)
    with gateway(tmp_path, rendered=config, responses=responses) as (port, calls):
        result = probe.check(port)
        assert all(not cookie for _, cookie in calls)
    assert result["scope"] == "loopback-public"
    rows = result["checks"]
    assert [(row["method"], row["path"]) for row in rows] == list(probe.TARGETS)
    failed = [(r["path"], r["method"], r["failures"]) for r in rows if r["failures"]]
    assert failed == ([(p, m, ["unexpected_x_robots_tag"]) for p in probe.DOCUMENTS
                       for m in ("GET", "HEAD")] if legacy else [])
    assert result["http_pass"] is (not legacy)


def html(extra=b"", header=None, path="/", verb="GET"):
    headers = Message()
    headers["Content-Type"] = "text/html; charset=utf-8"
    headers["Cache-Control"] = "private, no-store, max-age=0"
    if header:
        headers["X-Robots-Tag"] = "index"
        headers["X-Robots-Tag"] = header
    return probe.inspect(verb, path, 200, headers, (SITE / "index.html").read_bytes() + extra)


def test_header_meta_and_canonical_are_independent_and_not_logged():
    assert html()["failures"] == []
    result = html(header="Googlebot: NOINDEX, synthetic-leak")
    assert result["failures"] == ["unexpected_x_robots_tag"] and result["noindex"]
    assert result["canonical_matches"] and result["meta_index_follow"]
    assert "synthetic-leak" not in json.dumps(result)
    assert html(header="none", verb="HEAD")["noindex"]
    assert html(extra=b'<meta name="GoOgLeBot" content="noindex">')["failures"] == ["meta"]
    assert html(extra=b'<link rel="canonical" href="synthetic">')["failures"] == ["canonical"]
    assert html(path="/privacy/")["failures"] == ["canonical"]


def test_alias_can_never_succeed_as_a_homepage_and_json_must_stay_noindex():
    headers = Message()
    headers["Content-Type"] = "application/json"
    headers["Location"] = "https://example.invalid/"
    result = probe.inspect("GET", "/privacy", 200, headers, b"")
    assert set(result["failures"]) == {"status", "privacy_redirect", "missing_noindex"}
    assert "example.invalid" not in json.dumps(result)
    assert probe.inspect("GET", probe.RESOURCES[0], 200, headers, b"")["failures"] == ["missing_noindex"]
    headers["X-Robots-Tag"] = "googlebot: index"
    assert probe.inspect("GET", probe.RESOURCES[0], 200, headers, b"")["failures"]
    headers["X-Robots-Tag"] = "OtherBot: noindex"
    assert probe.inspect("GET", probe.RESOURCES[0], 200, headers, b"")["failures"]
    headers["X-Robots-Tag"] = "noindex"
    assert not probe.inspect("GET", probe.RESOURCES[0], 200, headers, b"")["failures"]


def test_sitemap_and_managed_crawler_prefix_cannot_widen_scope():
    sitemap = (SITE / "sitemap.xml").read_bytes()
    assert probe.sitemap_ok(sitemap)
    assert not probe.sitemap_ok(sitemap.replace(b"/privacy/", b"/official/"))
    assert not probe.sitemap_ok(sitemap.replace(b"/privacy/", b"/"))
    assert not probe.sitemap_ok(b'<!DOCTYPE root SYSTEM "https://example.invalid/a"><root/>')
    assert not probe.sitemap_ok(b"<bad>")
    robots = (SITE / "robots.txt").read_bytes()
    assert probe.robots_ok(b"User-agent: *\nAllow: /\nUser-agent: OtherBot\nDisallow: /\n" + robots)
    assert not probe.robots_ok(robots + b"\nUser-agent: Googlebot\nDisallow: /\n")
    assert not probe.robots_ok(robots + b"\nDisallow: /privacy/\n")
    assert not probe.robots_ok(robots.replace(b"config$", b"config"))


def test_no_credentials_arbitrary_paths_or_network_details(monkeypatch):
    with pytest.raises(ValueError):
        probe.read("POST", "/", 1234)
    with pytest.raises(ValueError):
        probe.read("GET", "/public/v2/records", 1234)

    def failed(*args):
        raise OSError("synthetic-untrusted-response")

    monkeypatch.setattr(probe, "read", failed)
    result = probe.check(None)
    assert not result["http_pass"] and "synthetic-untrusted" not in json.dumps(result)
    assert all(r["failures"] == ["response_unverified"] for r in result["checks"])
