"""Regression checks for synthetic test discovery, browser isolation and local selection."""
from unittest.mock import patch

import pytest

from scripts import ci_suites


def test_directory_and_legacy_collection_are_disjoint_and_include_future_voice_tests(tmp_path):
    files = {"tests/test_voice_charge.py": "portable", "tests/browser/test_voice_review.py": "browser",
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


def test_browser_runs_in_chrome_and_never_sees_a_database(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_POSTGRES_URL", "synthetic-never-used")
    with patch.object(ci_suites.subprocess, "run") as call:
        call.return_value.returncode = 0
        assert ci_suites.run_suite("browser", junit=tmp_path / "result.xml", workers=3) == 0
        args, env = call.call_args.args[0], call.call_args.kwargs["env"]
        assert env["RUN_PUBLIC_E2E"] == "1" and env["PROJECT_SNOW_PLAYWRIGHT_CHANNEL"] == "chrome"
        assert "-n" in args and "TEST_POSTGRES_URL" not in env
        assert ci_suites.run_suite("postgres", workers=4) == 0
        assert "-n" not in call.call_args.args[0]
    monkeypatch.delenv("TEST_POSTGRES_URL")
    with pytest.raises(ValueError, match="explicit synthetic"):
        ci_suites.run_suite("postgres")
