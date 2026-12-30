"""Real PostgreSQL, isolated random schemas; synthetic requests only."""
import asyncio
from copy import deepcopy
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import importlib
import io
import tarfile
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from backend.snow_app.group_contracts import request_hash
from backend.snow_app.public_store import PublicStore
from tests.group_fixtures import Harness, envelope, events, output, utterance, IDS
from tests.test_postgres_integration import database

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="real TEST_POSTGRES_URL required; no SQLite fallback")
BASE = "a75b14340637808919795238b31ea90030521929"


def migrate(engine):
    # The same real migrations, but no CLI logging reconfiguration inside the
    # pytest process. fileConfig() would disable later public privacy log tests.
    config = Config()
    config.set_main_option('script_location', str(Path(__file__).resolve().parents[1] / 'migrations'))
    with engine.begin() as connection:
        config.attributes['connection'] = connection
        command.upgrade(config, 'head')


@pytest.fixture
def legacy_package(tmp_path,monkeypatch,request):
    """Load a prior release and its relative dependencies in a distinct package."""
    root=Path(__file__).resolve().parents[2]
    snapshot=subprocess.check_output(["git","archive",getattr(request, "param", BASE),"App/backend/snow_app"],cwd=root)
    package_name="legacy_snow_"+uuid4().hex
    directory=tmp_path/package_name
    prefix="App/backend/snow_app/"
    with tarfile.open(fileobj=io.BytesIO(snapshot)) as archive:
        for entry in archive:
            # Heim validates the 0024 roster at import. Extract the registry from the same archived revision.
            if entry.isfile() and entry.name.startswith(prefix) and (
                    entry.name.endswith(".py") or entry.name == prefix + "mvp_character_registry.json"):
                path=directory/entry.name.removeprefix(prefix)
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(archive.extractfile(entry).read())
    monkeypatch.syspath_prepend(str(tmp_path))
    module=importlib.import_module(package_name+".public_store")
    try:
        yield module
    finally:
        for name in tuple(sys.modules):
            if name==package_name or name.startswith(package_name+"."):
                sys.modules.pop(name,None)


def signature(engine):
    inspector = inspect(engine)
    return {name: [(c["name"], str(c["type"]), c["nullable"]) for c in inspector.get_columns(name)]
            for name in sorted(inspector.get_table_names())}


def test_group_preserves_141_migrations_and_only_known_additions_follow():
    root = Path(__file__).resolve().parents[2]
    baseline = subprocess.check_output(
        ["git", "ls-tree", "-r", "--name-only", BASE, "--", "App/migrations"], cwd=root
    ).decode().splitlines()
    baseline = sorted(name for name in baseline if name.endswith(".py"))
    current = sorted(p.relative_to(root).as_posix() for p in (root / "App/migrations").rglob("*.py"))
    assert current == sorted(baseline + [
        "App/migrations/versions/20261109_0012_voice_v1.py",
        "App/migrations/versions/20261205_0013_voice_pay.py",
        "App/migrations/versions/20261207_0014_accounts_v1.py",
        "App/migrations/versions/20261207_0015_chat_sync_v1.py",
        "App/migrations/versions/20261208_0016_voice_finance.py",
        "App/migrations/versions/20261208_0017_api_role.py",
        "App/migrations/versions/20261213_0018_voice_collection.py",
        "App/migrations/versions/20261216_0019_voice_settings.py",
        "App/migrations/versions/20261216_0020_group_speech.py",
        "App/migrations/versions/20261226_0021_background_letters.py",
        "App/migrations/versions/20261226_0022_heim_circle.py",
        "App/migrations/versions/20261226_0023_world_circle.py",
        "App/migrations/versions/20261226_0024_apns_permits.py",
        "App/migrations/versions/20261228_0025_heim_auto.py",
        "App/migrations/versions/20261228_0026_world_forum.py",
        "App/migrations/versions/20261228_0027_circle_retention.py",
        "App/migrations/versions/20261229_0028_heim_grace.py",
        "App/migrations/versions/20261229_0029_world_review.py",
        "App/migrations/versions/20261230_0030_world_mode.py",
    ])
    for name in baseline:
        original = subprocess.check_output(["git", "show", BASE + ":" + name], cwd=root)
        assert (root / name).read_bytes().replace(b"\r\n", b"\n") == original.replace(b"\r\n", b"\n"), name


