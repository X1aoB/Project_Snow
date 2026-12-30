"""Accounts and sync on real PostgreSQL: the SQLite cases again, then races and old/new/old."""
from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError

from backend.snow_app.accounts.mailer import CodeMailer
from backend.snow_app.accounts.store import AccountError, AccountStore
from backend.snow_app.public_store import PublicStore
from tests.test_account_routes import *  # noqa: F403  every case in these modules runs here too
from tests.test_account_routes import Site, settings_for
from tests.test_accounts_store import *  # noqa: F403
from tests.test_chat_sync_store import *  # noqa: F403
from tests.test_chat_sync_store import THREAD, Device, consistent, record, sign_up
from tests.test_group_postgres import legacy_package, signature  # noqa: F401
from tests.test_postgres_integration import database, migrate  # noqa: F401

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="TEST_POSTGRES_URL required")
ROLE = "project_snow_api"
MAIL_WORKER = "project_snow_feedback_mailer"
LETTER_TABLES = {"acct_letter_grant", "acct_letter_cursor", "acct_letter_inbox", "acct_apns_device", "acct_apns_dispatch",
                 "acct_apns_permit"}
HEIM_TABLES = {"acct_heim_cursor", "acct_heim_entry", "acct_heim_notice", "acct_heim_request"}
HEIM_AUTO_TABLES = {"acct_heim_" + table for table in ("auto", "schedule", "auto_call", "auto_post", "page")}
WORLD_FORUM_TABLES = {"acct_world_" + table for table in (
    "acceptance", "title", "category", "report_category", "penalty", "email_outbox",
)}
WORLD_TABLES = {"acct_world_" + table for table in (
    "cursor", "player", "entry", "path", "like", "block", "notice", "action", "case", "report",
)}
CIRCLE_RETENTION_TABLES = {"acct_heim_favorite", "acct_heim_player_post"}
HEAD_ADDITIONS = (LETTER_TABLES | HEIM_TABLES | HEIM_AUTO_TABLES | WORLD_TABLES | WORLD_FORUM_TABLES
                  | CIRCLE_RETENTION_TABLES | {"acct_heim_grace", "acct_heim_legacy_post",
                                               "acct_world_reviewer", "acct_world_review_access",
                                               "acct_world_mode"})


@pytest.fixture
def engine(database):  # noqa: F811
    """Everything in this module runs as the API's own role, so it also shows that row access is enough."""
    migrate(database)
    with database.connect() as db:
        schema = db.execute(text("SELECT current_schema()")).scalar_one()
    api = create_engine(database.url, connect_args={
        "options": f"-c search_path={schema},public -c role={ROLE} -c statement_timeout=5000 -c lock_timeout=2000"})
    yield api
    api.dispose()


@pytest.fixture
def owner_engine(database):  # noqa: F811
    return database


@pytest.fixture
def site(engine, tmp_path):
    running = Site(settings_for(tmp_path, auto_create_schema=False, database_url=""), PublicStore("", engine=engine))
    with TestClient(running.app):
        yield running


def outcome(call, *args, **kwargs):
    try:
        return call(*args, **kwargs)
    except AccountError as exc:
        return exc.code


def test_parallel_code_requests_leave_only_one_usable_letter(accounts, engine):
    address = "twice@example.test"
    for _ in range(2):
        gate = threading.Barrier(5)

        def issue(_):
            gate.wait(timeout=10)
            return outcome(accounts.start_code, address, mail=True)

        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(issue, range(5)))
        assert results.count("code_too_soon") == 4
        winner, = [code for code in results if not isinstance(code, str)]
        assert accounts.check_registration(address, winner.challenge_id, winner.code)
        with engine.connect() as db:
            assert db.execute(text("SELECT mail_id FROM acct_mail")).scalar_one() == winner.challenge_id
        accounts._clock.pass_time(minutes=1)


def test_parallel_guesses_share_five_attempts(accounts):
    code = accounts.start_code("someone@example.test")
    wrong = f"{(int(code.code) + 1) % 1_000_000:06d}"
    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(lambda _: outcome(accounts.sign_in_with_code, code.challenge_id, wrong, platform="web"),
                                range(20)))
    assert sorted(results) == ["code_expired"] * 15 + ["code_wrong"] * 5


