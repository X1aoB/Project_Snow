"""The example launcher is inert by default and never inherits personal account or provider secrets."""
import os
import tomllib
from unittest.mock import patch

import pytest

from ops.letter_worker import launch


def example():
    return tomllib.loads(launch.EXAMPLE.read_text(encoding="utf-8"))


def test_candidate_is_off_by_default_and_validation_only_parses_files(tmp_path):
    enabled = tmp_path / "enabled.toml"
    enabled.write_text(launch.EXAMPLE.read_text(encoding="utf-8").replace("enabled = false", "enabled = true", 1)
                       .replace("providers = []", 'providers = ["openai"]'), encoding="utf-8")
    with (patch.object(launch, "WINDOWS", False),
          patch.object(launch.os, "execve") as execute, patch.object(launch.os, "chdir") as chdir,
          patch.dict(os.environ, {"PUBLIC_DATABASE_URL": "synthetic", "MVP_CHAT_API_KEY": "synthetic",
                                  "PUBLIC_APNS_TOPIC": "synthetic", "PUBLIC_ACCOUNT_KEYS": "synthetic"})):
        assert launch.main([]) == 0
        assert launch.main(["--check"]) == 0
        assert launch.main(["--config", str(enabled), "--validate"]) == 0
        execute.assert_not_called()
        launch.main(["--config", str(enabled), "--check"])
        chdir.assert_called_once_with(launch.APP)
        binary, command, env = execute.call_args.args
        assert command == [binary, "-B", "-s", "-m", "backend.snow_app.accounts.letter_worker", "--check"]
        assert not set(env) & {"PUBLIC_DATABASE_URL", "MVP_CHAT_API_KEY", "PUBLIC_APNS_TOPIC", "PUBLIC_ACCOUNT_KEYS"}
        assert env["PYTHON_DOTENV_DISABLED"] == "1"
        assert env["PUBLIC_DATABASE_USER"] == "project_snow_api"
        assert env["APP_RUNTIME"] == env["PUBLIC_DATA_ROOT"] == env["DATA_ROOT"]
        assert env["PUBLIC_ENABLED_PROVIDERS"] == "openai"


def test_windows_waits_for_the_child_and_propagates_schema_failure(tmp_path):
    config = tmp_path / "worker.toml"
    config.write_text(launch.EXAMPLE.read_text(encoding="utf-8").replace("enabled = false", "enabled = true", 1)
                      .replace("providers = []", 'providers = ["openai"]'), encoding="utf-8")
    with patch.object(launch, "WINDOWS", True), patch.object(launch.subprocess, "run") as run:
        run.return_value.returncode = 8
        assert launch.main(["--config", str(config), "--check"]) == 8
        assert run.call_args.args[0][-1] == "--check"
        assert run.call_args.kwargs["cwd"] == launch.APP
        assert run.call_args.kwargs["env"]["PUBLIC_APP_VERSION"] == "2.1.0"
        assert run.call_args.kwargs["env"]["PUBLIC_BACKGROUND_LETTERS_ENABLED"] == "true"


def test_candidate_avoids_both_development_environment_loaders():
    from backend.snow_app import config, mvp_service

    env = launch.environment(example())
    with (patch.dict(os.environ, env, clear=True), patch.object(config, "load_dotenv") as dotenv,
          patch.object(mvp_service, "Path") as file):
        assert not config.PublicSettings.from_environment().background_letters_enabled
        assert not config.Settings.from_environment().mvp_chat_api_key
        mvp_service._load_local_environment()
        dotenv.assert_not_called()
        file.assert_not_called()


@pytest.mark.parametrize("change", [{"enabled": "true"}, {"enabled": True}, {"state_hmac_key_file": "local"},
                                    {"providers": ["codex_subscription"]}, {"key": "synthetic"},
                                    {"https_proxy": "http://synthetic@proxy.invalid"}])
def test_bad_candidate_configuration_cannot_start(change):
    with pytest.raises(ValueError):
        launch.environment({**example(), **change})


def test_apple_is_optional_and_has_its_own_key_file():
    config = example()
    config["apns"]["enabled"] = True
    with pytest.raises(ValueError):
        launch.environment(config)
    config["apns"].update(team_id="T" * 10, key_id="K" * 10, topic="dev.synthetic.app",
                          private_key_file="/run/candidate/synthetic.p8")
    env = launch.environment(config)
    assert env["PUBLIC_APNS_PRIVATE_KEY_FILE"] == "/run/candidate/synthetic.p8"
    assert env["PUBLIC_APNS_TOPIC"] == "dev.synthetic.app"
