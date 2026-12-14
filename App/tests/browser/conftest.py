import pytest
from sqlalchemy import text

from tests.browser.site import Site, Visitor, chromium


@pytest.fixture(scope="module")
def chrome():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = chromium(playwright)
        yield browser
        browser.close()


@pytest.fixture(scope="module")
def running_site(tmp_path_factory):
    with Site(tmp_path_factory.mktemp("site")).running() as site:
        yield site


@pytest.fixture
def site(running_site):
    running_site.spent.clear()
    # Every visitor of a test file comes from the same address; the hourly limits are not what is tested here.
    with running_site.test_database.begin() as rows:
        rows.execute(text("DELETE FROM public_rate_limit"))
    return running_site


@pytest.fixture
def visitor(site, chrome):
    """visitor(phone=True, expected=("410",)): a new browser. Anything it caused that is not expected fails the test."""
    opened = []

    def open_one(expected=(), **options):
        person = Visitor(site, chrome, **options)
        person.expected = list(expected)
        opened.append(person)
        return person
    yield open_one
    for person in opened:
        person.context.close()
    assert [line for person in opened for line in person.unexpected(*person.expected)] == []
