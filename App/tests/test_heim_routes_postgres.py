"""Verify the public HTTP contract against an isolated PostgreSQL schema as the application role."""

import os

import pytest

from tests import test_heim_routes as heim
from tests.test_accounts_sync_postgres import database, engine  # noqa: F401
from tests.test_hosted_letters_postgres import exercise

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="TEST_POSTGRES_URL required")


@pytest.mark.parametrize("case", [name for name in vars(heim.HeimTests) if name.startswith("test_")])
def test_private_circle(engine, case):  # noqa: F811
    exercise(engine, heim.HeimTests, case)
