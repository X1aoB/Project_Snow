"""Optional isolated process for the same private console. Never imported by public_main."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from ..config import PublicSettings
from ..public_store import PublicStore
from . import admin

_ERROR = "Private moderation requires the scoped account configuration and restricted API role."


def _configuration(settings):
    if not (settings.accounts_v1 and settings.world_circle_v1 and settings.world_review_v1
            and not settings.world_direct_v1
            and settings.account_keys and not settings.admin_token and not settings.allow_insecure_dev):
        raise RuntimeError(_ERROR)
    url = make_url(settings.database_url)
    if (url.drivername != "postgresql+psycopg" or url.username != "project_snow_api"
            or not url.password or not url.host or not url.database or url.query):
        raise RuntimeError(_ERROR)
    return url


def _verify_role(engine):
    # No grants, migrations, or retries here. Even a misplaced DSN cannot
    # start a persistent process with the ability to appoint its own operator.
    with engine.connect() as connection:
        allowed = connection.scalar(text("""
            SELECT current_user='project_snow_api'
              AND has_table_privilege('acct_world_reviewer','SELECT')
              AND NOT has_table_privilege('acct_world_reviewer','INSERT,UPDATE,DELETE,TRUNCATE')
              AND NOT has_table_privilege('acct_admin','INSERT,UPDATE,DELETE,TRUNCATE')
              AND has_table_privilege('acct_world_review_access','UPDATE')
        """))
        if allowed is not True:
            raise RuntimeError(_ERROR)


def _deny(_request):
    raise HTTPException(403)


def create():
    """Uvicorn factory for the opt-in private profile. No feedback endpoints or bearer scheme."""
    try:
        settings = PublicSettings.from_environment()
        url = _configuration(settings)
        engine = create_engine(
            url,
            hide_parameters=True,
            pool_pre_ping=True,
            pool_size=2,
            max_overflow=0,
            pool_timeout=3,
            connect_args={
                "connect_timeout": 3,
                "options": "-c statement_timeout=5000 -c lock_timeout=2000",
            },
        )
    except (OSError, ValueError, SQLAlchemyError):
        raise RuntimeError(_ERROR) from None

    @asynccontextmanager
    async def lifespan(_app):
        try:
            try:
                _verify_role(engine)
            except SQLAlchemyError:
                raise RuntimeError(_ERROR) from None
            yield
        finally:
            engine.dispose()

    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, lifespan=lifespan)
    admin.install(app, settings, PublicStore("", engine=engine), _deny)
    return app