def test_local_postgres_helper_rejects_foreign_or_unowned_cluster(tmp_path):
    app = Path(__file__).resolve().parents[1]
    script = app / "scripts/group_local_postgres.py"
    def invoke(data):
        return subprocess.run([sys.executable, str(script), "stop", "--data-root", str(data)],
                              capture_output=True, text=True)
    # TMP/TEMP may intentionally be inside App/runtime. Use a guaranteed
    # outside-runtime path without creating it or touching any real cluster.
    result = invoke(app / "synthetic-foreign-cluster-not-created")
    assert result.returncode and "private directory in this worktree" in result.stderr
    private = app / "runtime/group-main-pg"
    private.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ownership-check-", dir=private) as directory:
        root = Path(directory)
        (root / "cluster").mkdir()
        result = invoke(root)
        assert result.returncode and "unowned cluster" in result.stderr
        (root / "cluster-owner.json").write_text('{"app":"another-worktree"}', encoding="utf-8")
        result = invoke(root)
        assert result.returncode and "ownership/options mismatch" in result.stderr


def test_two_devices_racing_across_midnight_share_one_group_slot(database):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from backend.snow_app.public_store import RateLimitExceeded

    migrate(database)
    group = str(uuid4())
    store = PublicStore("", engine=database)
    start = Barrier(2)

    def reserve(now):
        start.wait(timeout=12)
        try:
            store.reserve_group_round("synthetic", group, 120, now=now)
            return True
        except RateLimitExceeded:
            return False

    midnight = datetime(2026, 12, 31, tzinfo=UTC)
    with ThreadPoolExecutor(max_workers=2) as pool:
        accepted = list(pool.map(reserve, [midnight - timedelta(seconds=1), midnight]))
    assert sum(accepted) == 1


def test_old_new_old_namespaces_and_schema_unchanged(database,legacy_package):
    migrate(database)
    old = legacy_package.PublicStore("",engine=database); before = signature(database)
    durable_v2 = {}
    with database.connect() as connection:
        head = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        assert head == "20261230_0030"
    assert "public_voice_survey_response" in before
    assert {table for table in before if "group" in table} == {"acct_group_speech"}
    request = envelope(); rid = request["chat"]["request_id"]
    assert old.claim_request(rid, "synthetic-subject", "old-v1-hash")[0] == "claimed"
    old.complete_request(rid, {"answer": "合成旧版单聊", "content_blocks": [{"type": "message", "text": "合成旧版单聊"}]})

    async def case():
        h = Harness(store=PublicStore("", engine=database))
        response = await h.post(request)
        assert events(response)[-1][1]["usage"]["provider_calls"] == 1
        group_result = h.store.lookup_request("group-chat:" + rid, "synthetic-subject", request_hash(request))
        assert group_result[0] == "completed" and len(group_result[1]["_group_blocks"]) == 1
        from tests.test_group_extended_protocol import extended
        upgraded=extended(h,"mentions")
        upgraded["chat"].update(request_id=str(uuid4()),members=IDS[:2],mentions=IDS[:2],mention=IDS[0])
        h.provider.responses += [json.dumps(utterance(cid)) for cid in IDS[:2]]
        result=events(await h.post(upgraded))[-1][1]
        assert result["delivery_version"] == 2 and result["usage"]["provider_calls"] == 2
        durable_v2.update(request_id="group-chat:"+upgraded["chat"]["request_id"],result=result)
        for prefix in ("group-summary:", "chat-summary:", "presence-arrival-v2:"):
            assert h.store.claim_request(prefix + rid, "synthetic-subject", "separate-hash")[0] == "claimed"
            h.store.complete_request(prefix + rid, {"synthetic": True})
        await h.close()
    asyncio.run(case())
    # Roll back the application to the exact old reader/writer, retain schema.
    old_again = legacy_package.PublicStore("",engine=database)
    assert old_again.request_result(rid, "synthetic-subject")["answer"] == "合成旧版单聊"
    assert old_again.request_result("group-chat:" + rid, "synthetic-subject")["protocol"] == "public-group-chat-v1"
    recovered_v2=old_again.request_result(durable_v2["request_id"], "synthetic-subject")
    assert recovered_v2["utterances"]==durable_v2["result"]["utterances"]
    assert recovered_v2["usage"]==durable_v2["result"]["usage"]
    fresh = str(uuid4())
    assert old_again.claim_request(fresh, "synthetic-subject", "old-after-hash")[0] == "claimed"
    old_again.complete_request(fresh, {"answer": "合成回退后单聊"})
    assert old_again.request_result(fresh, "synthetic-subject")["answer"] == "合成回退后单聊"
    assert before == signature(database)


