"""Account sync on SQLite and a temporary directory. The PostgreSQL module runs the same cases again."""
from __future__ import annotations

import random
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.snow_app.accounts.keys import KeyRing
from backend.snow_app.accounts.store import AccountError, AccountStore
from backend.snow_app.chat_sync.objects import DirectoryObjectStore, ObjectMissing, new_key
from backend.snow_app.chat_sync.records import MAX_BLOCK_BYTES, SyncError, newer
from backend.snow_app.chat_sync.store import SyncPolicy, SyncStore
from tests.test_accounts_store import NEW_KEY, OLD_KEY, accounts, clock, engine, sign_up  # noqa: F401

THREAD, GROUP = "thread:character_001", "group:synthetic-group"


class Device:
    """The merge rules a browser or phone follows, kept small enough to read."""

    def __init__(self, sync, account, name):
        self.sync, self.account, self.name = sync, account, name
        self.cursor, self.epochs, self.records, self.resets = "", {}, {}, 0

    def push(self, *records, stream=THREAD, block_id=None):
        result = self.sync.push(self.account, self.name, block_id or str(uuid4()), stream, self.epochs.get(stream, 0),
                                list(records))
        self._merge(stream, records)
        return result

    def _merge(self, stream, records):
        held = self.records.setdefault(stream, {})
        for record in records:
            if newer(held.get(record["id"]), record):
                held[record["id"]] = record

    def pull(self, **page):
        while True:
            reply = self.sync.pull(self.account, self.cursor, **page)
            self.resets += reply["reset"]
            for clear in reply["clears"]:
                if clear["epoch"] > self.epochs.get(clear["stream_id"], 0):
                    self.epochs[clear["stream_id"]] = clear["epoch"]
                    held = self.records.get(clear["stream_id"], {})
                    self.records[clear["stream_id"]] = {k: r for k, r in held.items() if r["v"] > clear["cleared_ms"]}
            for block in reply["blocks"]:
                self._merge(block["stream_id"], block["records"])
            self.cursor = reply["cursor"]
            if not reply["more"]:
                return self

    def texts(self, stream=THREAD):
        return {key: record["data"]["text"] for key, record in sorted(self.records.get(stream, {}).items())
                if record["data"] is not None}


@pytest.fixture
def objects(tmp_path):
    return DirectoryObjectStore(tmp_path / "objects")


@pytest.fixture
def sync(engine, objects, clock):  # noqa: F811
    store = SyncStore(engine, objects, KeyRing(OLD_KEY), clock=clock)
    yield store
    consistent(store)


@pytest.fixture
def account(accounts, sync):  # noqa: F811
    account_id = sign_up(accounts).account_id
    sync.enable(account_id)
    return account_id


def consistent(sync):
    """Holds after every test: sizes add up, live objects have one block, and blocks have their bytes."""
    with sync.engine.connect() as db:
        for space in db.execute(text("SELECT account_id,used_bytes,head_seq FROM sync_space")).mappings().all():
            total, top = db.execute(text("SELECT COALESCE(SUM(byte_size),0),COALESCE(MAX(seq),0) FROM sync_block "
                                         "WHERE account_id=:a"), {"a": space["account_id"]}).one()
            assert space["used_bytes"] == total and top <= space["head_seq"]
        live = set(db.execute(text("SELECT object_key FROM sync_object WHERE state='live'")).scalars())
        assert live == set(db.execute(text("SELECT object_key FROM sync_block")).scalars())


def files(objects):
    return sum(path.is_file() for path in objects.root.rglob("*")) if objects.root.exists() else 0


def record(sync, key, body="合成消息", *, age=0):
    return {"id": key, "v": sync.now_ms() - age, "data": {"text": body}}


def gone(sync, key):
    return {"id": key, "v": sync.now_ms(), "data": None}


def refused(code, call, *args, **kwargs):
    with pytest.raises(SyncError) as caught:
        call(*args, **kwargs)
    assert caught.value.code == code


