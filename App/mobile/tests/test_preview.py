from contextlib import contextmanager

import httpx
import pytest

from mobile.tests import preview


@contextmanager
def running(folder):
    server = preview.build(folder)
    try:
        with server.running(), httpx.Client(base_url=server.origin, trust_env=False, timeout=20) as browser:
            yield browser, server
    finally:
        server.listener.close()
        server.app.state.account_gate.accounts.engine.dispose()


def test_candidate_has_the_2_0_group_flags_and_no_external_authority(tmp_path):
    from backend.snow_app.config import GROUP_FEATURES

    flags = (preview.APP / "ops/candidate-flags/2.0.0.env").read_text(encoding="utf-8").splitlines()
    with running(tmp_path) as (browser, site):
        initial = browser.get("/public/v1/config")
        assert initial.status_code == 200
        config = initial.json()
        assert config["app_version"] == "2.1.0-internal.13"
        assert config["accounts"]["enabled"] and config["group_chat"]["enabled"]
        assert {row["provider_id"] for row in config["providers"]} == set(preview.PROVIDERS)
        assert (
            config["mobile_preview"]["instance"]
            == browser.get("/public/v1/config").json()["mobile_preview"]["instance"]
        )
        health = browser.get("/public/v1/health/live")
        assert health.json()["mobile_preview"] == {"instance": config["mobile_preview"]["instance"]}
        assert "no-store" in health.headers["cache-control"]
        for path in (
            "/",
            "/app.js",
            "/ui/line.js",
            "/ui/voices.js",
            "/modules/proactive-clock.mjs",
            "/sky.css",
        ):
            resource = browser.get(path)
            assert resource.status_code == 200 and resource.headers["cache-control"] == "no-store"
        assert not config.get("voice") and "voice_credit" not in config
        assert config["mobile_preview"]["tones"] and config["mobile_preview"]["activities"]
        assert config["voice_draw"]["local_test"] and len(config["voice_draw"]["characters"]) == 3
        assert not any("/voice-pay/" in getattr(route, "path", "") for route in site.app.routes)
        assert len(browser.get("/public/v1/characters").json()["characters"]) == 22
        for key in GROUP_FEATURES:
            assert config["group_chat"]["features"][key] == (f"PUBLIC_GROUP_{key.upper()}_V1=true" in flags)
        assert "connect-src 'self'" in initial.headers["Content-Security-Policy"]
        # The application's own trusted-host middleware runs before our lab middleware.
        assert browser.get("/public/v1/config", headers={"Host": "other.invalid"}).status_code == 400
        for headers in [{"Origin": "https://other.invalid"}, {"Sec-Fetch-Site": "cross-site"}]:
            assert browser.get("/public/v1/config", headers=headers).status_code == 403
        assert (
            browser.post("/public/v1/byok/session", json={"api_key": "not-a-lab-sample"}).status_code == 403
        )
        assert site.count("chat") == 0 and site.count("group") == 0


def test_all_local_preview_lines_use_only_the_fixture(tmp_path):
    from uuid import uuid4

    from tests.browser.site import KEY

    with running(tmp_path) as (browser, site):
        browser.headers["Origin"] = site.origin
        browser.get("/public/v1/config")
        for name in preview.PROVIDERS:
            payload = dict(
                api_key=KEY,
                provider=name,
                retention="tab",
                accepted_transit_notice=True,
                accepted_cost_notice=True,
                accepted_local_history_notice=True,
                turnstile_token="",
            )
            if name == "relay":
                assert browser.post("/public/v1/byok/session", json=payload).status_code == 422
                payload["base_url"] = preview.RELAY
            issued = browser.post("/public/v1/byok/session", json=payload)
            assert issued.status_code == 200, (name, issued.status_code)
            models = browser.post(
                "/public/v1/byok/models",
                json=dict(provider=name, credential=issued.json()["credential"], request_id=str(uuid4())),
            )
            assert models.status_code == 200, (name, models.status_code)
            assert models.json()["default_model"]
        assert not site.spent


def test_mock_provider_cannot_contact_a_real_service():
    for operation in ("socket.getaddrinfo", "socket.sendto", "socket.connect", "socket.gethostbyname"):
        with pytest.raises(PermissionError):
            preview.offline(operation, (None, ("example.invalid", 443)))


def test_unpinned_assets_are_rejected(tmp_path):
    (tmp_path / "manifest.json").write_text("{}", encoding="utf8")
    with pytest.raises(ValueError):
        preview.media_settings(scenes=tmp_path)
    with pytest.raises(ValueError):
        preview.media_settings(spine=tmp_path)
