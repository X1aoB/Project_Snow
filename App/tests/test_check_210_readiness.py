"""Offline inventory only. All files, service declarations and providers are synthetic."""
import builtins
import hashlib
import json
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import check_210_readiness as check
from tests.test_world_filter import transient_filter
from tests.test_world_store import synthetic_words


def _write(path, plan):
    path.write_text(json.dumps(plan), encoding="utf-8")
    return path


def _plan(pin):
    return {
        # Exercise the earlier private/filtered configuration even after the
        # candidate changes to explicit owner-only direct publishing.
        "switches": {name: name != check.DIRECT for name in check.SWITCHES},
        "api": ["PUBLIC_DATABASE_PASSWORD_FILE", "PUBLIC_ACCOUNT_KEYS_FILE", "PUBLIC_ENABLED_PROVIDERS",
                "PUBLIC_STATE_HMAC_KEY_FILE", "PUBLIC_CREDENTIAL_KEY_FILE", "HTTPS_PROXY",
                "PUBLIC_WORLD_FILTER_PATH"],
        "admin": ["PUBLIC_WORLD_REVIEW_V1", "PUBLIC_WORLD_CIRCLE_V1", "PUBLIC_ACCOUNTS_V1",
                  "PUBLIC_DATABASE_PASSWORD_FILE", "PUBLIC_ACCOUNT_KEYS_FILE"],
        "mail": ["PUBLIC_DATABASE_PASSWORD_FILE", "PUBLIC_FEEDBACK_EMAIL_TO", "PUBLIC_FEEDBACK_EMAIL_FROM",
                 "PUBLIC_FEEDBACK_SMTP_USERNAME", "PUBLIC_FEEDBACK_SMTP_HOST",
                 "PUBLIC_FEEDBACK_SMTP_PASSWORD_FILE"],
        "heim_worker": ["PUBLIC_ACCOUNTS_V1", "PUBLIC_HEIM_CIRCLE_V1", "PUBLIC_HEIM_AUTO_V1",
                        "PUBLIC_HEIM_AUTO_WORKER_V1", "PUBLIC_WEATHER_V1", "PUBLIC_WORLD_FILTER_PATH",
                        "PUBLIC_DATABASE_PASSWORD_FILE", "PUBLIC_ACCOUNT_KEYS_FILE",
                        "PUBLIC_ENABLED_PROVIDERS", "PUBLIC_STATE_HMAC_KEY_FILE", "HTTPS_PROXY",
                        "PUBLIC_DATA_VERSION",
                        "DATA_ROOT", "APP_RUNTIME"],
        "filter_sha256": pin, "heim_filter_sha256": pin,
        "weather_processes": 2,
    }


def _letters(tmp_path):
    source = check.launch.EXAMPLE.read_text(encoding="utf-8")
    path = tmp_path / "private-launcher.toml"
    path.write_text(source.replace("enabled = false", "enabled = true", 1)
                    .replace("providers = []", 'providers = ["synthetic_unlogged"]'), encoding="utf-8")
    return path


def test_default_has_no_ambient_input_and_no_side_effects(monkeypatch, capsys):
    real_open = builtins.open
    reads = []

    def limited_open(path, mode="r", *args, **kwargs):
        assert mode == "rb"
        reads.append(Path(path))
        return real_open(path, mode, *args, **kwargs)

    def forbidden(*args, **kwargs):
        pytest.fail("An offline report must not open sockets or launch anything")

    with monkeypatch.context() as m:
        m.setenv("PUBLIC_WORLD_CIRCLE_V1", "true")
        m.setenv("PUBLIC_WORLD_FILTER_PATH", "unreadable-synthetic-path")
        m.setattr(check.launch, "os", SimpleNamespace())  # even PATH must not be inherited
        m.setattr(check.launch, "main", forbidden)
        m.setattr(socket, "socket", forbidden)
        m.setattr(socket, "getaddrinfo", forbidden)
        m.setattr(builtins, "open", limited_open)
        assert check.main([]) == 1
    assert set(reads) == {check.FLAGS, check.launch.EXAMPLE, check.DATA}
    report = json.loads(capsys.readouterr().out)
    assert report["scope"] == "offline_inventory_only" and not report["proposed_changes"]
    assert report["candidate_switches"]["PUBLIC_HEIM_CIRCLE_V1"]
    assert report["candidate_switches"]["PUBLIC_WORLD_CIRCLE_V1"]
    assert report["candidate_switches"][check.DIRECT]
    assert report["candidate_switches"]["PUBLIC_BACKGROUND_LETTERS_ENABLED"] is True
    assert report["candidate_switches"]["PUBLIC_HEIM_AUTO_WORKER_V1"] is True
    assert not report["letter_apns_configured"]
    assert set(report["features"]) == set(check.FEATURES)
    assert all(row["missing"] and row["manual_checks"] for row in report["features"].values())
    assert "letter_worker.enabled" in report["features"]["letters"]["missing"]
    assert set(report["features"]["world"]["missing"]) == {
        "api.PUBLIC_ACCOUNT_KEYS_FILE", "api.database_secret_file",
    }
    assert "single_owner_grant_and_step_up" in report["features"]["world"]["manual_checks"]


