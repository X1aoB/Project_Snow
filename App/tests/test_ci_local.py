"""Local change selection shares the classifier used by GitHub Actions."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import xml.etree.ElementTree as ET

import pytest

from scripts import ci_suites
from scripts.classify_changes import classify


def test_hosted_and_local_tiers_on_docs_desktop_stage_unknown_and_new_tests(monkeypatch):
    # The CLI is also directly executable from scripts/ without installing a package.
    monkeypatch.syspath_prepend(str(ci_suites.APP / "scripts"))
    import run_local_checks as local
    assert local.suites_for(classify(["README.md"]), False) == []
    assert "desktop" in local.suites_for(classify(["App/client/main.js"]), False)
    assert "desktop" not in local.suites_for(classify(["App/backend/snow_app/chat.py"]), False)
    assert {"browser", "first-screen", "frontend"} <= set(local.suites_for(classify(["App/public_frontend/modules/character-stage/deep/view.mjs"]), False))
    assert set(local.suites_for(classify(["App/tests/postgres/test_new_voice.py"]))) == {"postgres"}
    for path in ("App/tests/test_deleted_unknown_in_flat_layout.py", "new.component"):
        selected = local.suites_for(classify([path]), False)
        assert {"portable", "browser", "contracts", "postgres", "data"} <= set(selected)


@pytest.mark.parametrize(("first", "second"), [(4, 0), (0, 3), (0, 0)])
def test_local_desktop_tests_use_locked_offline_modules_and_propagate_failures(monkeypatch, tmp_path, first, second):
    monkeypatch.syspath_prepend(str(ci_suites.APP / "scripts"))
    import run_local_checks as local

    monkeypatch.setattr(local, "APP", tmp_path)
    client = tmp_path / "client"
    cache = tmp_path / "cache"
    modules = cache / "node_modules"
    (modules / "app-builder-lib").mkdir(parents=True)
    binary = modules / "electron/dist/electron.exe"
    for root in (client, cache):
        for relative in ("package-lock.json", "tools/node-gyp-tar/index.cjs", "tools/node-gyp-tar/package.json"):
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("fixture", encoding="utf-8")
    (client / "generated").mkdir()
    monkeypatch.setattr(local.shutil, "which", lambda _: "npm")
    run = Mock(side_effect=[Mock(returncode=first), Mock(returncode=second)])
    monkeypatch.setattr(local.subprocess, "run", run)
    assert local.desktop_tests(binary, tmp_path / "run") == (first or second)
    commands = [["npm", "test"], ["node", "--test", "mac/*.test.cjs"]]
    assert [call.args[0] for call in run.call_args_list] == (commands[:1] if first else commands)
    for call in run.call_args_list:
        assert call.kwargs["env"]["NODE_PATH"] == str(modules.resolve())
        assert call.kwargs["env"]["npm_config_offline"] == "true"
        assert call.kwargs["cwd"] != client and not (call.kwargs["cwd"] / "generated").exists()
    (cache / "package-lock.json").write_text("different", encoding="utf-8")
    with pytest.raises(ValueError, match="package-lock"):
        local.desktop_tests(binary, tmp_path / "retry")


def test_local_frontend_also_checks_the_mobile_bridges_and_does_not_hide_an_earlier_failure(monkeypatch):
    monkeypatch.syspath_prepend(str(ci_suites.APP / "scripts"))
    import run_local_checks as local

    monkeypatch.setattr(local.shutil, "which", lambda _: "node")
    run = Mock(side_effect=[0, 0, 0, 3, 0, 0])
    monkeypatch.setattr(local, "command", run)
    assert local.frontend_tests() == 3
    checked = {path for call in run.call_args_list if "--test" in call.args[0] for path in call.args[0][2:]}
    assert checked == {str(path) for folder in ("tests", "mobile/tests", "ios/Tests", "public_frontend_src/tests")
                       for path in (ci_suites.APP / folder).glob("*.test.mjs")}


def test_local_ios_checks_report_a_missing_parser_separately_from_a_failed_envelope(monkeypatch):
    monkeypatch.syspath_prepend(str(ci_suites.APP / "scripts"))
    import run_local_checks as local

    monkeypatch.setattr(local, "find_spec", lambda _: None)
    with pytest.raises(FileNotFoundError, match="requirements-ios-test.txt"):
        local.ios_contracts()
    monkeypatch.setattr(local, "find_spec", lambda _: object())
    run = Mock(side_effect=[0, 5])
    monkeypatch.setattr(local, "command", run)
    assert local.ios_contracts() == 5
    assert [call.args[0][-1] for call in run.call_args_list] == ["ios/Tools/check_project.py", "ios/Tests/line_contract.py"]


def test_local_postgres_includes_restore_tools_and_restores_the_environment_on_failure(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ci_suites.APP / "scripts"))
    import run_local_checks as local

    monkeypatch.setattr(local, "APP", tmp_path)
    run = Mock()
    monkeypatch.setattr(local.subprocess, "run", run)
    monkeypatch.setenv("SNOW_DRILL_PG_BIN", "unrelated")
    monkeypatch.delenv("TEST_POSTGRES_URL", raising=False)
    binary = tmp_path / "tools/bin"
    with pytest.raises(RuntimeError, match="fixture"):
        with local.temporary_postgres(binary, 45678):
            assert local.os.environ["SNOW_DRILL_PG_BIN"] == str(binary.resolve())
            assert local.os.environ["TEST_POSTGRES_URL"].endswith(":45678/postgres")
            raise RuntimeError("fixture")
    assert local.os.environ["SNOW_DRILL_PG_BIN"] == "unrelated"
    assert "TEST_POSTGRES_URL" not in local.os.environ
    assert [call.args[0][2] for call in run.call_args_list] == ["start", "stop"]


@pytest.mark.parametrize(("configured", "on_path", "suite_status", "expected"), [
    (True, False, 0, 0), (False, True, 0, 0), (False, False, 0, 2), (False, False, 1, 1),
])
def test_local_contracts_report_a_missing_gateway_without_losing_other_results(
        monkeypatch, tmp_path, configured, on_path, suite_status, expected):
    monkeypatch.syspath_prepend(str(ci_suites.APP / "scripts"))
    import run_local_checks as local

    output = tmp_path / "report"
    env = {"SNOW_TEST_CADDY_BIN": "fixture"} if configured else {}
    monkeypatch.setattr(local, "os", Mock(environ=env, getenv=env.get))
    monkeypatch.setattr(local.shutil, "which", lambda name: name if on_path or name != "caddy" else None)
    monkeypatch.setattr(local.sys, "argv", ["checks", "--tier", "pr", "--base", "HEAD", "--output", str(output)])
    monkeypatch.setattr(local, "working_files", lambda _: ["App/tests/test_record_budget.py"])
    monkeypatch.setattr(local, "check_fixtures", Mock())
    monkeypatch.setattr(local, "command", Mock(return_value=0))
    def suite(name, junit, workers):
        problem = '<failure message="no"/>' if suite_status else ""
        junit.write_text(f'<testsuites><testsuite><testcase classname="tests.test_a" name="test_b"/><testcase classname="tests.test_a" '
                         f'name="test_c[1]">{problem}</testcase></testsuite></testsuites>', encoding="utf8")
        return suite_status
    run = Mock(side_effect=suite)
    monkeypatch.setattr(local, "run_suite", run)
    assert local.main() == expected
    assert run.call_count == 1 and run.call_args.args == ("contracts",)
    report = ET.parse(output / "junit.xml")
    assert report.find("testcase[@name='contracts']") is not None
    assert len(report.findall("testcase/failure")) == suite_status
    # The summary names what broke. A reader does not have to look for it in the log.
    line = next(row for row in (output / "summary.md").read_text(encoding="utf8").splitlines() if row.startswith("| contracts"))
    assert ("1 项通过，1 项失败：test_a::test_c[1]" if suite_status else "2 项通过") in line
    missing = not (configured or on_path)
    assert len(report.findall("testcase[@name='caddy']/skipped")) == int(missing)
    assert ("SNOW_TEST_CADDY_BIN" in (output / "summary.md").read_text(encoding="utf8")) == missing


STUB = """
import sys, time, pathlib
given = dict(zip(sys.argv[1::2], sys.argv[2::2]))
name, output = given["--only"], pathlib.Path(given["--output"])
output.mkdir()
start = time.time()
time.sleep(.6)
(output / "span.txt").write_text(f"{start} {time.time()} {given['--workers']}")
if name != "ios":
    problem = '<failure message="failed"/>' if name == "data" else ""
    (output / "junit.xml").write_text(f'<testsuite><testcase name="{name}" time="1">{problem}</testcase></testsuite>', encoding="utf8")
