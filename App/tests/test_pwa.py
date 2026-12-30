"""Web-app transport checks. Everything below uses a synthetic, in-process app."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import shutil
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from backend.snow_app import pwa
from backend.snow_app.frontend_identity import FrontendIdentity
from backend.snow_app.public_main import create_app
from backend.snow_app.public_store import PublicStore
from scripts.check_pwa_candidate import inspect_inputs
from tests.test_public_api import _settings

APP = Path(__file__).resolve().parents[1]
BRAND = APP / "frontend/shared/brand"
SOURCE = pwa.WorkerSource.load(APP / "tests/fixtures")


def app_for(version="2.1.0"):
    service = SimpleNamespace(
        media=SimpleNamespace(verify=lambda **_kwargs: {}),
        stickers=SimpleNamespace(verify=lambda **_kwargs: {}),
        analyst_avatar=lambda: None, movement_catalog=lambda: [],
        mvp=SimpleNamespace(_model_http_client=SimpleNamespace(close=lambda: None)),
        provider_client=object(), close=lambda: None,
    )
    return create_app(replace(_settings(), app_version=version), SimpleNamespace(), PublicStore(""), service)


@pytest.fixture(scope="module")
def client():
    with TestClient(app_for()) as instance:
        yield instance


def test_manifest_matches_standalone_launch_and_opaque_icons(client):
    result = client.get(pwa.MANIFEST)
    assert result.status_code == 200
    assert result.headers["content-type"].startswith("application/manifest+json")
    data = result.json()
    assert data["id"] == data["start_url"] == data["scope"] == "/"
    assert data["name"] == data["short_name"] == "小吉终端"
    assert data["display"] == "standalone"
    assert data["lang"] == "zh-CN"
    assert [icon["sizes"] for icon in data["icons"]] == ["180x180", "192x192", "512x512"]
    for entry in data["icons"]:
        src = entry["src"]
        assert src in pwa.ICON_PATHS and entry["purpose"] == "any"
        response = client.get(src)
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/png"
        with Image.open(io.BytesIO(response.content)) as icon:
            icon.load()
            assert icon.mode == "RGB" and icon.format == "PNG"
            assert icon.size == (pwa.ICON_PATHS[src],) * 2
            assert not set(icon.info).intersection({"exif", "icc_profile", "comment"})
        assert result.headers["x-snow-web-release"] == response.headers["x-snow-web-release"]


@pytest.mark.parametrize("path", [pwa.MANIFEST, *pwa.ICON_PATHS, pwa.VERSION, pwa.WORKER])
def test_no_user_data_or_browser_cache_even_on_missing_worker(client, path):
    ordinary = client.get(path)
    other = client.get(path + "?unused=qa-private-fixture",
                       headers={"cookie": "unrelated=qa-private-fixture"})
    assert ordinary.content == other.content
    assert ordinary.status_code == other.status_code
    assert b"qa-private-fixture" not in other.content
    head = client.head(path)
    assert head.status_code == ordinary.status_code
    assert not head.content and int(head.headers["content-length"]) == len(ordinary.content)
    for resp in (ordinary, other, head):
        assert not resp.headers.get("set-cookie")
        assert resp.headers["cache-control"] == "no-store"
        assert resp.headers["permissions-policy"] == pwa.PERMISSIONS
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert resp.headers["x-robots-tag"] == "noindex"
        assert resp.headers["cross-origin-resource-policy"] == "same-origin"


def test_legacy_release_does_not_offer_an_unverified_worker():
    with TestClient(app_for("2.0.0")) as old:
        assert not hasattr(old.app.state, "web_bundle")
        assert old.get(pwa.WORKER).status_code == 404
        assert old.get(pwa.MANIFEST).status_code == 404
        assert old.get("/").headers["permissions-policy"] == pwa.PERMISSIONS


def test_existing_entry_documents_stay_indexable_and_unprivileged(client):
    for path in ("/", "/index.html", "/privacy/"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["permissions-policy"] == "camera=(), microphone=(), geolocation=()"
        assert "noindex" not in response.headers.get("x-robots-tag", "")
    assert client.get("/privacy", follow_redirects=False).status_code == 308
    for path in ("/app.js", "/modules/first-screen.mjs", "/sky.css"):
        result = client.get(path)
        assert result.status_code == 200 and result.headers["cache-control"] == "no-store"


def test_pwa_endpoints_never_serve_sources_or_test_hooks(client):
    for path in ("/pwa/worker.js.in", "/pwa/offline.html.in", "/pwa/icon-64.png",
                 "/pwa/icon-512.png/other", "/__pwa__/probe.js"):
        assert client.get(path).status_code == 404
    assert client.post("/__pwa__/demo").status_code >= 400


@pytest.mark.parametrize("path", [
    "/public/v1/build-info", "/public/v1/config", "/public/v1/byok/verification", "/public/v2/account",
    "/public/v2/letters", "/public/v2/chat/image/stream", "/public/v2/records", "/public/v2/heim",
    "/public/v2/world", "/public/v2/world/owner/entries", "/public/v2/world/owner/cleanup",
    "/public/v2/account/review-unlock", "/public/v1/chat/stream", "/public/v2/groups", "/api/unsupported",
])
def test_dynamic_requests_and_early_denials_never_cache(client, path):
    for result in (client.get(path), client.post(path, headers={"origin": "https://denied.example"})):
        assert result.headers["cache-control"] == "no-store"
        assert result.headers["permissions-policy"] == pwa.PERMISSIONS


def test_new_build_same_app_version_must_have_a_new_worker(tmp_path):
    identity = FrontendIdentity("current", "2.1.0", "a" * 64)
    base = pwa.WebBundle.build(tmp_path, BRAND, identity, SOURCE)
    again = pwa.WebBundle.build(tmp_path, BRAND, identity, SOURCE)
    assert base == again
    newer = replace(identity, bundle_sha256="b" * 64)
    assert base.release != pwa.WebBundle.build(tmp_path, BRAND, newer, SOURCE).release
    changed = replace(SOURCE, offline=SOURCE.offline.replace("当前离线", "暂时离线"))
    assert base.release != pwa.WebBundle.build(tmp_path, BRAND, identity, changed).release
    local = pwa.WebBundle.build(tmp_path, BRAND, None, SOURCE)
    (tmp_path / "index.html").write_text("<html></html>", "utf-8")
    assert local.release != pwa.WebBundle.build(tmp_path, BRAND, None, SOURCE).release


def _mini(frontend):
    app = FastAPI()
    pwa.install(app, frontend, BRAND, None)
    app.add_middleware(pwa.WebResponsePolicy)
    return TestClient(app)


def test_incomplete_worker_never_falls_back_to_fixtures(tmp_path):
    with _mini(tmp_path) as blank:
        assert blank.get(pwa.VERSION).json()["worker_ready"] is False
        assert blank.get(pwa.WORKER).status_code == 404
    directory = tmp_path / "pwa"
    directory.mkdir()
    (directory / "worker.js.in").write_text(SOURCE.script, "utf-8")
    with _mini(tmp_path) as half:
        assert half.get(pwa.WORKER).status_code == 503
        (directory / "offline.html.in").write_text(SOURCE.offline, "utf-8")
        assert half.get(pwa.WORKER).status_code == 503
    with _mini(tmp_path) as ready:
        version = ready.get(pwa.VERSION).json()
        assert version["worker_ready"] is True and re.fullmatch("[a-f0-9]{64}", version["release"])
        script = ready.get(pwa.WORKER)
        assert script.status_code == 200 and script.headers["service-worker-allowed"] == "/"
        assert script.headers["content-type"].startswith("text/javascript")
        assert script.headers["content-security-policy"] == pwa.WORKER_CSP
        assert version["release"] in script.text and "__SNOW_" not in script.text
        assert ready.head(pwa.WORKER).headers["content-length"] == str(len(script.content))
        assert "importScripts(" not in script.text and "caches." not in script.text
        offline = json.loads(re.search(r"^const OFFLINE = (.+);$", script.text, re.M)[1])
        css = re.search(r"<style>(.*?)</style>", offline, re.S)[1]
        expected = base64.b64encode(hashlib.sha256(css.encode()).digest()).decode()
        assert f"sha256-{expected}" in script.text and "data:image/png;base64," in offline


@pytest.mark.parametrize("fragment", [
    "<script></script>", "<iframe>", "<form>", "<link>", "<style>body{}</style>", "<object>",
])
def test_reject_unsafe_or_multi_style_fallback(fragment):
    with pytest.raises(ValueError):
        replace(SOURCE, offline=SOURCE.offline + fragment).render("candidate", b"")


def test_worker_contract_substitutes_each_placeholder_exactly_once():
    missing_offline = SOURCE.script.replace('"__SNOW_OFFLINE__"', "null")
    for script in ("", SOURCE.script + '"__SNOW_RELEASE__"', missing_offline):
        with pytest.raises(ValueError):
            replace(SOURCE, script=script).render("candidate", b"")


@pytest.mark.parametrize("before,after", [
    ('href="/"', 'href="https://invalid.example"'),
    ('href="/"', 'href="/" ping="/public/"'),
    ("<title>", '<meta http-equiv="refresh" content="1"><title>'),
    ("<main>", '<main onload="void(0)">'),
    ("<style>", "<style>@import '/unavailable.css';"),
    ('src="__SNOW_ICON_URL__"', 'src="https://invalid.example/icon"'),
    ('href="/"', 'href="/" href="/privacy/"'),
    ('href="/"', ""),
])
def test_recovery_only_navigates_home(before, after):
    with pytest.raises(ValueError):
        replace(SOURCE, offline=SOURCE.offline.replace(before, after)).render("candidate", b"")


def test_last_resort_error_cannot_cache_private_responses():
    app = app_for()
    app.state.chat_service.analyst_avatar = lambda: 1 / 0
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/public/v1/config")
        assert response.status_code == 503
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["permissions-policy"] == pwa.PERMISSIONS
        assert "division" not in response.text


def test_preflight_reads_real_files_and_rejects_preview_only_integration(tmp_path):
    frontend = tmp_path / "public_frontend"
    folder = frontend / "pwa"
    folder.mkdir(parents=True)
    brand = tmp_path / "frontend/shared/brand"
    brand.mkdir(parents=True)
    shutil.copyfile(BRAND / "xiaoji-icon.png", brand / "xiaoji-icon.png")
    head = """<html><head>
    <meta name="viewport" content="width=device-width,viewport-fit=cover">
    <meta name="apple-mobile-web-app-capable" content="yes">
    <link rel="manifest" href="/manifest.webmanifest">
    <link rel="apple-touch-icon" href="/pwa/icon-180.png"></head></html>"""
    index = frontend / "index.html"
    index.write_text(head, "utf-8")
    assert inspect_inputs(tmp_path)["pending"] == ["worker_ready"]
    (folder / "worker.js.in").write_text(SOURCE.script, "utf-8")
    (folder / "offline.html.in").write_text(SOURCE.offline, "utf-8")
    assert inspect_inputs(tmp_path)["preflight_passed"]
    index.write_text(head + "<!-- __snowPwaProbe -->", "utf-8")
    assert inspect_inputs(tmp_path)["pending"] == ["no_preview_hooks"]