def test_a_code_sent_twice_at_once_signs_up_once_and_signs_in_once(accounts, engine):
    code = accounts.start_code("someone@example.test")
    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(lambda _: outcome(accounts.register, "someone@example.test", "合成名字", "synthetic password 1",
                                                  challenge_id=code.challenge_id, code=code.code, platform="web"), range(5)))
    assert results.count("code_expired") == 4
    accounts._clock.pass_time(minutes=1)
    code = accounts.start_code("someone@example.test")
    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(lambda _: outcome(accounts.sign_in_with_code, code.challenge_id, code.code, platform="web"),
                                range(5)))
    assert results.count("code_expired") == 4
    with engine.connect() as db:
        assert db.execute(text("SELECT COUNT(*) FROM acct_account")).scalar_one() == 1
        assert db.execute(text("SELECT COUNT(*) FROM acct_session")).scalar_one() == 2


def test_one_of_two_people_gets_an_address_and_a_recovery_code_works_once(accounts, engine):
    # 12-09: the address is the one thing two accounts cannot share; the name may repeat.
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: outcome(accounts.register, "same@example.test", "同一个名字", "synthetic password 1",
                                                  check_code=False, platform="web"), range(4)))
    winner, = [result for result in results if result != "email_taken"]
    with engine.connect() as db:
        assert db.execute(text("SELECT COUNT(*) FROM acct_account")).scalar_one() == 1  # losers left nothing
    recovery = accounts.issue_recovery_codes(winner.account_id)[0]
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: outcome(accounts.sign_in_with_recovery_code, recovery, platform="web"), range(4)))
    assert results.count("recovery_code_wrong") == 3


def test_devices_upload_download_and_merge_at_the_same_time(sync, account):
    writers = [Device(sync, account, f"writer-{index}") for index in range(3)]
    reader, finished = Device(sync, account, "reader"), threading.Event()

    def write(device):
        for index in range(25):
            device.push(record(sync, f"{device.name}-{index}", f"第 {index} 条"))

    def upkeep():
        merged, last = 0, False
        while not last:
            last = finished.is_set()  # one more round after the final upload
            merged += sync.maintain()["merged"]
            reader.pull(limit=3)
        return merged

    sync.policy = type(sync.policy)(merge_after_blocks=3)
    with ThreadPoolExecutor(max_workers=4) as pool:
        merging = pool.submit(upkeep)
        try:
            for job in [pool.submit(write, device) for device in writers]:
                job.result()
        finally:
            finished.set()
        assert merging.result() >= 1
    consistent(sync)
    with sync.engine.connect() as db:
        assert db.execute(text("SELECT head_seq FROM sync_space")).scalar_one() == 75  # no position lost or shared
    everything = {key for device in writers for key in device.texts()}
    assert len(everything) == 75
    assert reader.pull().texts().keys() == Device(sync, account, "new").pull().texts().keys() == everything


def test_the_same_block_uploaded_in_parallel_is_stored_once(sync, account):
    message, block = record(sync, "m1"), str(uuid4())
    devices = [Device(sync, account, "laptop") for _ in range(4)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda device: device.push(message, block_id=block), devices))
    assert {result["seq"] for result in results} == {1}
    assert sum(not result["duplicate"] for result in results) == 1


