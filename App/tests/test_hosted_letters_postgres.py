"""Exercise the phone permit in the API role against a real isolated PostgreSQL schema."""
import os
from functools import partial

import pytest

from tests import test_hosted_letters as hosted
from tests.test_accounts_sync_postgres import database, engine  # noqa: F401

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="TEST_POSTGRES_URL required")


def exercise(engine, suite, case="runTest", *, method=None):
    # IsolatedAsyncioTestCase needs its own runner for enterContext cleanups.
    # Calling asyncSetUp/doCleanups by hand silently leaked mocks into later tests.
    scenario = suite(methodName=case)
    scenario.store_engine = engine
    if method:
        scenario.runTest = partial(method, scenario)
    result = scenario.run()
    assert result.wasSuccessful(), "\n".join(trace for _, trace in result.errors + result.failures)


@pytest.mark.parametrize("case", [name for name in vars(hosted.HostedLettersTests) if name.startswith("test_")])
def test_real_postgres_phone_permission(engine, case):
    exercise(engine, hosted.HostedLettersTests, case)