"""


def test_independent_checks_share_the_lanes_and_the_browsers_come_last_alone(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ci_suites.APP / "scripts"))
    import run_local_checks as local

    stub = tmp_path / "stub.py"
    stub.write_text(STUB, encoding="utf8")
    monkeypatch.setattr(local, "__file__", str(stub))
    selected = ["contracts", "portable", "postgres", "data", "browser", "frontend", "ios"]
    args = SimpleNamespace(tier="full", lanes=5, postgres_port=1, postgres_bin=None, frontend_modules=None, electron=None, engines_root=None)
    results = local.side_by_side(selected, args, "HEAD", tmp_path)
    spans = {name: tuple(map(float, (tmp_path / name / "span.txt").read_text().split())) for name in selected}
    for name, (start, _, width) in spans.items():
        meanwhile = sum(w for other, (begin, end, w) in spans.items() if other != name and begin <= start < end)
        assert width + meanwhile <= 5, name
    assert spans["browser"][0] >= max(end for name, (_, end, _) in spans.items() if name != "browser")
    # Seven checks of .6 s one after another would need more than four seconds.
    assert max(end for _, end, _ in spans.values()) - min(start for start, _, _ in spans.values()) < 3.6
    states = {name: rows[0][1] for name, rows in results.items()}
    assert states == {**dict.fromkeys(selected, "passed"), "data": "failed", "ios": "failed"}
    assert local.write_report([row for name in selected for row in results[name]], tmp_path, False) == 1
    assert len(ET.parse(tmp_path / "junit.xml").findall("testcase/failure")) == 2


@pytest.mark.parametrize("engines", [None, Path("engines")])
def test_the_browser_check_reports_each_engine_and_never_hides_a_missing_one(monkeypatch, tmp_path, engines):
    monkeypatch.syspath_prepend(str(ci_suites.APP / "scripts"))
    import run_local_checks as local

    def lanes(command):
        folder = Path(command[command.index("--output") + 1])
        folder.mkdir()
        asked = [command[i + 1] for i, part in enumerate(command) if part == "--engine"]
        results = {"chrome": {"passed": 3, "failed": ["tests/browser/test_x.py::test_y"], "seconds": 9},
                   "chromium91": {"environment": "chromium91: missing"}, "webkit": {"passed": 2, "failed": [], "seconds": 4}}
        (folder / "summary.json").write_text(json.dumps({"engines": {name: results[name] for name in asked}}), encoding="utf8")
        return 1
    monkeypatch.setattr(local, "command", lanes)
    rows = local.browser_checks(SimpleNamespace(engines_root=engines, lanes=5, tier="full"), tmp_path)
    states = {name: status for name, status, _, _ in rows}
    assert states["browser chrome"] == "failed" and "test_x.py::test_y" in rows[0][3]
    if engines:
        assert states["browser chromium91"] == "environment" and states["browser webkit"] == "passed"
    else:
        assert states["browser chromium91 / webkit"] == "environment"
