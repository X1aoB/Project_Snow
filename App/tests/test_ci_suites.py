"""Regression checks for synthetic test discovery, browser isolation and local selection."""
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts import ci_suites


def test_directory_and_legacy_collection_are_disjoint_and_include_future_voice_tests(tmp_path):
    files = {"tests/test_voice_charge.py": "portable", "tests/browser/test_voice_review.py": "browser",
             "tests/test_more_world_postgres.py": "postgres",
             "mobile/tests/test_device.py": "portable", "ios/Tests/reader_test.py": "portable",
             "tests/postgres/test_voice_concurrency.py": "postgres", "tests/test_legacy_browser.py": "browser",
             "tests/test_legacy_pg.py": "postgres", "scripts/voice/test_provider.py": "portable",
             "tests/test_example_contracts.py": "contracts", "tests/voice/round_test.py": "portable",
             "tests/test_voice_balance.py": "postgres"}
    for path, suite in files.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text({"tests/test_legacy_browser.py": "RUN_PUBLIC_E2E",
                           "tests/test_legacy_pg.py": "TEST_POSTGRES_URL",
                           "tests/test_voice_balance.py": "from tests.test_group_postgres import database"}.get(path, ""), encoding="utf8")
    collected = ci_suites.discover(tmp_path)
    assert {p.as_posix(): suite for suite, paths in collected.items() for p in paths} == files
    assert sum(map(len, collected.values())) == len(files)


def test_current_device_image_and_circle_contracts_run_in_their_required_environment():
    suites = ci_suites.discover()
    for name, paths in {
        "portable": {
            "mobile/tests/test_personal.py", "mobile/tests/test_personal_assets.py",
            "mobile/tests/test_preview.py", "ios/Tests/test_resources.py",
            "tests/test_chat_images.py", "tests/test_chat_image_stream.py", "tests/test_image_access.py",
            "tests/test_model_catalogue.py", "tests/test_heim_store.py", "tests/test_heim_routes.py",
        },
        "browser": {"tests/browser/test_account_letters.py", "tests/browser/test_phone_invitation.py"},
        "postgres": {
            "tests/test_background_letters_postgres.py", "tests/test_image_access_postgres.py",
            "tests/test_heim_migration_postgres.py", "tests/test_heim_routes_postgres.py",
            "tests/test_heim_store_postgres.py", "tests/test_world_migration_postgres.py",
        },
    }.items():
        assert paths <= {path.as_posix() for path in suites[name]}
    all_paths = [path for files in suites.values() for path in files]
    assert len(set(all_paths)) == len(all_paths)
    assert not {"verify_210_models.py", "personal_webview.py", "run_channel_tests.py"} & {
        path.name for path in all_paths
    }


def test_browser_runs_in_chrome_and_never_sees_a_database(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_POSTGRES_URL", "synthetic-never-used")
    monkeypatch.setenv("PUBLIC_DATABASE_URL", "unrelated-never-used")
    monkeypatch.setenv("SNOW_DRILL_PG_BIN", "test-only")
    with patch.object(ci_suites.subprocess, "run") as call:
        call.return_value.returncode = 0
        assert ci_suites.run_suite("browser", junit=tmp_path / "result.xml", workers=3) == 0
        args, env = call.call_args.args[0], call.call_args.kwargs["env"]
        assert env["RUN_PUBLIC_E2E"] == "1" and env["PROJECT_SNOW_PLAYWRIGHT_CHANNEL"] == "chrome"
        assert "-n" in args and not {"TEST_POSTGRES_URL", "PUBLIC_DATABASE_URL", "SNOW_DRILL_PG_BIN"} & env.keys()
        assert ci_suites.run_suite("postgres", workers=4) == 0
        assert "-n" not in call.call_args.args[0]
        db_env = call.call_args.kwargs["env"]
        assert db_env["PUBLIC_DATABASE_URL"] == db_env["TEST_POSTGRES_URL"] == "synthetic-never-used"
        assert db_env["SNOW_DRILL_PG_BIN"] == "test-only"
    monkeypatch.delenv("TEST_POSTGRES_URL")
    with pytest.raises(ValueError, match="explicit synthetic"):
        ci_suites.run_suite("postgres")


def test_hosted_browser_timeout_reports_one_error_and_preserves_the_remaining_file(tmp_path, monkeypatch):
    """Exercise the actual two-worker scheduler, including worker replacement and JUnit."""
    (tmp_path / "pytest.ini").write_text(
        "[pytest]\nfaulthandler_timeout = 1\nfaulthandler_exit_on_timeout = true\n", encoding="utf8")
    (tmp_path / "test_first.py").write_text(
        "import time, pytest\n"
        "@pytest.mark.parametrize('step', ['before', 'stuck', 'after'])\n"
        "def test_order(step):\n"
        "    with open('started.txt', 'a') as out: print(step, file=out)\n"
        "    if step == 'stuck': time.sleep(4)\n", encoding="utf8")
    (tmp_path / "test_second.py").write_text("def test_other_file(): pass\n", encoding="utf8")
    monkeypatch.setenv("PYTHONPATH", str(ci_suites.APP))
    monkeypatch.setattr(ci_suites, "APP", tmp_path)
    monkeypatch.setattr(
        ci_suites, "discover", lambda: {"browser": [Path("test_first.py"), Path("test_second.py")]}
    )
    report = tmp_path / "browser.xml"
    assert ci_suites.run_suite("browser", workers=2, junit=report) == 1
    assert (tmp_path / "started.txt").read_text(encoding="utf8").splitlines() == ["before", "stuck", "after"]
    cases = list(ET.parse(report).iter("testcase"))
    assert sorted(case.get("name") for case in cases) == [
        "test_order[after]", "test_order[before]", "test_order[stuck]", "test_other_file",
    ]
    assert [(case.get("name"), node.tag) for case in cases for node in case
            if node.tag in {"error", "failure", "skipped"}] == [("test_order[stuck]", "error")]
