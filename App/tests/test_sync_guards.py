"""Storage races on synthetic accounts. Tests are also collected by test_sync_guards_postgres."""
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.snow_app.chat_sync.records import SyncError
from tests.test_accounts_store import accounts, clock, engine  # noqa: F401
from tests.test_chat_sync_store import THREAD, Device, account, objects, record, sync  # noqa: F401


def test_rotating_a_space_mid_upload_cannot_attach_old_ciphertext(sync, account, monkeypatch):
    send = sync.objects.put

    def rotate(key, payload):
        send(key, payload)
        sync.disable(account)
        sync.enable(account)

    with monkeypatch.context() as patch:
        patch.setattr(sync.objects, "put", rotate)
        with pytest.raises(SyncError, match="record_space_changed"):
            Device(sync, account, "first").push(record(sync, "abandoned"))
    assert not sync.pull(account)["blocks"]
    assert sync.usage(account)["used_bytes"] == 0
    Device(sync, account, "second").push(record(sync, "live"))
    assert list(Device(sync, account, "read").pull().texts()) == ["live"]


def test_pull_pages_count_plaintext_and_bound_clears(sync, account):
    device = Device(sync, account, "one")
    for n in range(4):
        device.push(record(sync, f"m{n}", "a" * 600_000))
    page = sync.pull(account)
    assert page["more"] and len(page["blocks"]) == 2
    tail = sync.pull(account, page["cursor"])
    assert not tail["more"] and len(tail["blocks"]) == 2
    for i in range(7):
        sync.clear(account, "thread:extra" + str(i))
    seen = []
    cursor = tail["cursor"]
    for _ in range(4):
        page = sync.pull(account, cursor, limit=2)
        assert page["cursor"] != cursor and len(page["clears"]) <= 2
        cursor = page["cursor"]
        seen.extend(item["stream_id"] for item in page["clears"])
    assert not page["more"] and seen == ["thread:extra" + str(i) for i in range(7)]


def test_cross_account_same_id_never_reads_or_clears_another_space(sync, accounts, account):
    from tests.test_accounts_store import sign_up
    other = sign_up(accounts, "another-fixture@example.test").account_id
    sync.enable(other)
    first, second = Device(sync, account, "one"), Device(sync, other, "two")
    key = str(uuid4())
    first.push(record(sync, "a"), block_id=key)
    second.push(record(sync, "b"), block_id=key)
    first.pull()
    assert sync.pull(other, first.cursor)["reset"]
    with pytest.raises(SyncError, match="record_space_changed"):
        sync.clear(other, THREAD, 0, first.cursor)
    sync.clear(other, THREAD)
    assert list(Device(sync, account, "later").pull().texts()) == ["a"]
    with sync.engine.connect() as connection:
        assert connection.execute(text("SELECT COUNT(*) FROM sync_block")).scalar_one() == 1
