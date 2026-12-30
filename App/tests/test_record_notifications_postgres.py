"""Repeat the notification protocol tests with PostgreSQL and the restricted API role."""
import os

import pytest

from tests.test_record_notifications import *  # noqa: F403

# isort: split
# Use the isolated PostgreSQL fixtures in place of the SQLite site.
from tests.test_accounts_sync_postgres import database, engine, site  # noqa: F401

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="isolated PostgreSQL required")
