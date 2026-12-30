"""Run the engine guard in fresh pytest processes, with no browser installation."""

import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.browser_engine_pytest import _webkit_visitor

APP = Path(__file__).resolve().parents[1]
PLUGIN = APP / "scripts/browser_engine_pytest.py"


@pytest.mark.parametrize(("engine", "release"), [("webkit", "27.2"), ("chromium", "91.0.4472.0")])
def test_engine_guard_checks_the_bound_fixture_and_junit(tmp_path, engine, release):
    # Match the import order when individual tests/browser paths are passed.
    metadata = tmp_path / "playwright-1.0.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text("Name: playwright\nVersion: 1.0\n")
    package = tmp_path / "tests/browser"
    package.mkdir(parents=True)
    for folder in (package.parent, package):
        (folder / "__init__.py").touch()
    (package / "site.py").write_text("def chromium(p): return p.chromium.launch()\n")
    (package / "conftest.py").write_text("""
from types import SimpleNamespace as Obj

import pytest

from tests.browser.site import chromium

Visitor = object


class Probe:
    def evaluate(self, query):
        return {"audio_context": False}

    def close(self):
        pass


def fake_browser(engine, release):
    return Obj(browser_type=Obj(name=engine), version=release, new_page=Probe)


@pytest.fixture
def chrome(request):
    driver = Obj(webkit=Obj(launch=lambda: fake_browser("webkit", "27.2")),
                 chromium=Obj(launch=lambda: fake_browser("chromium", "91.0.4472.0")))
    browser = chromium(driver)
    if request.param == "other-engine":
        browser.browser_type.name = "firefox"
    if request.param == "other-build":
        browser.version += ".123"
    return browser
""")
    test = package / "test_guard.py"
    test.write_text("""
import pytest


@pytest.mark.parametrize("chrome", ["matched", "other-engine", "other-build"], indirect=True)
def test_fixture(chrome, pytestconfig):
    assert chrome.browser_type.name == pytestconfig.getoption("--snow-browser")
    assert chrome.version == pytestconfig.getoption("--snow-browser-version")
""")
    xml = tmp_path / "report.xml"
    env = dict(
        os.environ, PYTHONPATH=str(PLUGIN.parent), PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTEST_ADDOPTS=""
    )
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            PLUGIN.stem,
            f"--snow-browser={engine}",
            f"--snow-browser-version={release}",
            f"--junitxml={xml}",
            str(test),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert run.returncode == pytest.ExitCode.TESTS_FAILED, run.stdout + run.stderr
    suite = ET.parse(xml).find("testsuite")
    assert suite.get("tests") == "3" and suite.get("failures") == "0"
    errors = suite.findall("testcase/error")
    assert len(errors) == 2 and all("launched" in error.get("message") for error in errors)
    props = {item.get("name"): item.get("value") for item in suite.findall("properties/property")}
    assert props["snow.browser.engine"] == engine
    assert props["snow.browser.version"] == release
    assert props["snow.browser.playwright"] == "1.0"
    assert props["snow.browser.native.audio_context"] == "false"


def test_webkit_preview_exception_is_one_origin_and_images_only():
    routes = {}
    person = SimpleNamespace(context=SimpleNamespace(route=routes.__setitem__))
    visit = _webkit_visitor(lambda *_: person)
    visit(SimpleNamespace(origin="https://other.invalid"), None)
    assert not routes
    origin = "http://127.0.0.1:45678"
    assert visit(SimpleNamespace(origin=origin), None) is person
    assert list(routes) == ["blob:**"]

    def allowed(url, resource="image", method="GET"):
        req = SimpleNamespace(url=url, resource_type=resource, method=method)
        route = SimpleNamespace(request=req, continue_=lambda: True, abort=lambda: False)
        return routes["blob:**"](route)

    photo = f"blob:{origin}/preview"
    assert allowed(photo)
    assert not allowed(photo, "script")
    assert not allowed(photo, "fetch")
    assert not allowed(photo, method="POST")
    assert not allowed("blob:http://127.0.0.1:45679/preview")
    assert not allowed("blob:https://other.invalid/preview")
    assert not allowed(f"blob:{origin}@other.invalid/preview")
    assert not allowed(f"{origin}/preview")