def test_owner_mode_does_not_open_filter_or_depend_on_mail_or_private_admin(tmp_path, monkeypatch):
    plan = {"api": ["PUBLIC_DATABASE_PASSWORD_FILE", "PUBLIC_ACCOUNT_KEYS_FILE",
                    "PUBLIC_ENABLED_PROVIDERS", "PUBLIC_STATE_HMAC_KEY_FILE",
                    "PUBLIC_CREDENTIAL_KEY_FILE", "HTTPS_PROXY"], "weather_processes": 1}
    inventory = _write(tmp_path / "direct.json", plan)
    monkeypatch.setattr(check, "_filter", lambda *_: pytest.fail("direct mode must not read the filter"))
    result = check.report(inventory=inventory)["features"]
    for key in ("world", "heim_auto"):
        assert result[key]["missing"] == [] and result[key]["manual_checks"]
    assert "world_mail" not in result and result["heim_worker"]["missing"]
    assert "weather.process_count_missing_or_low" in result["weather"]["missing"]
    plan["heim_worker"] = [key for key in _plan("a" * 64)["heim_worker"] if key != check.FILTER]
    plan["weather_processes"] = 2
    result = check.report(inventory=_write(inventory, plan))["features"]
    for key in ("heim_worker", "weather"):
        assert result[key]["missing"] == [] and result[key]["manual_checks"]
    unused = tmp_path / "must-not-open"
    assert check.report(inventory=inventory, world_filter=unused)["features"]["world"]["missing"] == [
        "world.unexpected_filter_configuration"]
    plan["switches"] = {"PUBLIC_WORLD_REVIEW_V1": True}
    assert check.report(inventory=_write(inventory, plan))["features"]["world"]["missing"] == [
        "world.conflicting_private_review"]


