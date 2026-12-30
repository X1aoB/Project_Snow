"""Pin the actual browser used by tests/browser and record it in serial JUnit reports.

Run from App with installed Playwright browsers, for example:
    python -m pytest -p scripts.browser_engine_pytest --snow-browser=webkit \
        --snow-browser-version=27.2 --junitxml=runtime/webkit.xml tests/browser/test_groups.py

For Chromium 91, use the existing PROJECT_SNOW_TEST_CHROMIUM_91 executable
override and a compatible Playwright driver. This plugin never downloads tools.
"""

from importlib.metadata import version
from urllib.parse import urlsplit

import pytest


def pytest_addoption(parser):
    group = parser.getgroup("snow browser")
    group.addoption("--snow-browser", choices=("chromium", "webkit"), required=True)
    group.addoption("--snow-browser-version", required=True, help="Exact Playwright Browser.version")


def _webkit_visitor(factory):
    def visit(site, browser, **options):
        person = factory(site, browser, **options)
        # WebKit routes even in-document blob previews through Playwright.
        # The ordinary loopback check sees a blob URL as having no hostname.
        prefix = f"blob:{site.origin}/"

        def preview(route):
            request = route.request
            if (
                request.method == "GET"
                and request.resource_type == "image"
                and request.url.startswith(prefix)
            ):
                return route.continue_()
            return route.abort()

        if urlsplit(site.origin).hostname == "127.0.0.1":
            person.context.route("blob:**", preview)
        return person

    return visit


def pytest_configure(config):
    if getattr(config.option, "numprocesses", None):
        raise pytest.UsageError("Run serially so JUnit records the browser properties")
    if config.getoption("--snow-browser") == "webkit":
        # conftest imports this name by value before pytest_configure when
        # callers pass individual test paths. Patching site.chromium misses it.
        from tests.browser import conftest

        patch = pytest.MonkeyPatch()
        patch.setattr(conftest, "chromium", lambda playwright: playwright.webkit.launch())
        patch.setattr(conftest, "Visitor", _webkit_visitor(conftest.Visitor))
        config.add_cleanup(patch.undo)


@pytest.fixture(scope="session")
def _browser_evidence(pytestconfig, record_testsuite_property):
    expected = (pytestconfig.getoption("--snow-browser"), pytestconfig.getoption("--snow-browser-version"))
    recorded = False

    def verify(browser):
        nonlocal recorded
        observed = (browser.browser_type.name, browser.version)
        if observed != expected:
            pytest.fail(f"Expected {expected}, launched {observed}", pytrace=False)
        if recorded:
            return
        # Check native features on a blank document before application polyfills.
        page = browser.new_page()
        try:
            features = page.evaluate("""() => ({
                audio_context: typeof AudioContext === "function",
                array_at: typeof Array.prototype.at === "function",
                check_visibility: typeof Element.prototype.checkVisibility === "function"
            })""")
        finally:
            page.close()
        record_testsuite_property("snow.browser.engine", observed[0])
        record_testsuite_property("snow.browser.version", observed[1])
        record_testsuite_property("snow.browser.playwright", version("playwright"))
        for name, value in features.items():
            record_testsuite_property("snow.browser.native." + name, str(value).lower())
        recorded = True

    return verify


@pytest.fixture(autouse=True)
def _verify_browser(request, _browser_evidence):
    # Check the object received by each test, even if a module replaced the
    # launcher. Helper tests without a browser must never generate evidence.
    if "chrome" in request.fixturenames:
        _browser_evidence(request.getfixturevalue("chrome"))
