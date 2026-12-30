"""Real PostgreSQL and the existing restricted API role, never a configured application environment."""
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import event, text

from backend.snow_app.accounts.letter_inbox import save
from backend.snow_app.chat_sync.objects import new_key
from backend.snow_app.chat_sync.records import SyncError
from tests.test_chat_sync_store import THREAD, Device, record
from tests.test_sync_guards import *  # noqa: F403

# isort: split
# Override the SQLite fixture imported with the shared tests.
from tests.test_accounts_sync_postgres import database, engine  # noqa: F401

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="isolated PostgreSQL required")


def test_parallel_reservations_observe_the_same_global_cap(sync):
    sync.policy = replace(sync.policy, total_limit_bytes=120)
    first, other = threading.Event(), threading.Event()

    def synchronize(connection, cursor, statement, params, context, many):
        if "SUM(byte_size)" in statement and "FROM sync_object" in statement:
            if not first.is_set():
                first.set()
                other.wait(.75)
            else:
                other.set()

    def reserve():
        try:
            sync._upload(b"x" * 100, new_key())
            return "reserved"
        except SyncError as exc:
            return exc.code

    event.listen(sync.engine, "after_cursor_execute", synchronize)
    try:
        with ThreadPoolExecutor(2) as workers:
            a = workers.submit(reserve)
            assert first.wait(5)
            b = workers.submit(reserve)
            result = sorted((a.result(), b.result()))
    finally:
        event.remove(sync.engine, "after_cursor_execute", synchronize)
    assert result == ["reserved", "sync_full"]
    with sync.engine.connect() as db:
        assert db.execute(text("SELECT SUM(byte_size) FROM sync_object")).scalar_one() == 100


@pytest.mark.parametrize("expected_epoch", [None, 0])
def test_clear_marks_garbage_in_bounded_statements(sync, account, expected_epoch):
    device = Device(sync, account, "first")
    for index in range(64):
        device.push(record(sync, f"row-{index}"))
    cursor = device.pull().cursor if expected_epoch is not None else ""
    count = 0

    def statement(*args):
        nonlocal count
        count += 1

    event.listen(sync.engine, "after_cursor_execute", statement)
    try:
        assert sync.clear(account, THREAD, expected_epoch, cursor) == 1
    finally:
        event.remove(sync.engine, "after_cursor_execute", statement)
    with sync.engine.connect() as db:
        assert db.execute(text("SELECT COUNT(*) FROM sync_object WHERE state='garbage'")).scalar_one() == 64
    assert sync.usage(account)["used_bytes"] == 0
    print("guard-measure clear_statements", count)
    assert count <= 6


def test_clear_waits_for_delivery_and_a_retry_keeps_the_next_generation(sync, account, accounts):
    device = Device(sync, account, "first")
    device.push(record(sync, "old"))
    cursor = device.pull().cursor
    character = THREAD.removeprefix("thread:")

    def deliver(db, room):
        db.execute(text("SELECT account_id FROM acct_account WHERE account_id=:a FOR UPDATE"), {"a": account})
        grant = SimpleNamespace(line=SimpleNamespace(account_id=account))
        payload = SimpleNamespace(request_id=uuid4(), character_id=room, model="synthetic", provider="openai")
        save(db, accounts, grant, payload, {"content_blocks": [], "usage": {}})
        return str(payload.request_id)

    def copies():
        with sync.engine.connect() as db:
            return set(db.execute(text("SELECT request_id FROM acct_letter_inbox")).scalars())

    with accounts._begin() as db:
        other = deliver(db, "another_room")
    with ThreadPoolExecutor(1) as worker:
        with accounts._begin() as db:
            deliver(db, character)
            clearing = worker.submit(sync.clear, account, THREAD, 0, cursor)
            # Wait for actual contention with this delivery. A foreign key check
            # can wait on the account lock before we reach the inbox cursor.
            deadline = time.monotonic() + 5
            while not db.scalar(text("""SELECT EXISTS (
                SELECT 1 FROM pg_locks WHERE NOT granted AND pg_backend_pid()=ANY(pg_blocking_pids(pid))
            )""")):
                assert not clearing.done() and time.monotonic() < deadline
                time.sleep(.01)
        assert clearing.result(timeout=5) == 1
    assert copies() == {other}

    device.pull().push(record(sync, "new"))
    with accounts._begin() as db:
        fresh = deliver(db, character)
    assert sync.clear(account, THREAD, 0, cursor) == 1
    assert copies() == {other, fresh}
    assert set(Device(sync, account, "reader").pull().texts()) == {"new"}


def test_inbox_failure_rolls_back_blocks_garbage_and_usage(sync, account, monkeypatch):
    Device(sync, account, "first").push(record(sync, "keep"))
    page, usage = sync.pull(account), sync.usage(account)

    def unavailable(*args, **kwargs):
        raise RuntimeError("synthetic inbox failure")

    monkeypatch.setattr("backend.snow_app.chat_sync.store.discard_letters", unavailable)
    with pytest.raises(RuntimeError, match="synthetic inbox failure"):
        sync.clear(account, THREAD, 0, page["cursor"])
    assert sync.pull(account) == page and sync.usage(account) == usage
    with sync.engine.connect() as db:
        assert db.scalar(text("SELECT COUNT(*) FROM sync_object WHERE state='live'")) == 1