def test_legacy_tables_stay_append_only_and_mail_worker_cannot_read_archives(accounts, engine, owner_engine):
    # Compatibility of the immutable migrations, without loading retired application code.
    owner = sign_up(accounts)
    for table, column in (("vp_history", "delta_micro"), ("vp_payment_event", "gross_micro"), ("vp_refund", "amount_micro"),
                          ("vp_day_close", "closed"), ("vp_transfer", "amount_micro")):
        for statement in (f"UPDATE {table} SET {column}={column}", f"DELETE FROM {table}", f"TRUNCATE {table} CASCADE"):
            with pytest.raises(DBAPIError, match="append only"), owner_engine.begin() as db:
                db.execute(text(statement))
            with pytest.raises(DBAPIError, match="permission denied"), engine.begin() as db:
                db.execute(text(statement))
    for statement in ("DROP TABLE acct_account CASCADE", "ALTER TABLE vp_wallet DROP CONSTRAINT vp_wallet_available_micro_check",
                      "ALTER TABLE vp_history DISABLE TRIGGER USER", "CREATE TABLE mine (id INTEGER)", "CREATE ROLE mine",
                      "UPDATE alembic_version SET version_num='0'",
                      f"INSERT INTO acct_admin (seat,account_id,since_ms) VALUES (1,'{owner.account_id}',0)",
                      "UPDATE acct_admin SET account_id=account_id", "DELETE FROM acct_admin", "COPY acct_account TO PROGRAM 'true'",
                      "SELECT pg_read_file('postgresql.conf')"):
        with pytest.raises(DBAPIError, match="permission denied|must be owner"), engine.begin() as db:
            db.execute(text(statement))
    with engine.connect() as db:
        private = [name for name in inspect(db).get_table_names() if name.startswith(("acct_", "sync_", "vp_"))]
        assert len(private) == 31 + len(HEAD_ADDITIONS)
        assert HEAD_ADDITIONS | {
            "acct_group_speech", "acct_voice", "acct_voice_setting", "acct_voice_dispatch",
        } <= set(private)
        grants = {"r": MAIL_WORKER, "t": "acct_world_email_outbox"}
        for permission in ("SELECT", "DELETE"):
            check = text("SELECT has_table_privilege(:r, :t, :p)")
            assert db.execute(check, {**grants, "p": permission}).scalar_one()
        mutation = text("SELECT has_table_privilege(:r, :t, 'INSERT,UPDATE,TRUNCATE')")
        assert not db.execute(mutation, grants).scalar_one()
        columns = {c["name"] for c in inspect(db).get_columns(grants["t"])
                   if db.execute(text("SELECT has_column_privilege(:r, :t, :c, 'UPDATE')"),
                                 {**grants, "c": c["name"]}).scalar_one()}
        assert columns == {"attempts", "next_ms"}
        for name in set(private) - {"acct_mail", "acct_world_email_outbox"}:
            assert not db.execute(text("SELECT has_table_privilege(:r, :t, 'SELECT,INSERT,UPDATE,DELETE') "
                                       "OR has_any_column_privilege(:r, :t, 'SELECT,INSERT,UPDATE')"), {"r": MAIL_WORKER, "t": name}).scalar_one(), name


def test_the_mail_worker_delivers_codes_with_its_own_role(accounts, database):  # noqa: F811
    with database.connect() as db:
        schema = db.execute(text("SELECT current_schema()")).scalar_one()
    worker = create_engine(database.url, connect_args={"options": f"-c search_path={schema},public -c role={MAIL_WORKER}"})
    letters, refused = [], [OSError("synthetic")]

    def send(letter):
        if refused:
            raise refused.pop()
        letters.append((letter["To"], letter.get_content()))
    try:
        mailer = CodeMailer(AccountStore(worker, accounts.keys, clock=accounts._clock), "code@example.test", send)
        code = accounts.start_code("someone@example.test", mail=True).code
        assert mailer.run_once() and not letters and not mailer.run_once()  # refused once, and not due again yet
        accounts._clock.pass_time(seconds=10)
        assert mailer.run_once() and not mailer.run_once()
        (to, words), = letters
        assert to == "someone@example.test" and code in words
        for statement in ("INSERT INTO acct_mail (mail_id,payload_cipher,key_id,next_ms,expires_ms) VALUES ('a','b','c',0,0)",
                          "UPDATE acct_mail SET payload_cipher=''", "SELECT * FROM acct_identity", "SELECT * FROM acct_challenge", "SELECT * FROM acct_voice"):
            with pytest.raises(DBAPIError, match="permission denied"), worker.begin() as db:
                db.execute(text(statement))
    finally:
        worker.dispose()