def test_commit_ack_loss_publishes_exact_durable_round_once(database):
    migrate(database)
    async def case():
        h = Harness([output(utterance(gathering=True))], store=PublicStore("", engine=database)); h.fail_commit = "after"
        value = envelope(True)
        response = await h.post(value)
        blocks = [v for k,v in events(response) if k == "committed_block"]
        status, document = h.store.lookup_request("group-chat:" + value["chat"]["request_id"], "synthetic-subject", request_hash(value))
        assert status == "completed" and document["_group_blocks"] == blocks
        assert document["usage"]["provider_calls"] == 1
        assert events(await h.post(value, recovery=True))[-1][1]["idempotent_replay"]
        assert len(h.provider.calls) == 1
        await h.close()
    asyncio.run(case())


def test_commit_failure_never_publishes_or_regenerates(database):
    migrate(database)
    async def case():
        h = Harness(store=PublicStore("", engine=database)); h.fail_commit = "before"
        response = await h.post()
        assert all(k != "committed_block" for k,v in events(response))
        assert events(response)[-1][1]["code"] == "generation_interrupted"
        assert (await h.post(recovery=True)).status_code == 409
        with database.begin() as connection:
            connection.execute(text("UPDATE public_request_leases SET lease_expires_at=:expired"), {"expired": datetime.now(UTC)-timedelta(minutes=1)})
        response = await h.post(recovery=True)
        assert response.status_code == 409 and response.json()["detail"]["code"] == "generation_interrupted"
        assert len(h.provider.calls) == 1
        await h.close()
    asyncio.run(case())


def test_subject_isolation_expiry_and_per_http_daily_budget(database):
    migrate(database)
    async def case():
        h = Harness(["invalid", output()], store=PublicStore("", engine=database))
        await h.post()
        with database.connect() as connection:
            counts = dict(connection.execute(text("SELECT scope,count FROM public_rate_limit WHERE subject_hash='synthetic-subject'")).all())
        assert counts == {"chat_hour": 1, "chat_day": 2}
        response = await h.client.post("/public/v2/group/chat/stream", json=envelope(), headers={"X-Test-Subject": "synthetic-other", "X-Snow-Recovery-Only": "1"})
        assert response.status_code == 409 and "合成角色发言" not in response.text
        with database.begin() as connection:
            connection.execute(text("UPDATE public_request_cache SET expires_at=:expired"), {"expired": datetime.now(UTC)-timedelta(minutes=1)})
        assert (await h.post(recovery=True)).status_code == 410
        assert len(h.provider.calls) == 2
        await h.close()
    asyncio.run(case())
