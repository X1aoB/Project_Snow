"""The account-only recovery endpoint also works across the additive 0022 migration."""
import os

import pytest

from tests.test_accounts_sync_postgres import database, engine  # noqa: F401
from tests.test_heim_receipt_closed import exercise
from tests.test_postgres_integration import migrate

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="TEST_POSTGRES_URL required")


def test_0021_has_no_receipts_and_no_internal_error(database, tmp_path):
    migrate(database, "20261226_0021")
    exercise(tmp_path, database, before_migration=True)


def test_0023_api_role_can_read_only_its_own_session_receipt(engine, tmp_path):
    exercise(tmp_path, engine)