def test_static_inventory_never_grants_approval_or_reads_referenced_secrets(tmp_path, capsys, monkeypatch):
    words, pin = transient_filter(tmp_path)
    inventory = _write(tmp_path / "private-plan.json", _plan(pin))
    worker = _letters(tmp_path)
    before = {f: f.read_bytes() for f in tmp_path.iterdir()}
    allowed = {words, inventory, worker, check.DATA, check.FLAGS}
    real_open = builtins.open

    def limited_open(path, mode, **kwargs):
        assert Path(path) in allowed and mode == "rb"
        return real_open(path, mode, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(builtins, "open", limited_open)
        assert check.main(["--world-filter", str(words), "--inventory", str(inventory),
                           "--letter-config", str(worker)]) == 0
    assert before == {f: f.read_bytes() for f in tmp_path.iterdir()}
    raw = capsys.readouterr().out
    assert not any(item in raw for item in (pin, "synthetic_unlogged", str(tmp_path), words.name,
                                             inventory.name, worker.name, "password_file"))
    result = json.loads(raw)
    assert "owner_activation_decision" in result["manual_review_required"]
    assert all(not item["missing"] and item["manual_checks"] for item in result["features"].values())
    assert result["candidate_switches"][check.DIRECT]
    assert not result["proposed_changes"][check.DIRECT]


def test_sample_wrong_digest_and_unreadable_file_never_pass(tmp_path, capsys):
    words, pin = transient_filter(tmp_path)
    sample = synthetic_words(tmp_path)
    for path, digest, error in (
        (sample, hashlib.sha256(sample.read_bytes()).hexdigest(), "filter.sample_forbidden"),
        (words, "0" * 64, "filter.pin_mismatch_or_changed"),
        (tmp_path / "private-absent.json", pin, "filter.invalid_or_unreadable"),
    ):
        inventory = _write(tmp_path / "plan.json", _plan(digest))
        assert check.main(["--only", "world", "--inventory", str(inventory),
                           "--world-filter", str(path)]) == 1
        raw = capsys.readouterr().out
        assert path.name not in raw and digest not in raw and "样本" not in raw
        assert json.loads(raw)["features"]["world"]["missing"] == [error]


def test_heim_foreground_is_independent_from_hosting_weather_letters_and_forum(tmp_path):
    plan = _plan("a" * 64)
    plan["api"].remove("PUBLIC_WORLD_FILTER_PATH")
    plan.pop("filter_sha256")
    plan["switches"] = {"PUBLIC_HEIM_AUTO_V1": True, "PUBLIC_WEATHER_V1": False,
                        "PUBLIC_WORLD_CIRCLE_V1": False, "PUBLIC_BACKGROUND_LETTERS_ENABLED": False,
                        "PUBLIC_HEIM_AUTO_WORKER_V1": False}
    result = check.report(inventory=_write(tmp_path / "partial.json", plan))["features"]
    assert result["heim_auto"]["missing"] == []
    assert "api.PUBLIC_HEIM_AUTO_WORKER_V1" in result["heim_worker"]["missing"]
    assert "api.PUBLIC_WEATHER_V1" in result["weather"]["missing"]
    assert "api.PUBLIC_BACKGROUND_LETTERS_ENABLED" in result["letters"]["missing"]
    assert "api.PUBLIC_WORLD_CIRCLE_V1" in result["world"]["missing"]


def test_real_worker_dependencies_review_mode_and_failure_budget(tmp_path):
    words, digest = transient_filter(tmp_path)
    plan = _plan(digest)
    plan["admin"].remove("PUBLIC_WORLD_REVIEW_V1")
    plan["mail"].remove("PUBLIC_FEEDBACK_EMAIL_TO")
    plan["heim_worker"].remove("PUBLIC_WEATHER_V1")
    plan["switches"].update(PUBLIC_HEIM_CIRCLE_V1=False, PUBLIC_SCENE_ACTIONS_V2=False)
    plan.update(heim_filter_sha256="0" * 64, weather_processes=5, smtp_port=65536)
    worker = _letters(tmp_path)
    source = worker.read_text(encoding="utf-8")
    version = json.loads(check.DATA.read_bytes())["data_version"]
    worker.write_text(source.replace(version, "wrong-version"), encoding="utf-8")
    result = check.report(inventory=_write(tmp_path / "inventory.json", plan), world_filter=words,
                          letter_config=worker)["features"]
    assert "world_mail" not in result
    assert set(result["world"]["missing"]) == {
        "admin.PUBLIC_WORLD_REVIEW_V1",
    }
    assert set(result["heim_worker"]["missing"]) == {
        "api.PUBLIC_HEIM_CIRCLE_V1", "heim_worker.weather_mismatch", "heim_worker.filter_mismatch",
    }
    assert "weather.failure_budget_risk" in result["weather"]["missing"]
    assert set(result["letters"]["missing"]) == {
        "api.PUBLIC_SCENE_ACTIONS_V2", "letter_worker.data_version_mismatch",
    }


@pytest.mark.parametrize(
    "value",
    [
        '{"smtp_port": true}',
        '{"filter_sha256":"privatevalue"}',
        '{"api": ["PUBLIC_ACCOUNT_KEYS_FILE","PUBLIC_ACCOUNT_KEYS_FILE"]}',
        '{"api":["invented-private-field"]}',
        '{"api": [],"api":[]}',
        '{"switches":{"PUBLIC_WORLD_CIRCLE_V1":"true"}}',
        '{"mail":{"wrong":"privatevalue"}}',
        '{"admin":["PUBLIC_DATABASE_URL_FILE"]}',
        '{"mail":["PUBLIC_DATABASE_URL_FILE"]}',
        '{"not-a-setting":"privatevalue"}',
        "[]",
        "broken",
    ],
)
def test_bad_inventory_never_echoes_user_input(tmp_path, capsys, value):
    path = tmp_path / "sensitive-input.json"
    path.write_text(value, encoding="utf-8")
    assert check.main(["--inventory", str(path)]) == 2
    out = capsys.readouterr()
    assert out.err == "" and json.loads(out.out) == {"error": "invalid_or_unreadable_offline_input"}


def test_invalid_argument_or_location_never_echoes_or_opens_paths(capsys, monkeypatch):
    with pytest.raises(SystemExit, match="2"):
        check.main(["--token", "test-private-value"])
    assert "test-private-value" not in capsys.readouterr().err
    with monkeypatch.context() as m:
        m.setattr(builtins, "open", lambda *a, **kw: pytest.fail("unsafe path opened"))
        for path in (str(check.FLAGS), r"\\invalid-host\share\secret"):
            assert check.main(["--inventory", path]) == 2
    out = capsys.readouterr()
    assert out.err == "" and "secret" not in out.out


def test_candidate_does_not_accept_private_mounts_or_ambiguous_flags(tmp_path, monkeypatch, capsys):
    candidate = tmp_path / "flags.env"
    monkeypatch.setattr(check, "FLAGS", candidate)
    for text in ("PUBLIC_WORLD_FILTER_PATH=private", "PUBLIC_WORLD_FILTER_SHA256=private",
                 "PUBLIC_WEATHER_V1=True", "PUBLIC_HEIM_AUTO_V1=true\nPUBLIC_HEIM_AUTO_V1=false"):
        candidate.write_text(text, encoding="ascii")
        assert check.main([]) == 2
        assert "private" not in capsys.readouterr().out
