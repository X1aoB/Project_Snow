"""Recovery failures must not alter the snapshot, drop rows, or print identifying evidence."""
from __future__ import annotations

import hashlib
import json

import pytest
from sqlalchemy import text

from backend.snow_app.accounts.keys import KeyRing, KeyRingError, encode
from backend.snow_app.accounts.store import AccountStore
from backend.snow_app.chat_sync.objects import DirectoryObjectStore
from backend.snow_app.chat_sync.store import SyncStore
from ops import cloud_restore_drill as drill
from tests.test_accounts_store import NEW_KEY, OLD_KEY, Clock, engine, sign_up  # noqa: F401
from tests.test_chat_sync_store import Device, GROUP, record


def sample(engine, root):
    keys = KeyRing(OLD_KEY)
    objects = DirectoryObjectStore(root)
    store = SyncStore(engine, objects, keys)
    accounts = AccountStore(engine, keys, clock=Clock())
    for index in range(2):
        owner = sign_up(accounts, f"drill-{index}@example.test").account_id
        store.enable(owner)
        device = Device(store, owner, "synthetic")
        device.push(record(store, "one"))
        device.push(record(store, "two"))
        store.compact(owner, "thread:character_001")
        device.push(record(store, "group"), stream=GROUP)
        device.push(record(store, "settings"), stream="shared")
        store.clear(owner, "shared")
    # Removed objects may already have been swept by the time Restic reads the files.
    with engine.connect() as db:
        for name in db.execute(text("SELECT object_key FROM sync_object WHERE state='garbage'")).scalars():
            objects.delete(name)
    return keys


def snapshot(root, dump_writer):
    stage = root / "srv/project-snow/backups/staging/recovery-fixture"
    stage.mkdir(parents=True)
    dump = stage / "postgres.dump"
    dump_writer(dump)
    digest = hashlib.sha256(dump.read_bytes()).hexdigest()
    (stage / "postgres.dump.sha256").write_text(digest + "\n", encoding="ascii")
    (stage / "recovery.json").write_text(json.dumps({
        "schema_version": "project-snow-recovery-1", "postgres_dump_sha256": digest
    }), encoding="ascii")
    folder = root / "etc/project-snow/secrets/accounts"
    folder.mkdir(parents=True)
    (folder / "public_account_keys").write_text(",".join(
        f"{name}:{encode(value)}" for name, value in (NEW_KEY | OLD_KEY).items()), encoding="ascii")
    return dump


def test_valid_compacted_blocks_and_rotated_keys(engine, tmp_path):  # noqa: F811
    sample(engine, tmp_path)
    with engine.connect() as db:
        totals = drill.verify_records(db, tmp_path, KeyRing(NEW_KEY | OLD_KEY))
        assert totals["accounts"] == totals["spaces"] == 2
        assert totals["blocks"] == 4 and totals["records"] == 6
        with pytest.raises(KeyRingError):
            drill.verify_records(db, tmp_path, KeyRing(NEW_KEY))


@pytest.mark.parametrize("fault", ["missing", "truncated", "tampered", "swap", "fingerprint", "count",
                                   "size", "state", "unreferenced", "order", "index", "wrong_key"])
def test_no_damaged_snapshot_can_pass(engine, tmp_path, fault):  # noqa: F811
    keys = sample(engine, tmp_path)
    with engine.begin() as db:
        names = db.execute(text("SELECT object_key FROM sync_block")).scalars().all()
        path, second = [tmp_path / name[:2] / name for name in names[:2]]
        blob = path.read_bytes()
        if fault == "missing":
            path.unlink()
        elif fault == "truncated":
            path.write_bytes(blob[:-1])
        elif fault == "tampered":
            path.write_bytes(blob[:-1] + bytes([blob[-1] ^ 1]))
        elif fault == "swap":
            blob = second.read_bytes()
            path.write_bytes(blob)
            db.execute(text("UPDATE sync_block SET byte_size=:size,content_sha256=:digest WHERE object_key=:k"),
                       dict(size=len(blob), digest=hashlib.sha256(blob).hexdigest(), k=names[0]))
            db.execute(text("UPDATE sync_object SET byte_size=:size WHERE object_key=:k"), dict(size=len(blob), k=names[0]))
        elif fault == "wrong_key":
            keys = KeyRing({"synthetic-1": b"!" * 32})
        else:
            db.execute(text({
                "fingerprint": "UPDATE sync_block SET fingerprint='changed'",
                "count": "UPDATE sync_block SET record_count=record_count+1",
                "size": "UPDATE sync_space SET used_bytes=used_bytes+1",
                "state": "UPDATE sync_object SET state='garbage'",
                "unreferenced": "UPDATE sync_object SET state='live'",
                "order": "UPDATE sync_space SET head_seq=0",
                "index": "UPDATE sync_object SET byte_size=byte_size+1",
            }[fault]))
        with pytest.raises((drill.DrillError, KeyRingError, ValueError)):
            drill.verify_records(db, tmp_path, keys)
        assert db.execute(text("SELECT count(*) FROM sync_block")).scalar_one() == 4


def test_digests_required_and_no_private_errors(tmp_path, capsys, monkeypatch):
    (tmp_path / "srv/project-snow/cloud-records").mkdir(parents=True)
    dump = snapshot(tmp_path, lambda path: path.write_bytes(b"PGDMP-example"))
    assert drill.inspect_snapshot(tmp_path)[0] == dump
    dump.write_bytes(b"PGDMP-altered")
    assert drill.main([str(tmp_path), "--pg-bin", str(tmp_path)]) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "dump_digest"
    dump.write_bytes(b"PGDMP-example")
    (dump.parent.parent / "recovery-older").mkdir()
    with pytest.raises(drill.DrillError, match="ambiguous_snapshot"):
        drill.inspect_snapshot(tmp_path)

    def fail(*_):
        raise RuntimeError("synthetic-private-detail")

    monkeypatch.setattr(drill, "drill", fail)
    assert drill.main([str(tmp_path), "--pg-bin", str(tmp_path)]) == 1
    captured = capsys.readouterr()
    assert "private" not in captured.out and not captured.err


def test_hard_link_refused(tmp_path):
    path = tmp_path / "object"
    path.write_bytes(b"synthetic")
    (tmp_path / "elsewhere").hardlink_to(path)
    with pytest.raises(drill.DrillError, match="invalid_file"):
        drill.checked(path)
