"""The parallel browser runner: it loses no test, runs none twice, and one hung test costs only itself."""
import json
import subprocess
from pathlib import Path

import pytest

from scripts import browser_lanes as lanes
from scripts.ci_suites import APP, discover


def as_functions(targets):
    """Every test function a list of pytest targets stands for."""
    return [f"{module}::{name}" for target in targets for module, _, test in [target.partition("::")]
            for name in ([test] if test else lanes.functions(APP / module))]


@pytest.mark.parametrize("count", [1, 5])
def test_every_browser_test_belongs_to_exactly_one_part_of_similar_length(count):
    files = discover()["browser"]
    parts = lanes.split(files, count)
    given = as_functions([target for _, tests in parts for target in tests])
    assert sorted(given) == sorted(as_functions([path.as_posix() for path in files]))
    assert len(set(given)) == len(given)
    seconds = [part[0] for part in parts]
    assert len(parts) % count == 0 and seconds == sorted(seconds, reverse=True)
    assert max(seconds) < 1.35 * min(seconds) and max(seconds) < 1.2 * lanes.PART_SECONDS


def test_a_short_run_still_gives_every_lane_something_to_do():
    parts = lanes.split([Path("tests/browser/test_account.py")], 5)
    assert len(parts) >= 5 and all(tests for _, tests in parts)


def test_the_committed_list_names_existing_tests_once_and_only_existing_modules():
    data = json.loads(lanes.LANES.read_text(encoding="utf8"))
    modules = {path.stem for path in discover()["browser"]}
    assert set(data["seconds"]) <= modules
    for engine in data["engines"].values():
        targets = data["replay"] + engine["also"]
        given = [target for _, tests in lanes.replay_parts(targets, 5) for target in tests]
        assert sorted(given) == sorted(set(targets)) == sorted(targets)
    with pytest.raises(ValueError, match="does not exist"):
        lanes.replay_parts(["tests/browser/test_groups.py::test_that_was_renamed"], 5)


def test_a_hung_test_is_reported_alone_and_the_rest_of_its_part_still_runs(tmp_path, monkeypatch):
    (tmp_path / "test_part.py").write_text(
        "import time, pytest\n"
        "def test_before(): pass\n"
        "@pytest.mark.parametrize('case', ['a b', 'c'])\n"
        "def test_hangs(case):\n    if case == 'a b': time.sleep(60)\n"
        "def test_wrong(): assert False\n"
        "def test_hangs_not(): pass\n", encoding="utf8")
    (tmp_path / "pytest.ini").write_text("[pytest]\nfaulthandler_timeout = 1\nfaulthandler_exit_on_timeout = true\n", encoding="utf8")
    monkeypatch.setattr(lanes, "APP", tmp_path)
    output = tmp_path / "out"
    output.mkdir()
    rows = lanes.run([(1, ["test_part.py"])], 1, output, lanes.child_environment({}), [], "chrome")
    assert {row["id"]: row["state"] for row in rows} == {
        "test_part.py::test_before": "passed", "test_part.py::test_hangs[a b]": "error",
        "test_part.py::test_hangs[c]": "passed", "test_part.py::test_wrong": "failure",
        "test_part.py::test_hangs_not": "passed"}
    assert len(rows) == 5
    # The log says where it stood. The later report is part of the evidence.
    assert "time.sleep(60)" in (output / "chrome-01.log").read_text(encoding="utf8") or \
        "in test_hangs" in (output / "chrome-01.log").read_text(encoding="utf8")
    assert lanes.evidence(rows, output, "chrome")["passed"] == 3
    assert len(lanes.report(output / "chrome.xml")) == len(rows)


def test_a_teardown_timeout_after_passed_never_turns_the_lane_green(tmp_path, monkeypatch):
    (tmp_path / "test_part.py").write_text(
        "import time, pytest\n"
        "@pytest.fixture\n"
        "def blocked():\n"
        "    yield\n"
        "    time.sleep(60)\n"
        "def test_before(): pass\n"
        "def test_teardown(blocked): pass\n"
        "def test_after(): pass\n", encoding="utf8")
    (tmp_path / "pytest.ini").write_text(
        "[pytest]\nfaulthandler_timeout = 1\nfaulthandler_exit_on_timeout = true\n", encoding="utf8")
    monkeypatch.setattr(lanes, "APP", tmp_path)
    output = tmp_path / "out"
    output.mkdir()
    rows = lanes.run([(1, ["test_part.py"])], 1, output, lanes.child_environment({}), [], "chrome")
    result = lanes.evidence(rows, output, "chrome")
    assert (result["tests"], result["passed"], result["error"]) == (3, 2, 1)
    assert {row["id"]: row["state"] for row in lanes.report(output / "chrome.xml")} == {
        "test_part.py::test_before": "passed", "test_part.py::test_teardown": "error",
        "test_part.py::test_after": "passed",
    }