def test_a_new_device_restores_everything_and_then_only_receives_changes(sync, account, clock):  # noqa: F811
    laptop = Device(sync, account, "laptop")
    for index in range(7):
        laptop.push(record(sync, f"m{index}", f"第 {index} 条"))
    laptop.push(record(sync, "g0", "群里的话"), stream=GROUP)
    phone = Device(sync, account, "phone").pull(limit=3)
    assert phone.texts() == laptop.texts() and phone.texts(GROUP) == {"g0": "群里的话"}
    assert sync.pull(account, phone.cursor)["blocks"] == []
    clock.pass_time(minutes=1)
    phone.push(record(sync, "m7", "手机上的话"))
    reply = sync.pull(account, laptop.pull().cursor)
    assert laptop.texts()["m7"] == "手机上的话" and not reply["more"] and not reply["reset"]


def test_pages_are_bounded_by_size_but_always_move_forward(sync, account):
    laptop = Device(sync, account, "laptop")
    for index in range(4):
        laptop.push(record(sync, f"m{index}", random.Random(index).randbytes(3000).hex()))
    first = sync.pull(account, max_bytes=1)
    assert len(first["blocks"]) == 1 and first["more"]
    assert Device(sync, account, "phone").pull(max_bytes=1).texts() == laptop.texts()


def test_stored_objects_and_rows_never_contain_the_text(sync, account, objects, engine):  # noqa: F811
    Device(sync, account, "laptop").push(record(sync, "m1", "SECRET-合成正文"))
    stored = b"".join(path.read_bytes() for path in objects.root.rglob("*") if path.is_file())
    with engine.connect() as db:
        rows = "".join(str(tuple(row)) for table in ("sync_space", "sync_stream", "sync_block", "sync_object")
                       for row in db.execute(text(f"SELECT * FROM {table}")))
    for needle in ("SECRET", "合成正文"):
        assert needle.encode() not in stored and needle not in rows


def test_a_lost_reply_can_be_retried_but_an_id_cannot_be_reused(sync, account, objects):
    laptop, block = Device(sync, account, "laptop"), str(uuid4())
    message = record(sync, "m1")
    first = laptop.push(message, block_id=block)
    assert laptop.push(message, block_id=block) == {"seq": first["seq"], "duplicate": True}
    refused("block_conflict", laptop.push, record(sync, "m1", "别的内容"), block_id=block)
    refused("block_conflict", laptop.push, message, block_id=block, stream=GROUP)
    assert files(objects) == 1


def test_deleted_text_leaves_the_server_and_cannot_come_back(sync, account, objects, clock):  # noqa: F811
    laptop, phone, offline = (Device(sync, account, name) for name in ("laptop", "phone", "offline"))
    message = record(sync, "m1", "要删掉的话")
    laptop.push(message, record(sync, "m2", "留下的话"))
    phone.pull(), offline.pull()
    clock.pass_time(minutes=1)
    phone.push(gone(sync, "m1"))
    clock.pass_time(minutes=1)
    # A device that had not heard edits the message later, and an old upload is retried under a new ID.
    offline.push(record(sync, "m1", "要删掉的话，已收藏"))
    laptop.push(message)
    assert sync.maintain()["merged"] == 1
    clock.pass_time(minutes=11)
    sync.sweep()
    assert files(objects) == 1
    kept = [r for block in sync.pull(account)["blocks"] for r in block["records"]]
    assert sorted((r["id"], r["data"] is None) for r in kept) == [("m1", True), ("m2", False)]
    for device in (laptop, phone, offline, Device(sync, account, "new")):
        assert device.pull().texts() == {"m2": "留下的话"}

    clock.pass_time(minutes=1)
    laptop.push(message)  # late once more, after the merge
    assert sync.maintain()["merged"] == 1 and sync.maintain()["merged"] == 0
    assert "要删掉" not in str(sync.pull(account))


def test_clearing_one_history_reaches_every_device(sync, account, objects, clock):  # noqa: F811
    laptop, phone = Device(sync, account, "laptop"), Device(sync, account, "phone")
    laptop.push(record(sync, "m1")), laptop.push(record(sync, "g1"), stream=GROUP)
    phone.pull()
    clock.pass_time(minutes=1)
    assert sync.clear(account, THREAD) == 1
    refused("stream_cleared", phone.push, record(sync, "late", "清空前写的", age=120_000))
    clock.pass_time(minutes=1)
    unsent = record(sync, "after", "清空后写的")
    phone.records[THREAD]["after"] = unsent
    phone.pull()
    assert phone.texts() == {"after": "清空后写的"} and phone.texts(GROUP) == {"g1": "合成消息"}
    phone.push(unsent)
    assert laptop.pull().texts() == {"after": "清空后写的"}
    assert sync.clear(account, "thread:never_used") == 1 and sync.clear(account, THREAD) == 2
    consistent(sync)
    clock.pass_time(minutes=11)
    sync.sweep()
    assert files(objects) == 1


