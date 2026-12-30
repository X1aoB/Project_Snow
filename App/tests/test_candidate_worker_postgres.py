"""Drive the real candidate worker with only synthetic credentials and an empty, disposable database."""
import asyncio
import json
import os
import secrets
import subprocess
import sys
import tomllib
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from backend.snow_app import api_role
from backend.snow_app.accounts import hosted_letters, letter_worker
from backend.snow_app.accounts.keys import KeyRing
from backend.snow_app.accounts.store import AccountStore
from backend.snow_app.config import PublicSettings
from ops.letter_worker import launch
from tests.test_data_release import _build_fixture
from tests.test_group_postgres import legacy_package, signature  # noqa: F401
from tests.test_postgres_integration import migrate

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="TEST_POSTGRES_URL required")


@pytest.fixture
def isolated(tmp_path):
    # A fresh database isolates the unmodified CLI (no testing search_path in its environment).
    url = make_url(os.environ["TEST_POSTGRES_URL"])
    if url.host not in {"localhost", "127.0.0.1"}:
        pytest.skip("the worker CLI test requires a disposable loopback test cluster")
    data = _build_fixture(tmp_path, "fixture")
    name = "snow_candidate_" + uuid4().hex
    owner = create_engine(url, isolation_level="AUTOCOMMIT")
    with owner.connect() as db:
        db.exec_driver_sql(f'CREATE DATABASE "{name}"')
    database = create_engine(url.set(database=name))
    try:
        migrate(database, "20261216_0020")
        password = secrets.token_urlsafe(32)
        api_role.allow_sign_in(os.environ["TEST_POSTGRES_URL"], password)
        for filename, value in (("password", password), ("state", secrets.token_urlsafe(32)),
                                ("accounts", "test:" + secrets.token_urlsafe(32))):
            (tmp_path / filename).write_text(value, "ascii")
        config = tmp_path / "worker.toml"
        config.write_text(f"""enabled = true
providers = ["openai"]
data_version = "fixture"
data_root = {json.dumps(str(data))}
state_key_id = "fixture"
state_hmac_key_file = {json.dumps(str(tmp_path / "state"))}
account_keys_file = {json.dumps(str(tmp_path / "accounts"))}
https_proxy = "http://localhost:1"
[database]
host = "{url.host}"
port = {url.port or 5432}
name = "{name}"
password_file = {json.dumps(str(tmp_path / "password"))}
[apns]
enabled = false
team_id = ""
key_id = ""
topic = ""
private_key_file = ""
""", encoding="utf-8")
        yield database, config
    finally:
        database.dispose()
        with owner.connect() as db:
            db.exec_driver_sql(f'DROP DATABASE "{name}"')
        owner.dispose()


@pytest.mark.parametrize("legacy_package", ["c2276ec11d6d4090334790d0a4ebdbdd8c7feb0c"], indirect=True)
def test_old_api_then_real_worker_and_heartbeat_then_old_api(isolated, legacy_package, monkeypatch):
    database, config = isolated
    env = launch.environment(tomllib.loads(config.read_text(encoding="utf-8")))

    def invoke(mode):
        return subprocess.run([sys.executable, "-B", "-I", launch.__file__, "--config", config, mode],
                              cwd=launch.APP, env=env, capture_output=True, timeout=45, check=False)

    with patch.dict(os.environ, env, clear=True):
        settings = PublicSettings.from_environment()
        assert settings.app_version == "2.1.0" and hosted_letters.config(settings)["enabled"]
        engine = create_engine(settings.database_url)
        try:
            old = legacy_package.PublicStore("", engine=engine)
            assert old.claim_request("prior", "subject", "hash")[0] == "claimed"
            old.complete_request("prior", {"status": "before"})
            before = signature(database)
            assert invoke("--check").returncode != 0
            migrate(database, "20261226_0023")
            assert invoke("--check").returncode != 0
            migrate(database, "20261226_0024")
            expanded = signature(database)
            assert {name: expanded[name] for name in before} == before
            accounts = AccountStore(engine, KeyRing(settings.account_keys))

            def online():
                with engine.connect() as db:
                    assert db.execute(text("SELECT current_user")).scalar_one() == api_role.ROLE
                    assert db.execute(text("SELECT COUNT(*) FROM acct_letter_grant")).scalar_one() == 0
                    return hosted_letters.available(db, settings, accounts)

            assert invoke("--check").returncode == 0 and not online()
            assert invoke("--once").returncode == 0 and not online()

            async def no_network(*args, **kwargs):
                pytest.fail("empty worker attempted HTTP")

            async def run():
                stop = asyncio.Event()
                task = asyncio.create_task(letter_worker.serve(stop=stop))
                try:
                    async with asyncio.timeout(15):
                        while not online() and not task.done():
                            await asyncio.sleep(0.05)
                    assert online()
                finally:
                    stop.set()
                    await asyncio.wait_for(task, timeout=10)

            monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", no_network)
            asyncio.run(run())
            restored = legacy_package.PublicStore("", engine=engine)
            assert restored.request_result("prior", "subject")["status"] == "before"
            assert restored.claim_request("after", "subject", "hash")[0] == "claimed"
            restored.complete_request("after", {"status": "after"})
        finally:
            engine.dispose()
