"""Run the edit races under the same row locks used by the independent worker."""
import os

import pytest

from tests import test_background_clock as clock
from tests.test_accounts_sync_postgres import database, engine  # noqa: F401
from tests.test_hosted_letters_postgres import exercise

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="TEST_POSTGRES_URL required")


@pytest.mark.parametrize("case", [name for name in vars(clock.BackgroundClockTests) if name.startswith("test_")])
def test_background_clock(engine, case):
    exercise(engine, clock.BackgroundClockTests, case)
