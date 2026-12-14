"""The API's own database role, on real PostgreSQL: the owner lets it sign in, and it can only read and write rows."""
from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from backend.snow_app import api_role
from tests.test_postgres_integration import database, migrate  # noqa: F401

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="TEST_POSTGRES_URL required")
PASSWORD = "synthetic-api-role-password-" + "x" * 16  # a fixture, never a real credential


def test_the_owner_lets_the_api_role_sign_in_and_it_cannot_touch_the_schema(database):  # noqa: F811
    migrate(database)
    with database.connect() as db:
        schema = db.execute(text("SELECT current_schema()")).scalar_one()
    owner = os.environ["TEST_POSTGRES_URL"]
    api_role.allow_sign_in(owner, PASSWORD)
    api_role.allow_sign_in(owner, PASSWORD)  # every staging runs it again
    with database.connect() as db:
        login, verifier = db.execute(text(
            "SELECT rolcanlogin, rolpassword FROM pg_authid WHERE rolname = :role"), {"role": api_role.ROLE}).one()
    # Only a SCRAM verifier reached the server, never the password itself.
    assert login and verifier.startswith("SCRAM-SHA-256$") and PASSWORD not in verifier
    engine = create_engine(make_url(owner).set(username=api_role.ROLE, password=PASSWORD),
                           connect_args={"options": f"-c search_path={schema},public"})
    try:
        with engine.connect() as db:
            assert db.execute(text("SELECT current_user")).scalar_one() == api_role.ROLE
            assert db.execute(text("SELECT count(*) FROM public_rate_limit")).scalar_one() == 0
            for statement in ("CREATE TABLE intruder (value integer)", "UPDATE alembic_version SET version_num = version_num",
                              "INSERT INTO acct_admin SELECT * FROM acct_admin", "DROP TABLE public_rate_limit"):
                with pytest.raises(DBAPIError):
                    db.execute(text(statement))
                db.rollback()
    finally:
        engine.dispose()


def test_a_weak_password_or_a_missing_role_changes_nothing(database):  # noqa: F811
    owner = os.environ["TEST_POSTGRES_URL"]
    for weak in ("short", "x" * 31, "a" * 20 + " " + "b" * 20):
        with pytest.raises(ValueError):
            api_role.allow_sign_in(owner, weak)
    with pytest.raises(RuntimeError, match="missing"):
        api_role.allow_sign_in(owner, PASSWORD, role="project_snow_role_that_does_not_exist")
