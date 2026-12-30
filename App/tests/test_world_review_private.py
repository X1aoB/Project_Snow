"""The optional reviewer process can neither manage accounts nor open the feedback console."""
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from backend.snow_app.world_circle import ADMIN_PREFIX, private
from tests.test_accounts_store import OLD_KEY, engine  # noqa: F401
from tests.test_public_api import _settings

APP = Path(__file__).resolve().parents[1]


def settings(**changes):
    base = replace(_settings(), database_url="postgresql+psycopg://project_snow_api:synthetic@postgres/app",
                   accounts_v1=True, account_keys=OLD_KEY, world_circle_v1=True,
                   world_review_v1=True, allow_insecure_dev=False, admin_token="")
    return replace(base, **changes)


@pytest.mark.parametrize("changes", [
    {"accounts_v1": False}, {"account_keys": {}}, {"admin_token": "synthetic"},
    {"world_circle_v1": False}, {"world_review_v1": False}, {"allow_insecure_dev": True},
    {"database_url": "sqlite:///:memory:"},
    {"database_url": "postgresql+psycopg://owner:synthetic@postgres/app"},
    {"database_url": "postgresql+psycopg://project_snow_api:synthetic@postgres/app?options=ignored"},
])
def test_configuration_denies_owner_feedback_credential_and_missing_flags(changes, monkeypatch):
    monkeypatch.setattr(private.PublicSettings, "from_environment", lambda: settings(**changes))
    monkeypatch.setattr(private, "create_engine", lambda *a, **k: pytest.fail("no database calls"))
    with pytest.raises(RuntimeError, match="Private moderation") as raised:
        private.create()
    assert "synthetic" not in str(raised.value)


def test_scoped_process_has_no_other_routes_and_does_not_log_database_errors(engine, monkeypatch):  # noqa: F811
    monkeypatch.setattr(private.PublicSettings, "from_environment", settings)

    def database(url, **opts):
        assert url.username == "project_snow_api" and opts["hide_parameters"]
        return engine

    monkeypatch.setattr(private, "create_engine", database)
    attempts = []

    def verify(db):
        assert db is engine
        attempts.append(True)
        if len(attempts) == 1:
            raise OperationalError("sensitive detail", {}, ValueError("unavailable"))

    monkeypatch.setattr(private, "_verify_role", verify)
    with pytest.raises(RuntimeError, match="Private moderation") as raised:
        with TestClient(private.create()):
            pytest.fail("must check actual database permissions before serving")
    assert "sensitive detail" not in str(raised.value)
    with TestClient(private.create(), base_url="http://localhost:19100") as client:
        for path in ("/admin/v1/feedback", "/openapi.json", "/docs", "/public/v2/account"):
            assert client.get(path).status_code == 404
        shell = client.get(ADMIN_PREFIX + "/console")
        assert shell.status_code == 200 and 'data-entry="pair"' in shell.text
        assert (
            client.post(ADMIN_PREFIX + "/cases", headers={"Authorization": "Bearer synthetic"}).status_code
            == 403
        )
    assert len(attempts) == 2


def test_overlay_disabled_separately_from_admin_and_only_two_read_only_files():
    base = yaml.safe_load((APP / "compose.prod.yml").read_text("utf8"))
    overlay = yaml.safe_load((APP / "ops/world_review/compose.review.yml").read_text("utf8"))
    assert "world-review" not in base["services"]
    assert set(overlay) == {"services"} and set(overlay["services"]) == {"world-review"}
    review = overlay["services"]["world-review"]
    assert review["profiles"] == ["world-review"] and "env_file" not in review
    assert review["ports"] == ["127.0.0.1:19100:19090"] and review["read_only"]
    assert review["networks"] == ["data", "management"]
    assert all(base["networks"][name]["internal"] for name in review["networks"])
    assert all(flag in review["command"] for flag in ("--factory", "--no-proxy-headers", "--no-access-log"))
    assert review["environment"]["PUBLIC_DATABASE_USER"] == "project_snow_api"
    assert review["environment"]["PUBLIC_ALLOW_INSECURE_DEV"] == "false"
    assert not set(review["environment"]) & {
        "PUBLIC_ADMIN_TOKEN_FILE",
        "PUBLIC_DATABASE_URL_FILE",
        "PUBLIC_QQ_KEY_FILE",
    }
    assert len(review["volumes"]) == 2
    for item in review["volumes"]:
        assert item["type"] == "bind" and item["read_only"] and not item["bind"]["create_host_path"]
        assert item["source"].removeprefix("/etc/project-snow/secrets/") in {
            "accounts/public_account_keys", "api_database_password"}
        assert item["target"] == item["source"].replace("/etc/project-snow/secrets/", "/run/host-secrets/")
