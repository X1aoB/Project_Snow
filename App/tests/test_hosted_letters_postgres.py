"""Exercise the phone permit in the API role against a real isolated PostgreSQL schema."""
import asyncio
import os

import pytest

from tests import test_hosted_letters as hosted
from tests.test_accounts_sync_postgres import database, engine  # noqa: F401

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="TEST_POSTGRES_URL required")


@pytest.mark.parametrize("case", [name for name in vars(hosted.HostedLettersTests) if name.startswith("test_")])
def test_real_postgres_phone_permission(engine, case):
    async def exercise():
        scenario = hosted.HostedLettersTests(methodName=case)
        scenario.store_engine = engine
        await scenario.asyncSetUp()
        try:
            await getattr(scenario, case)()
        finally:
            await scenario.asyncTearDown()
            scenario.doCleanups()
    asyncio.run(exercise())
