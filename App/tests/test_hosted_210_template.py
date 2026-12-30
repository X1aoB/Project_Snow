"""The optional 2.1 workers must not join the public stack or dispatch by default."""
import os
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from backend.snow_app.accounts.hosted_letters import config as letter_config
from backend.snow_app.config import PublicSettings
from backend.snow_app.heim_circle.auto_grants import worker_enabled
from ops.letter_worker import launch

APP = Path(__file__).resolve().parents[1]
SPEC = yaml.safe_load((APP / "ops/hosted_210/compose.hosted.yml").read_text(encoding="utf-8"))
SERVICES = SPEC["services"]
SWITCHES = {
    "hosted-letters": ("PUBLIC_BACKGROUND_LETTERS_ENABLED", "${HOSTED_210_LETTERS_ENABLED:-false}"),
    "hosted-heim": ("PUBLIC_HEIM_AUTO_WORKER_V1", "${HOSTED_210_HEIM_ENABLED:-false}"),
}


def test_standalone_checks_never_publish_ports_or_create_shared_resources():
    assert SPEC["name"] == "project-snow-hosted-210"
    assert set(SERVICES) == set(SWITCHES)
    deployment = yaml.safe_load((APP / "compose.prod.yml").read_text(encoding="utf-8"))
    assert SPEC["name"] != deployment["name"] and not set(SERVICES).intersection(deployment["services"])
    for name in ("data", "egress-client"):
        assert deployment["networks"][name]["internal"] is True
        network = SPEC["networks"][name]
        assert network["external"] is True and network["name"].startswith("${HOSTED_210_")
    for path in ("compose.yml", "compose.prod.yml", "ops/deploy.sh", "ops/promote.sh"):
        source = (APP / path).read_text(encoding="utf-8")
        assert "compose.hosted.yml" not in source and "hosted_210" not in source
    for name, service in SERVICES.items():
        assert service["profiles"] == [name] and service["networks"] == ["data", "egress-client"]
        assert not {"ports", "expose", "network_mode", "env_file", "entrypoint", "build",
                    "depends_on", "privileged", "extends"}.intersection(service)
        assert service["read_only"] and service["security_opt"] == ["no-new-privileges:true"]
        prefix = "ghcr.io/x1aob/project_snow-public@sha256:${HOSTED_210_API_SHA256:?"
        assert service["image"].startswith(prefix)
        assert service["pull_policy"] == "never" and service["restart"] == "no"
        assert service["stop_grace_period"] == "3m"
        module = launch.MODULE if name == "hosted-letters" else "backend.snow_app.heim_circle.worker"
        assert service["command"] == ["python", "-B", "-s", "-m", module, "--check"]


@pytest.mark.parametrize("name", SWITCHES)
def test_minimal_mounts_match_the_existing_entrypoint_and_api_role(name):
    service = SERVICES[name]
    files = {"api_database_password", "public_state_hmac_key", "accounts/public_account_keys"}
    volumes = service["volumes"]
    assert len(volumes) == 4
    for mount in volumes:
        assert mount["type"] == "bind" and mount["read_only"] and not mount["bind"]["create_host_path"]
    expected = {"/run/host-secrets/" + key: "/etc/project-snow/secrets/" + key for key in files}
    targets = {v["target"]: v["source"] for v in volumes}
    assert targets.pop("/srv/project-snow-hosted/data").startswith("${HOSTED_210_DATA_ROOT:?")
    assert targets == expected
    env = service["environment"]
    assert env["PYTHON_DOTENV_DISABLED"] == "1" and env["PUBLIC_SUBSCRIPTION_ENABLED"] == "false"
    assert env["DATA_ROOT"] == env["PUBLIC_DATA_ROOT"] == env["APP_RUNTIME"]
    assert env["DATA_ROOT"] == "/srv/project-snow-hosted/data"
    assert env["PUBLIC_DATABASE_USER"] == "project_snow_api" and env["PUBLIC_DATABASE_HOST"] == "postgres"
    assert env["PUBLIC_DATABASE_URL_FILE"] == env["PUBLIC_DATABASE_URL"] == ""
    assert env["HTTPS_PROXY"] == "http://egress-proxy:3128"
    assert not any("SMTP" in key or "APNS" in key or "TOKEN" in key for key in env)
    entry = (APP / "infra/public-entrypoint.sh").read_text(encoding="utf-8")
    for key, filename in (("PUBLIC_DATABASE_PASSWORD_FILE", "api_database_password"),
                          ("PUBLIC_ACCOUNT_KEYS_FILE", "public_account_keys"),
                          ("PUBLIC_STATE_HMAC_KEY_FILE", "public_state_hmac_key")):
        assert env[key] == "/run/project-snow-secrets/" + filename
        assert filename in entry


@pytest.mark.parametrize("name", SWITCHES)
def test_only_the_separately_enabled_switch_unlocks_each_worker(name):
    selected, expression = SWITCHES[name]
    env = SERVICES[name]["environment"]
    assert env[selected] == expression
    # Never resolve the host mounts. Only these synthetic values reach the settings parser.
    stub = {k: v for k, v in env.items() if not k.endswith("_FILE")}
    stub.update(PUBLIC_ENABLED_PROVIDERS="openai", PUBLIC_DATA_VERSION="synthetic",
                PUBLIC_STATE_KEY_ID="fixture", PUBLIC_WEATHER_V1="true")
    for value in ("false", "TRUE", "true"):
        with patch.dict(os.environ, stub | {selected: value}, clear=True):
            settings = PublicSettings.from_environment()
        assert letter_config(settings)["enabled"] is (name == "hosted-letters" and value == "true")
        assert worker_enabled(settings) is (name == "hosted-heim" and value == "true")