@pytest.mark.parametrize("legacy_package", ["1f8828b01fbd8e5d3d2225385c69b779e54efd5f"], indirect=True)
def test_200_voice_and_room_preferences_expand_without_touching_accounts(database, legacy_package, clock):  # noqa: F811
    """Run the exact preceding 2.0.0 account store on both sides of 0019 and 0020."""
    from importlib import import_module
    from types import SimpleNamespace
    from backend.snow_app.accounts.keys import KeyRing

    migrate(database, "20261213_0018")
    schema = signature(database)
    package = legacy_package.__package__
    old_keys = import_module(package + ".accounts.keys").KeyRing(OLD_KEY)  # noqa: F405
    old_type = import_module(package + ".accounts.store").AccountStore
    old = old_type(database, old_keys, clock=clock)
    visitor = sign_up(old)
    user = visitor.account_id
    shelf = old.put_voice(user, api_key="synthetic-separate", lifetime_ms=86400000)
    migrate(database, "20261216_0019")
    assert old.resolve(visitor.token) and old.voice(user) == shelf
    current = AccountStore(database, KeyRing(OLD_KEY), clock=clock)  # noqa: F405
    assert current.voice(user) == shelf and current.voice_setting(user)["enabled"] is None
    current.set_voice_setting(user, True, 0)

    migrate(database, "20261216_0020")
    migrate(database)
    expanded = signature(database)
    assert {name: expanded[name] for name in schema} == schema
    assert set(expanded) - set(schema) == {
        "acct_voice_setting", "acct_voice_dispatch", "acct_group_speech",
    } | HEAD_ADDITIONS
    room = str(uuid4())
    current.set_group_speech(user, room, True, False, 120, 0)
    sentence = str(uuid4())
    gate = threading.Barrier(4)

    def speak(_):
        ask = SimpleNamespace(character_id="test", voice_id="synthetic", request_id=sentence,
                              utterance_index=0, delivery_id=str(uuid4()), automatic=True, manual_copy=False,
                              reviewed_attempt="")
        gate.wait(timeout=10)
        return ask.delivery_id, current.reserve_speech(user, ask)

    with ThreadPoolExecutor(max_workers=4) as pool:
        attempts = list(pool.map(speak, range(4)))
    winner, = [attempt for attempt, previous in attempts if not previous]
    assert [previous for _, previous in attempts if previous] == [winner] * 3
    again = old_type(database, old_keys, clock=clock)
    again.cleanup()
    assert again.resolve(visitor.token) and again.voice(user) == shelf
    assert current.voice_setting(user) == {"enabled": True, "revision": 1}
    assert current.group_speech(user, room)[room]["minutes"] == 120
    with database.connect() as db:
        assert db.execute(text("SELECT COUNT(*) FROM acct_voice_dispatch")).scalar_one() == 1


def test_old_releases_keep_working_before_and_after(database, legacy_package, tmp_path, clock):  # noqa: F811
    """Keep the earlier 1.4.1 data migration and rollback path covered."""
    from backend.snow_app.accounts.keys import KeyRing
    from backend.snow_app.chat_sync.objects import DirectoryObjectStore
    from backend.snow_app.chat_sync.store import SyncStore

    migrate(database, "20261205_0013")
    before = signature(database)
    old = legacy_package.PublicStore("", engine=database)
    assert old.claim_request("old-before", "synthetic-subject", "hash")[0] == "claimed"
    old.complete_request("old-before", {"answer": "合成旧回复"})

    migrate(database)
    migrate(database)
    after = signature(database)
    assert {table: after[table] for table in before} == before
    assert set(after) - set(before) == {
        "acct_account", "acct_identity", "acct_password", "acct_passkey", "acct_recovery_code", "acct_session",
        "acct_challenge", "acct_mail", "acct_used_challenge", "acct_consent", "acct_line", "acct_voice", "acct_voice_setting",
        "acct_voice_dispatch", "acct_group_speech", "sync_object", "sync_space",
        "sync_stream", "sync_block", "vp_account_wallet", "vp_refund_request", "vp_day_close", "acct_admin",
        "vp_transfer"} | HEAD_ADDITIONS

    keys = KeyRing(OLD_KEY)  # noqa: F405
    accounts = AccountStore(database, keys, clock=clock)
    sync = SyncStore(database, DirectoryObjectStore(tmp_path / "objects"), keys, clock=clock)
    visitor = sign_up(accounts)
    sync.enable(visitor.account_id)
    laptop = Device(sync, visitor.account_id, "laptop")
    laptop.push(record(sync, "m1"))
    assert PublicStore("", engine=database).request_result("old-before", "synthetic-subject")["answer"] == "合成旧回复"

    # Roll the binary back and keep the schema: the old release serves, cleans up and leaves these rows alone.
    assert old.claim_request("old-after", "synthetic-subject", "hash")[0] == "claimed"
    old.complete_request("old-after", {"answer": "合成回退回复"})
    old.cleanup()
    assert old.request_result("old-after", "synthetic-subject")["answer"] == "合成回退回复"
    assert accounts.resolve(visitor.token)
    assert Device(sync, visitor.account_id, THREAD).pull().texts() == laptop.texts()
