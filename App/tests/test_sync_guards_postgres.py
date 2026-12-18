"""Real PostgreSQL and the existing restricted API role, never a configured application environment."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
import threading

import pytest
from sqlalchemy import event, text

from backend.snow_app.chat_sync.objects import new_key
from backend.snow_app.chat_sync.records import SyncError
from tests.test_sync_guards import *  # noqa: F403
from tests.test_accounts_sync_postgres import database, engine  # noqa: F401 override the local fixture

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


def test_clear_marks_garbage_in_bounded_statements(sync, account):
    device = Device(sync, account, "first")
    for index in range(64):
        device.push(record(sync, f"row-{index}"))
    count = 0

    def statement(*args):
        nonlocal count
        count += 1

    event.listen(sync.engine, "after_cursor_execute", statement)
    try:
        sync.clear(account, THREAD)
    finally:
        event.remove(sync.engine, "after_cursor_execute", statement)
    with sync.engine.connect() as db:
        assert db.execute(text("SELECT COUNT(*) FROM sync_object WHERE state='garbage'")).scalar_one() == 64
    print("guard-measure clear_statements", count)
    assert count <= 6