def test_duplicate_clear_never_deletes_the_next_generation(sync, account, clock):  # noqa: F811
    device = Device(sync, account, "phone")
    device.push(record(sync, "old"))
    cursor = device.pull().cursor
    assert sync.clear(account, THREAD, 0, cursor) == 1
    clock.pass_time(seconds=1)
    device.pull().push(record(sync, "new"))
    head = device.pull().cursor
    before = sync.usage(account)
    assert sync.clear(account, THREAD, 0, cursor) == 1
    assert sync.usage(account) == before
    assert sync.pull(account)["cursor"] == head
    assert Device(sync, account, "new").pull().texts() == {"new": "合成消息"}
    assert sync.clear(account, THREAD, 1, head) == 2
    assert sync.clear(account, THREAD, 0, cursor) == 2


def test_clear_cannot_cross_a_restored_or_recreated_space(sync, account):  # noqa: F811
    old = sync.pull(account)["cursor"]
    sync.disable(account)
    sync.enable(account)
    device = Device(sync, account, "new")
    device.push(record(sync, "kept"))
    current = device.pull().cursor
    for epoch, cursor in ((0, old), (0, current.split(".")[0] + ".999"), (1, current), (0, "invalid")):
        refused("record_space_changed", sync.clear, account, THREAD, epoch, cursor)
    assert sync.pull(account)["cursor"] == current
    assert Device(sync, account, "fresh").pull().texts() == {"kept": "合成消息"}


@pytest.mark.parametrize("seed", range(8))
def test_merging_at_any_moment_leaves_every_device_with_the_same_history(sync, account, clock, seed, monkeypatch):  # noqa: F811
    # Small blocks make groups split often, which is where a wrong position would lose records.
    monkeypatch.setattr("backend.snow_app.chat_sync.store.MAX_BLOCK_BYTES", 400)
    rng = random.Random(seed)
    devices = [Device(sync, account, f"device-{index}") for index in range(4)]
    for step in range(60):
        clock.pass_time(seconds=1)
        device, stream = rng.choice(devices), rng.choice([THREAD, THREAD, GROUP])
        action = rng.random()
        if action < .55:
            known = list(device.records.get(stream, {})) or ["none"]
            keys = {f"{seed}-{step}", rng.choice(known)} if rng.random() < .4 else {f"{seed}-{step}"}
            device.pull()  # learn the epoch
            device.push(*[record(sync, key, f"{step}:" + "字" * rng.randrange(30), age=rng.randrange(3000))
                          for key in sorted(keys - {"none"})], stream=stream)
        elif action < .65 and device.texts(stream):
            device.pull()
            if device.texts(stream):
                device.push(gone(sync, rng.choice(list(device.texts(stream)))), stream=stream)
        elif action < .68:
            sync.clear(account, stream)
        elif action < .85:
            device.pull(limit=rng.choice([1, 2, 50]))
        else:
            sync.compact(account, stream)
            consistent(sync)
    clock.pass_time(hours=2)
    sync.sweep()
    fresh = Device(sync, account, "fresh").pull()
    for stream in (THREAD, GROUP):
        assert all(device.pull().texts(stream) == fresh.texts(stream) for device in devices)
        sync.compact(account, stream)
        assert Device(sync, account, "again").pull().texts(stream) == fresh.texts(stream)
        assert sync.compact(account, stream) == 0


