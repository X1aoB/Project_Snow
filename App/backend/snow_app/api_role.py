"""Let the API's own database role sign in. The release runner runs this as the owner after every migration.

Migration 0017 created ``project_snow_api``, which may only read and write rows. From 2.0.0 the API connects as
that role, and only the owner runs migrations and appoints the admin. The password reaches PostgreSQL only as a
SCRAM verifier computed here, so neither the statement nor a server log line ever holds it.

    PUBLIC_DATABASE_URL_FILE=<owner DSN file> PUBLIC_DATABASE_PASSWORD_FILE=<role password file> \\
        python -m backend.snow_app.api_role
"""
from __future__ import annotations

import sys

import psycopg
from psycopg import sql

from migrations.secret_config import load_required_secret

ROLE = "project_snow_api"


def check_password(password: str) -> str:
    if len(password.encode()) < 32 or any(character.isspace() for character in password):
        raise ValueError("The API database password must be one token of at least 32 bytes.")
    return password


def allow_sign_in(owner_url: str, password: str, role: str = ROLE) -> None:
    """Give the role this password and let it sign in. Safe to repeat; a missing role means migrations did not run."""
    password = check_password(password)
    with psycopg.connect(owner_url.replace("postgresql+psycopg://", "postgresql://", 1), autocommit=True) as db:
        if db.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone() is None:
            raise RuntimeError("The API database role is missing; run the migrations first.")
        verifier = db.pgconn.encrypt_password(password.encode(), role.encode(), b"scram-sha-256").decode("ascii")
        db.execute(sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(sql.Identifier(role), sql.Literal(verifier)))


def main() -> int:
    try:
        allow_sign_in(load_required_secret("PUBLIC_DATABASE_URL"), load_required_secret("PUBLIC_DATABASE_PASSWORD"))
    except (RuntimeError, ValueError) as error:
        print(f"API database role not ready: {error}", file=sys.stderr)
        return 1
    except psycopg.Error as error:
        # Only the kind of failure: a connection error can name the host and the user.
        print(f"API database role not ready: {type(error).__name__}", file=sys.stderr)
        return 1
    print("API database role ready")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