def test_lane_exception_cannot_disappear_on_join(tmp_path, monkeypatch):
    def broken(*args):
        raise ValueError("private diagnostic")

    monkeypatch.setattr(lanes, "run_part", broken)
    with pytest.raises(RuntimeError, match="chrome-01") as err:
        lanes.run([(1, ["test_part.py"])], 1, tmp_path, {}, [], "chrome")
    assert "private diagnostic" not in str(err.value)


def test_a_part_that_never_starts_counts_as_failed(tmp_path, monkeypatch):
    monkeypatch.setattr(lanes, "APP", tmp_path)
    output = tmp_path / "out"
    output.mkdir()
    rows = lanes.run_part("chrome-01", ["test_missing.py"], output, lanes.child_environment({}), ["--no-such-option"])
    assert [(row["id"], row["state"]) for row in rows] == [("test_missing.py", "error")]


def test_a_frozen_copy_holds_the_present_files_and_the_commit_behind_them(tmp_path, monkeypatch):
    source, app = tmp_path / "source", tmp_path / "source/App"
    (app / "scripts").mkdir(parents=True)
    files = {"App/scripts/prepare_ci_runtime.py": "open('prepared', 'w').close()\n", "App/kept.txt": "old", "App/gone.txt": "x",
             ".gitignore": "secret.env\n"}
    for name, text in files.items():
        (source / name).write_text(text, encoding="utf8")

    def git(*command, cwd=source):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-c", "commit.gpgsign=false", *command],
                              cwd=cwd, check=True, capture_output=True, encoding="utf8").stdout.strip()
    git("init", "-q")
    git("add", "-A")
    git("commit", "-q", "-m", "one")
    (app / "kept.txt").write_text("edited", encoding="utf8")
    (app / "new.txt").write_text("new", encoding="utf8")
    (source / "secret.env").write_text("never copied", encoding="utf8")
    (app / "gone.txt").unlink()
    monkeypatch.setattr(lanes, "APP", app)
    copy = lanes.freeze(tmp_path / "copy")
    assert copy == tmp_path / "copy/App" and (copy / "prepared").is_file()
    assert (copy / "kept.txt").read_text(encoding="utf8") == "edited" and (copy / "new.txt").is_file()
    assert not (copy / "gone.txt").exists() and not (tmp_path / "copy/secret.env").exists()
    assert git("rev-parse", "HEAD", cwd=copy) == git("rev-parse", "HEAD")
    assert (app / "kept.txt").read_text(encoding="utf8") == "edited"


def test_new_module_seconds_replace_old_ones_except_after_a_failure(tmp_path):
    path = tmp_path / "lanes.json"
    path.write_text(json.dumps({"engines": {}, "replay": [], "seconds": {"test_a": 40, "test_b": 9, "test_removed": 5}}), encoding="utf8")
    rows = [{"id": "x", "module": "tests/browser/test_a.py", "seconds": 1.2, "state": "failure"},
            {"id": "y", "module": "tests/browser/test_b.py", "seconds": 20.4, "state": "passed"},
            {"id": "z", "module": "tests/browser/test_b.py", "seconds": 3, "state": "passed"},
            {"id": "w", "module": "tests/browser/test_c.py", "seconds": .1, "state": "passed"}]
    lanes.record_seconds(rows, path)
    assert json.loads(path.read_text(encoding="utf8"))["seconds"] == {"test_a": 40, "test_b": 23, "test_c": 1}


def test_an_old_engine_that_is_not_installed_is_an_environment_gap(tmp_path):
    with pytest.raises(FileNotFoundError, match="engines-root"):
        lanes.engine_environment("webkit", None)
    with pytest.raises(FileNotFoundError, match="chromium91: missing"):
        lanes.engine_environment("chromium91", tmp_path)
    data = json.loads(lanes.LANES.read_text(encoding="utf8"))
    for value in data["engines"]["chromium91"]["paths"].values():
        (tmp_path / value).mkdir(parents=True, exist_ok=True)
    changes, options = lanes.engine_environment("chromium91", tmp_path)
    assert changes["PROJECT_SNOW_PLAYWRIGHT_CHANNEL"] is None and "--snow-browser-version=91.0.4472.0" in options