def test_many_small_blocks_are_merged(sync, account, objects, clock):  # noqa: F811
    laptop = Device(sync, account, "laptop")
    for index in range(33):
        laptop.push(record(sync, f"m{index}", f"第 {index} 条"))
    before = sync.usage(account)
    # Replaced objects stay readable for a while: a download may already have their names.
    assert sync.maintain() == {"merged": 1, "postponed": 0, "deleted_objects": 0} and files(objects) == 34
    after = sync.usage(account)
    assert after["used_bytes"] < before["used_bytes"] / 2
    assert [row["records"] for row in after["streams"]] == [row["records"] for row in before["streams"]] == [33]
    clock.pass_time(minutes=11)
    assert sync.maintain() == {"merged": 0, "postponed": 0, "deleted_objects": 33} and files(objects) == 1
    assert Device(sync, account, "phone").pull().texts() == laptop.texts()


def test_limits(sync, account, accounts):  # noqa: F811
    laptop, now = Device(sync, account, "laptop"), sync.now_ms()
    for code, records in (
        ("record_count", []), ("record_count", [record(sync, f"m{index}") for index in range(501)]),
        ("record_invalid", [record(sync, "m1"), record(sync, "m1")]), ("record_invalid", [{"id": "m1", "v": 1}]),
        ("record_invalid", [{"id": "a b", "v": 1, "data": {}}]), ("record_invalid", [{"id": "m1", "v": 1, "data": "x"}]),
        ("record_invalid", [{"id": "m1", "v": True, "data": {}}]), ("record_invalid", ["text"]),
        ("device_clock_ahead", [{"id": "m1", "v": now + 90_000_000, "data": {}}]),
        ("block_too_large", [record(sync, "m1", "字" * (MAX_BLOCK_BYTES // 3))]),
        ("private_field", [{"id": "m1", "v": now, "data": {"nested": [{"apiKey": "synthetic"}]}}]),
        ("private_field", [{"id": "m1", "v": now, "data": {"consent_token": "synthetic"}}]),
    ):
        refused(code, laptop.push, *records)
    refused("stream_invalid", laptop.push, record(sync, "m1"), stream="thread:../x")
    refused("block_invalid", laptop.push, record(sync, "m1"), block_id="not-a-uuid")
    noise = random.Random(0).randbytes(2000).hex()
    for code, policy in (("quota_exceeded", SyncPolicy(account_quota_bytes=3000)),
                         ("sync_full", SyncPolicy(total_limit_bytes=3000))):
        small = SyncStore(sync.engine, sync.objects, sync.keys, policy=policy, clock=sync._clock)
        other = sign_up(accounts, f"{code}@example.test").account_id
        small.enable(other)
        tablet = Device(small, other, "tablet")
        tablet.push(record(sync, "m1", noise))
        refused(code, tablet.push, record(sync, "m2", noise))
        assert tablet.texts().keys() == {"m1"} and small.usage(other)["streams"][0]["records"] == 1
        small.disable(other)
        sync._clock.pass_time(minutes=11)
        small.sweep()
    assert files(sync.objects) == 0  # a foreseeable refusal never reaches the disk


def test_an_interrupted_upload_leaves_nothing_behind(sync, account, objects, clock, monkeypatch):  # noqa: F811
    laptop, message = Device(sync, account, "laptop"), record(sync, "m1")
    with monkeypatch.context() as broken:
        broken.setattr(objects, "put", lambda key, data: (_ for _ in ()).throw(OSError("synthetic disk error")))
        with pytest.raises(OSError):
            laptop.push(message)
    with monkeypatch.context() as broken:
        broken.setattr(sync, "_attach", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("synthetic crash")))
        with pytest.raises(RuntimeError):
            laptop.push(message)
    assert files(objects) == 1 and sync.pull(account)["blocks"] == []
    assert laptop.push(message)["seq"] == 1
    clock.pass_time(hours=2)
    assert sync.sweep() == 0  # both leftovers become garbage now and are deleted after a second delay
    clock.pass_time(minutes=11)
    assert sync.sweep() == 2 and files(objects) == 1
    assert Device(sync, account, "phone").pull().texts() == laptop.texts()


def test_an_upload_that_outlived_its_grace_period_fails_instead_of_pointing_nowhere(sync, account, objects, clock,  # noqa: F811
                                                                                   monkeypatch):
    put = objects.put

    def stalled(key, data):
        put(key, data)
        clock.pass_time(hours=2)
        sync.sweep()

    with monkeypatch.context() as slow:
        slow.setattr(objects, "put", stalled)
        refused("sync_retry", Device(sync, account, "laptop").push, record(sync, "m1"))
    assert sync.pull(account)["blocks"] == []


def test_a_failed_delete_is_tried_again(sync, account, objects, clock, monkeypatch):  # noqa: F811
    Device(sync, account, "laptop").push(record(sync, "m1"))
    sync.clear(account, THREAD)
    clock.pass_time(minutes=11)
    with monkeypatch.context() as broken:
        broken.setattr(objects, "delete", lambda key: (_ for _ in ()).throw(OSError("synthetic disk error")))
        with pytest.raises(OSError):
            sync.sweep()
    assert files(objects) == 1 and sync.sweep() == 1 and files(objects) == 0


def test_a_download_survives_a_merge_that_finishes_first(sync, account, objects, clock, monkeypatch):  # noqa: F811
    laptop = Device(sync, account, "laptop")
    laptop.push(record(sync, "m1")), laptop.push(record(sync, "m2"))
    get, merged = objects.get, []

    def racing(key):
        if not merged:
            merged.append(True)
            sync.compact(account, THREAD)
            clock.pass_time(minutes=11)
            sync.sweep()
        return get(key)

    monkeypatch.setattr(objects, "get", racing)
    assert Device(sync, account, "phone").pull().texts() == laptop.texts()


@pytest.mark.parametrize("meanwhile", ["cleared", "deleted"])
def test_a_change_during_a_merge_is_not_lost(sync, account, objects, monkeypatch, clock, meanwhile):  # noqa: F811
    laptop, put, raced = Device(sync, account, "laptop"), objects.put, []
    laptop.push(record(sync, "m1", "要删掉的话")), laptop.push(record(sync, "m2"))
    clock.pass_time(minutes=1)

    def racing(key, data):
        put(key, data)
        if not raced:
            raced.append(True)
            sync.clear(account, THREAD) if meanwhile == "cleared" else laptop.push(gone(sync, "m1"))

    monkeypatch.setattr(objects, "put", racing)
    if meanwhile == "cleared":
        refused("sync_retry", sync.compact, account, THREAD)
        assert Device(sync, account, "phone").pull().texts() == {}
    else:
        sync.compact(account, THREAD)
        assert "要删掉的话" in str(sync.pull(account))  # merged from what it had read
        assert sync.maintain()["merged"] == 1 and "要删掉的话" not in str(sync.pull(account))


def test_after_a_restore_devices_rebuild_the_server_copy(sync, account, objects, engine):  # noqa: F811
    laptop, phone = Device(sync, account, "laptop"), Device(sync, account, "phone")
    for index in range(4):
        laptop.push(record(sync, f"m{index}"))
    phone.pull()
    with engine.begin() as db:  # the backup predates the last two blocks, and one object is gone
        rows = db.execute(text("SELECT seq,object_key,byte_size FROM sync_block ORDER BY seq")).all()
        db.execute(text("DELETE FROM sync_block WHERE seq>2"))
        for _, key, _ in rows[2:]:
            db.execute(text("DELETE FROM sync_object WHERE object_key=:k"), {"k": key})
        db.execute(text("UPDATE sync_space SET head_seq=2,used_bytes=:n"), {"n": rows[0][2] + rows[1][2]})
    assert sync.pull(account, phone.cursor)["reset"]  # ahead of the server even if nobody ran the repair
    objects.delete(rows[0][1])
    assert sync.after_restore() == {"accounts": 1, "missing_blocks": 1}
    laptop.push(record(sync, "m4")), laptop.push(record(sync, "m5"))  # positions 3 and 4 are used again
    phone.pull()
    assert phone.resets == 1 and phone.texts().keys() == {f"m{index}" for index in range(6)}
    phone.push(*phone.records[THREAD].values())
    assert Device(sync, account, "new").pull().texts() == phone.texts()


def test_damaged_or_swapped_objects_are_reported(sync, account, objects, engine):  # noqa: F811
    laptop = Device(sync, account, "laptop")
    laptop.push(record(sync, "m1")), laptop.push(record(sync, "g1"), stream=GROUP)
    with engine.connect() as db:
        first, second = db.execute(text("SELECT object_key,content_sha256 FROM sync_block ORDER BY seq")).all()
    original = objects.get(first[0])
    objects.put(first[0], original[:-1] + bytes([original[-1] ^ 1]))
    refused("block_damaged", sync.pull, account)
    objects.put(first[0], objects.get(second[0]))  # a valid block, sealed for another place
    with engine.begin() as db:
        db.execute(text("UPDATE sync_block SET content_sha256=:sha WHERE object_key=:k"), {"sha": second[1], "k": first[0]})
    refused("block_damaged", sync.pull, account)
    objects.put(first[0], original)


def test_switching_sync_off_deletes_the_copy_and_old_positions_start_over(sync, account, objects, clock):  # noqa: F811
    laptop = Device(sync, account, "laptop")
    laptop.push(record(sync, "m1"))
    laptop.pull()
    sync.disable(account), sync.disable(account)
    refused("sync_off", sync.pull, account)
    refused("sync_off", laptop.push, record(sync, "m2"))
    clock.pass_time(minutes=11)
    assert sync.sweep() == 1 and files(objects) == 0
    sync.enable(account), sync.enable(account)
    assert laptop.pull().resets == 1
    refused("account_missing", sync.enable, "nobody")


def test_closing_an_account_stops_uploads_and_purging_needs_the_sync_hook(sync, account, accounts, objects, clock):  # noqa: F811
    laptop = Device(sync, account, "laptop")
    laptop.push(record(sync, "m1"))
    accounts.close(account)
    refused("account_closing", laptop.push, record(sync, "m2"))
    assert Device(sync, account, "phone").pull().texts() == {"m1": "合成消息"}  # still downloadable until then
    clock.pass_time(days=8)
    with pytest.raises(AccountError):
        accounts.purge_due()
    assert accounts.profile(account)  # nothing was half-deleted
    assert accounts.purge_due(sync.forget) == 1
    sync.sweep()
    clock.pass_time(minutes=11)
    sync.sweep()
    assert files(objects) == 0
    with sync.engine.connect() as db:
        for table in ("acct_account", "sync_space", "sync_stream", "sync_block", "sync_object"):
            assert db.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one() == 0


def test_replacing_the_host_key_keeps_the_stored_blocks(sync, account, objects, engine, clock):  # noqa: F811
    laptop = Device(sync, account, "laptop")
    laptop.push(record(sync, "m1"))
    both = SyncStore(engine, objects, KeyRing({**NEW_KEY, **OLD_KEY}), clock=clock)
    assert both.reseal() == 1 and both.reseal() == 0
    new = SyncStore(engine, objects, KeyRing(NEW_KEY), clock=clock)
    assert Device(new, account, "phone").pull().texts() == laptop.texts()


def test_accounts_cannot_see_each_other(sync, account, accounts):  # noqa: F811
    other = sign_up(accounts, "other@example.test").account_id
    sync.enable(other)
    block = str(uuid4())
    Device(sync, account, "laptop").push(record(sync, "m1", "一号的话"), block_id=block)
    Device(sync, other, "laptop").push(record(sync, "m1", "二号的话"), block_id=block)
    assert Device(sync, account, "a").pull().texts() == {"m1": "一号的话"}
    assert Device(sync, other, "b").pull().texts() == {"m1": "二号的话"}
    stranger = sync.pull(other)["cursor"]
    assert sync.pull(account, stranger)["reset"]


def test_directory_store_refuses_other_names(objects):
    for key in ("", "../../x", "A" * 40, new_key() + "/"):
        with pytest.raises(ValueError):
            objects.put(key, b"x")
    with pytest.raises(ObjectMissing):
        objects.get(new_key())
    objects.delete(new_key())


def test_store_modules_stay_out_of_the_running_application():
    import subprocess
    import sys
    loaded = subprocess.run([sys.executable, "-c", "import sys, backend.snow_app.public_main; "
                             "print([n for n in sys.modules if n.startswith(('backend.snow_app.accounts', "
                             "'backend.snow_app.chat_sync'))])"], capture_output=True, text=True, check=True)
    assert loaded.stdout.strip().splitlines()[-1] == "[]"
    assert isinstance(AccountStore, type)
