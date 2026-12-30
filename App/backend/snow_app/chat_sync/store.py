"""Ordered, encrypted copies of a signed-in visitor's records.

Devices keep their complete local history; this is the copy a new device restores from. Uploads and
downloads touch the object store with no transaction open. An object is registered before it is written
and only deleted after it has been marked as garbage, so a crash at any point leaves either a usable
block or something the sweeper removes.
"""
from __future__ import annotations

import hashlib
import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from ..accounts.keys import KeyRing
from ..accounts.letter_inbox import discard as discard_letters
from ..public_store import PublicStoreUnavailable
from .objects import ObjectMissing, ObjectStore, new_key
from .records import (
    MAX_BLOCK_BYTES,
    SpaceKey,
    SyncError,
    check_records,
    check_stream,
    encode_records,
    surviving,
)


@dataclass(frozen=True)
class SyncPolicy:
    account_quota_bytes: int = 50 * 1024**2
    # Every account together, garbage included. Protects the disk the objects share with the site.
    total_limit_bytes: int = 4 * 1024**3
    # An upload that has not finished by now never will.
    pending_grace_ms: int = 60 * 60_000
    # Longer than any download that may still be reading a replaced object.
    garbage_grace_ms: int = 10 * 60_000
    # A stream with more blocks than this is worth merging.
    merge_after_blocks: int = 32


class SyncStore:
    def __init__(self, engine: Engine, objects: ObjectStore, keys: KeyRing, *, policy: SyncPolicy | None = None,
                 clock: Callable[[], datetime] | None = None):
        self.engine = engine
        self.objects = objects
        self.keys = keys
        self.policy = policy or SyncPolicy()
        self._clock = clock or (lambda: datetime.now(UTC))

    def now_ms(self) -> int:
        return int(self._clock().timestamp() * 1000)

    @contextmanager
    def _begin(self) -> Iterator[Connection]:
        try:
            with self.engine.begin() as db:
                yield db
        except IntegrityError:
            raise
        except SQLAlchemyError as exc:
            raise PublicStoreUnavailable("record database operation failed") from exc

    @staticmethod
    def _rows(db: Connection, sql: str, **params):
        return db.execute(text(sql), params).mappings()

    def _space(self, account_id: str) -> tuple[dict, SpaceKey]:
        with self._begin() as db:
            row = self._rows(db, "SELECT * FROM sync_space WHERE account_id=:a", a=account_id).first()
        if row is None or row["mode"] != "server":
            raise SyncError("sync_off")
        return dict(row), SpaceKey(self.keys.open("sync-key", account_id, row["key_id"], row["key_cipher"]))

    def _lock(self, db, account_id: str, now: int):
        """Every change to one account's blocks goes through this row, in one order."""
        row = self._rows(db, "UPDATE sync_space SET updated_ms=:now WHERE account_id=:a RETURNING *",
                         a=account_id, now=now).first()
        if row is None:
            raise SyncError("sync_off")
        return row

    # ---- switching on and off ------------------------------------------------------------------

    def enable(self, account_id: str) -> None:
        now = self.now_ms()
        try:
            with self._begin() as db:
                self._rows(db, "INSERT INTO sync_space (account_id,mode,timeline,key_cipher,key_id,quota_bytes,created_ms,"
                               "updated_ms) VALUES (:a,'server',:timeline,:cipher,:key,:quota,:now,:now) "
                               "ON CONFLICT (account_id) DO NOTHING",
                           a=account_id, timeline=secrets.token_hex(6), key=self.keys.current, now=now,
                           cipher=self.keys.seal("sync-key", account_id, secrets.token_bytes(32)),
                           quota=self.policy.account_quota_bytes)
        except IntegrityError as exc:
            raise SyncError("account_missing") from exc

    def forget(self, db: Connection, account_id: str, *, chat_timeline: str | None = None) -> None:
        """Legacy deletion and account purge include mail. Chat-only deletion names the confirmed space."""
        space = self._rows(db, "UPDATE sync_space SET updated_ms=:now WHERE account_id=:a RETURNING timeline",
                           a=account_id, now=self.now_ms()).first()
        if space is None:
            return
        if chat_timeline is not None and chat_timeline != space["timeline"]:
            raise SyncError("record_space_changed")
        self._discard(db, "account_id=:a", a=account_id)
        if chat_timeline is None:
            discard_letters(db, self.keys, account_id)
        for table in ("sync_stream", "sync_space"):
            self._rows(db, f"DELETE FROM {table} WHERE account_id=:a", a=account_id)

    def disable(self, account_id: str, *, chat_timeline: str | None = None) -> None:
        with self._begin() as db:
            self.forget(db, account_id, chat_timeline=chat_timeline)

    def _discard(self, db, where: str, **params) -> int:
        """Delete blocks and hand their objects to the sweeper. Returns the bytes no longer in use."""
        # The caller holds this account's space lock. Mark and detach in the
        # same transaction, without one database round trip per object.
        self._rows(db, "UPDATE sync_object SET state='garbage',updated_ms=:now WHERE object_key IN "
                       f"(SELECT object_key FROM sync_block WHERE {where})", now=self.now_ms(), **params)
        removed = self._rows(db, f"DELETE FROM sync_block WHERE {where} RETURNING byte_size", **params)
        return sum(row["byte_size"] for row in removed)

    # ---- upload --------------------------------------------------------------------------------

    def _upload(self, sealed: bytes, key: str) -> None:
        with self._begin() as db:
            # Different accounts share this disk. Serialize only reservation,
            # not encryption or object I/O. READ COMMITTED takes a fresh snapshot
            # for the SUM after the previous reservation has committed.
            if db.dialect.name == "postgresql":
                db.execute(text("SELECT pg_advisory_xact_lock(hashtext(current_schema()), "
                                "hashtext('sync_object.total_limit_bytes'))"))
            total = self._rows(db, "SELECT COALESCE(SUM(byte_size),0) AS n FROM sync_object").one()["n"]
            if total + len(sealed) > self.policy.total_limit_bytes:
                raise SyncError("sync_full")
            self._rows(db, "INSERT INTO sync_object (object_key,state,byte_size,updated_ms) VALUES (:k,'pending',:n,:now)",
                       k=key, n=len(sealed), now=self.now_ms())
        self.objects.put(key, sealed)

    def _attach(self, db, account_id, stream_id, seq, sealed, key, *, block_id, fingerprint, origin, count, now):
        if self._rows(db, "UPDATE sync_object SET state='live',updated_ms=:now WHERE object_key=:k AND state='pending' "
                          "RETURNING object_key", k=key, now=now).first() is None:
            raise SyncError("sync_retry")  # swept: the upload stalled past its grace period
        self._rows(db, "INSERT INTO sync_block (account_id,seq,block_id,fingerprint,stream_id,origin,object_key,byte_size,"
                       "record_count,content_sha256,created_ms) "
                       "VALUES (:a,:seq,:id,:mark,:stream,:origin,:key,:size,:count,:sha,:now)",
                   a=account_id, seq=seq, id=block_id, mark=fingerprint, stream=stream_id, origin=origin, key=key,
                   size=len(sealed), count=count, sha=hashlib.sha256(sealed).hexdigest(), now=now)

    def _admit(self, db, space, block_id, fingerprint, stream_id, epoch, size) -> tuple[int | None, int]:
        """Refuse a block, or return its earlier position and when this stream last had a deletion.

        Runs before the upload, so a foreseeable refusal writes nothing, and again under the lock.
        """
        account_id = space["account_id"]
        known = self._rows(db, "SELECT seq,fingerprint FROM sync_block WHERE account_id=:a AND block_id=:id",
                           a=account_id, id=block_id).first()
        if known:
            if known["fingerprint"] != fingerprint:
                raise SyncError("block_conflict")
            return known["seq"], 0
        if self._rows(db, "SELECT status FROM acct_account WHERE account_id=:a", a=account_id).one()["status"] != "active":
            raise SyncError("account_closing")
        stream = self._rows(db, "SELECT epoch,deleted_ms FROM sync_stream WHERE account_id=:a AND stream_id=:s",
                            a=account_id, s=stream_id).first() or {"epoch": 0, "deleted_ms": 0}
        if stream["epoch"] != epoch:
            raise SyncError("stream_cleared")  # pull first: another device cleared this history
        if space["used_bytes"] + size > space["quota_bytes"]:
            raise SyncError("quota_exceeded")
        return None, stream["deleted_ms"]

    def push(self, account_id: str, session_id: str, block_id: str, stream_id: str, epoch: int, records: list) -> dict:
        """Store one block. Repeating a block ID after a lost reply returns the first result."""
        try:
            block_id = str(UUID(str(block_id)))
        except ValueError as exc:
            raise SyncError("block_invalid") from exc
        stream_id, now = check_stream(stream_id), self.now_ms()
        raw = check_records(records, now)
        space, space_key = self._space(account_id)
        key = new_key()
        mark, sealed = space_key.fingerprint(stream_id, raw), space_key.seal(account_id, stream_id, key, raw)
        with self._begin() as db:
            known, _ = self._admit(db, space, block_id, mark, stream_id, epoch, len(sealed))
        if known is not None:
            return {"seq": known, "duplicate": True}
        self._upload(sealed, key)
        with self._begin() as db:
            timeline = space["timeline"]
            space = self._lock(db, account_id, now)
            if space["timeline"] != timeline:
                # Disabled and re-enabled during object I/O. Never attach a
                # block sealed with the previous space's data key.
                raise SyncError("record_space_changed")
            known, last_deletion = self._admit(db, space, block_id, mark, stream_id, epoch, len(sealed))
            if known is not None:
                return {"seq": known, "duplicate": True}
            self._rows(db, "INSERT INTO sync_stream (account_id,stream_id) VALUES (:a,:s) ON CONFLICT DO NOTHING",
                       a=account_id, s=stream_id)
            seq = space["head_seq"] + 1
            self._attach(db, account_id, stream_id, seq, sealed, key, block_id=block_id, fingerprint=mark,
                         origin=session_id, count=len(records), now=now)
            self._rows(db, "UPDATE sync_space SET head_seq=:seq,used_bytes=used_bytes+:n WHERE account_id=:a",
                       a=account_id, seq=seq, n=len(sealed))
            deleted = max((r["v"] for r in records if r["data"] is None), default=0)
            if deleted and stream_id.startswith("thread:"):
                ids = [r["id"].removeprefix("m:proactive:") for r in records
                       if r["data"] is None and r["id"].startswith("m:proactive:")]
                if ids:
                    discard_letters(db, self.keys, account_id, character=stream_id[7:], requests=ids)
            # Deleted text still sits in an older block, or arrived late from a device that had not heard.
            if deleted or min(r["v"] for r in records) <= last_deletion:
                self._rows(db, "UPDATE sync_stream SET stale_seq=:seq,deleted_ms=:d WHERE account_id=:a AND stream_id=:s",
                           a=account_id, s=stream_id, seq=seq, d=max(deleted, last_deletion))
        return {"seq": seq, "duplicate": False}

    def _clear_blocks(self, db, account_id: str, stream_id: str, seq: int) -> None:
        """Advance the locked space and release exactly the bytes removed from this stream."""
        if db.dialect.name == "postgresql":
            # Reuse the deleted rows for both updates. Keep this statement after the
            # space lock and the epoch check so it sees any preceding writer's commit.
            self._rows(db, """
                WITH removed AS (
                    DELETE FROM sync_block WHERE account_id=:a AND stream_id=:s
                    RETURNING object_key, byte_size
                ), marked AS (
                    UPDATE sync_object SET state='garbage', updated_ms=:now
                    WHERE object_key IN (SELECT object_key FROM removed)
                )
                UPDATE sync_space SET head_seq=:seq,
                    used_bytes=used_bytes-COALESCE((SELECT SUM(byte_size) FROM removed), 0)
                WHERE account_id=:a
            """, a=account_id, s=stream_id, seq=seq, now=self.now_ms())
            return
        freed = self._discard(db, "account_id=:a AND stream_id=:s", a=account_id, s=stream_id)
        self._rows(db, "UPDATE sync_space SET head_seq=:seq,used_bytes=used_bytes-:n WHERE account_id=:a",
                   a=account_id, seq=seq, n=freed)

    def clear(self, account_id: str, stream_id: str, expected_epoch: int | None = None, cursor: str = "",
              *, letter_through: int | None = None) -> int:
        """Clear one cloud generation. A bounded thread deletion also pins the device's inbox cursor."""
        stream_id, now = check_stream(stream_id), self.now_ms()
        if letter_through is not None and (not stream_id.startswith("thread:") or expected_epoch is None or
                not cursor or type(letter_through) is not int or not 0 <= letter_through < 2**53):
            raise SyncError("invalid_request")
        with self._begin() as db:
            space = self._lock(db, account_id, now)
            if cursor:
                timeline, _, position = cursor.partition(".")
                if timeline != space["timeline"] or not position.isdecimal() or int(position) > space["head_seq"]:
                    raise SyncError("record_space_changed")
            if expected_epoch is not None:
                row = self._rows(db, "SELECT epoch FROM sync_stream WHERE account_id=:a AND stream_id=:s",
                                 a=account_id, s=stream_id).first()
                current = row["epoch"] if row else 0
                if current < expected_epoch:
                    raise SyncError("record_space_changed")
                if current > expected_epoch:
                    # The reply may have been lost. Never delete a newer generation on a retry.
                    return current
            seq = space["head_seq"] + 1
            self._clear_blocks(db, account_id, stream_id, seq)
            # Zero means the device had not acknowledged any mail. Only an
            # older client omitting the field deletes through the current head.
            if stream_id.startswith("thread:") and letter_through != 0:
                result = discard_letters(db, self.keys, account_id, character=stream_id[7:], through=letter_through)
                if letter_through is not None and result["through"] != letter_through:
                    # An impossible future cursor (e.g. after a restore) must
                    # roll back both deletions rather than expand their scope.
                    raise SyncError("record_space_changed")
            epoch = self._rows(db, "INSERT INTO sync_stream (account_id,stream_id,epoch,cleared_seq,cleared_ms) "
                                   "VALUES (:a,:s,1,:seq,:now) ON CONFLICT (account_id,stream_id) DO UPDATE SET "
                                   "epoch=sync_stream.epoch+1,cleared_seq=EXCLUDED.cleared_seq,"
                                   "cleared_ms=EXCLUDED.cleared_ms,deleted_ms=0,stale_seq=0 RETURNING epoch",
                               a=account_id, s=stream_id, seq=seq, now=now).one()["epoch"]
        return epoch

    # ---- download ------------------------------------------------------------------------------

    def notification_head(self, account_id: str, session_id: str, now_ms: int) -> str:
        """Recheck login, opt-in and the head in one read after potentially slow object I/O."""
        with self._begin() as db:
            row = self._rows(db, """SELECT a.status,c.mode,c.timeline,c.head_seq
                FROM acct_session s JOIN acct_account a ON a.account_id=s.account_id
                LEFT JOIN sync_space c ON c.account_id=a.account_id
                WHERE s.account_id=:a AND s.session_id=:s AND s.expires_ms>:now""",
                a=account_id, s=session_id, now=now_ms).first()
        if row is None:
            raise SyncError("session_expired")
        if row["status"] != "active":
            raise SyncError("account_closing")
        if row["mode"] != "server":
            raise SyncError("sync_off")
        return f"{row['timeline']}.{row['head_seq']}"

    def pull(self, account_id: str, cursor: str = "", *, limit: int = 50, max_bytes: int = 1_500_000,
             require_known: bool = False) -> dict:
        """Changes after ``cursor``, oldest first, bounded by clear count, block count and both sizes.

        ``reset`` means the cursor belongs to another timeline: the device starts over and uploads
        whatever it still holds, which is how the server copy recovers after a restore.
        """
        for attempt in (1, 2):
            space, space_key = self._space(account_id)
            timeline, _, position = str(cursor or "").partition(".")
            known = timeline == space["timeline"] and position.isdecimal() and int(position) <= space["head_seq"]
            if require_known and not known:
                # Background notification reads may never bootstrap a device
                # or replay another timeline's history, even after a restore.
                return {"reset": True, "more": False, "clears": [], "blocks": [], "cursor": cursor}
            after, head = int(position) if known else 0, space["head_seq"]
            with self._begin() as db:
                clears = self._rows(db, "SELECT stream_id,epoch,cleared_ms,cleared_seq FROM sync_stream WHERE account_id=:a "
                                        "AND cleared_seq>:after AND cleared_seq<=:head ORDER BY cleared_seq LIMIT :n",
                                    a=account_id, after=after, head=head, n=limit + 1).all()
                if len(clears) > limit:
                    head = clears[limit - 1]["cleared_seq"]
                rows = self._rows(db, "SELECT seq,stream_id,origin,object_key,byte_size,content_sha256 FROM sync_block "
                                      "WHERE account_id=:a AND seq>:after AND seq<=:head ORDER BY seq LIMIT :n",
                                  a=account_id, after=after, head=head, n=limit + 1).all()
            blocks, stored, decoded = [], 0, 0
            try:
                for row in rows[:limit]:
                    stored += row["byte_size"]
                    if blocks and stored > max_bytes:
                        break
                    records = self._read(account_id, row, space_key)
                    decoded += len(encode_records(records))
                    if blocks and decoded > max_bytes:
                        break
                    blocks.append({"stream_id": row["stream_id"], "origin": row["origin"], "records": records})
            except ObjectMissing:
                if attempt == 1:
                    continue  # merged and swept while this reply was being built
                raise SyncError("block_damaged") from None
            # A page can end at a block or at a clear. Never acknowledge an
            # unseen block, skip a clear or strand a final clears-only page.
            through = rows[len(blocks) - 1]["seq"] if len(rows) > len(blocks) else head
            delivered = [{"stream_id": row["stream_id"], "epoch": row["epoch"], "cleared_ms": row["cleared_ms"]}
                         for row in clears if row["cleared_seq"] <= through]
            return {"reset": bool(cursor) and not known, "more": through < space["head_seq"], "clears": delivered,
                    "blocks": blocks, "cursor": f"{space['timeline']}.{through}"}
        raise AssertionError("unreachable")

    def _read(self, account_id, row, space_key: SpaceKey) -> list[dict]:
        sealed = self.objects.get(row["object_key"])
        if hashlib.sha256(sealed).hexdigest() != row["content_sha256"]:
            raise SyncError("block_damaged")
        return space_key.open(account_id, row["stream_id"], row["object_key"], sealed)

    def usage(self, account_id: str) -> dict:
        space, _ = self._space(account_id)
        with self._begin() as db:
            streams = [dict(row) for row in self._rows(
                db, "SELECT stream_id,SUM(byte_size) AS bytes,SUM(record_count) AS records,MAX(created_ms) AS updated_ms "
                    "FROM sync_block WHERE account_id=:a GROUP BY stream_id ORDER BY stream_id", a=account_id)]
        return {"used_bytes": space["used_bytes"], "quota_bytes": space["quota_bytes"], "streams": streams,
                "timeline": space["timeline"]}

    # ---- upkeep --------------------------------------------------------------------------------

    def compact(self, account_id: str, stream_id: str) -> int:
        """Merge neighbouring blocks and drop deleted or replaced versions. Returns the bytes saved.

        A merged block takes the position of its last member. A device that already passed that position
        has seen every member; any other device receives the whole merged block, and merging is idempotent.
        """
        stream_id = check_stream(stream_id)
        _, space_key = self._space(account_id)
        with self._begin() as db:
            rows = self._rows(db, "SELECT * FROM sync_block WHERE account_id=:a AND stream_id=:s ORDER BY seq",
                              a=account_id, s=stream_id).all()
        if not rows:
            return 0
        try:
            blocks = [self._read(account_id, row, space_key) for row in rows]
        except ObjectMissing:
            raise SyncError("sync_retry") from None
        plan = []
        for row, before, kept in zip(rows, blocks, surviving(blocks), strict=True):
            raw = encode_records(kept)
            if plan and plan[-1]["size"] + len(raw) <= MAX_BLOCK_BYTES:
                group = plan[-1]
            else:
                group = {"members": [], "records": [], "size": 0, "changed": False}
                plan.append(group)
            group["changed"] |= bool(group["members"]) or len(kept) != len(before)
            group["members"].append(row)
            group["records"] += kept
            group["size"] += len(raw)
        for group in plan:
            if group["changed"] and group["records"]:
                raw, group["key"] = encode_records(group["records"]), new_key()
                group["mark"] = space_key.fingerprint(stream_id, raw)
                group["sealed"] = space_key.seal(account_id, stream_id, group["key"], raw)
                self._upload(group["sealed"], group["key"])
        now, saved = self.now_ms(), 0
        with self._begin() as db:
            self._lock(db, account_id, now)
            current = {row["object_key"] for row in self._rows(
                db, "SELECT object_key FROM sync_block WHERE account_id=:a AND stream_id=:s", a=account_id, s=stream_id)}
            if not {row["object_key"] for row in rows} <= current:
                raise SyncError("sync_retry")  # cleared or merged meanwhile
            for group in plan:
                if not group["changed"]:
                    continue
                for member in group["members"]:
                    saved += self._discard(db, "account_id=:a AND seq=:seq", a=account_id, seq=member["seq"])
                if group["records"]:
                    saved -= len(group["sealed"])
                    self._attach(db, account_id, stream_id, group["members"][-1]["seq"], group["sealed"], group["key"],
                                 block_id=str(uuid4()), fingerprint=group["mark"], origin="merged",
                                 count=len(group["records"]), now=now)
            self._rows(db, "UPDATE sync_space SET used_bytes=used_bytes-:n WHERE account_id=:a", a=account_id, n=saved)
            self._rows(db, "UPDATE sync_stream SET stale_seq=0 WHERE account_id=:a AND stream_id=:s AND stale_seq<=:seen",
                       a=account_id, s=stream_id, seen=rows[-1]["seq"])
        return saved

    def maintain(self, limit: int = 50) -> dict:
        """Periodic upkeep: remove deleted text, merge small blocks, delete unused objects."""
        with self._begin() as db:
            due = self._rows(db, "SELECT account_id,stream_id FROM sync_stream WHERE stale_seq>0 "
                                 "UNION SELECT account_id,stream_id FROM sync_block GROUP BY account_id,stream_id "
                                 "HAVING COUNT(*)>:many AND SUM(byte_size)/COUNT(*)<:small LIMIT :n",
                             many=self.policy.merge_after_blocks, small=MAX_BLOCK_BYTES // 20, n=limit).all()
        merged = postponed = 0
        for row in due:
            try:
                self.compact(row["account_id"], row["stream_id"])
                merged += 1
            except SyncError:
                postponed += 1
        return {"merged": merged, "postponed": postponed, "deleted_objects": self.sweep()}

    def sweep(self) -> int:
        now, deleted = self.now_ms(), 0
        with self._begin() as db:
            # Garbage never becomes live again, so a slow upload fails cleanly instead of losing its object.
            self._rows(db, "UPDATE sync_object SET state='garbage',updated_ms=:now WHERE state='pending' AND updated_ms<=:old",
                       now=now, old=now - self.policy.pending_grace_ms)
            keys = [row["object_key"] for row in self._rows(
                db, "SELECT object_key FROM sync_object WHERE state='garbage' AND updated_ms<=:old ORDER BY updated_ms "
                    "LIMIT 1000", old=now - self.policy.garbage_grace_ms)]
        for key in keys:
            self.objects.delete(key)
            with self._begin() as db:
                self._rows(db, "DELETE FROM sync_object WHERE object_key=:k AND state='garbage'", k=key)
            deleted += 1
        return deleted

    def after_restore(self) -> dict:
        """Run once after restoring the database: positions handed out since the backup are void.

        Blocks whose objects no longer exist are dropped. Devices then start over and upload what they hold.
        """
        with self._begin() as db:
            accounts = [row["account_id"] for row in self._rows(db, "SELECT account_id FROM sync_space ORDER BY account_id")]
        missing = 0
        for account_id in accounts:
            with self._begin() as db:
                rows = self._rows(db, "SELECT seq,object_key FROM sync_block WHERE account_id=:a", a=account_id).all()
            lost = []
            for row in rows:
                try:
                    self.objects.get(row["object_key"])
                except ObjectMissing:
                    lost.append(row["seq"])
            with self._begin() as db:
                self._lock(db, account_id, self.now_ms())
                freed = sum(self._discard(db, "account_id=:a AND seq=:seq", a=account_id, seq=seq) for seq in lost)
                self._rows(db, "UPDATE sync_space SET timeline=:t,used_bytes=used_bytes-:n WHERE account_id=:a",
                           a=account_id, t=secrets.token_hex(6), n=freed)
            missing += len(lost)
        return {"accounts": len(accounts), "missing_blocks": missing}

    def reseal(self, limit: int = 200) -> int:
        """Re-wrap data keys sealed by an older host key; repeat until it returns 0. Blocks are untouched."""
        with self._begin() as db:
            rows = self._rows(db, "SELECT account_id,key_cipher,key_id FROM sync_space WHERE key_id<>:key "
                                  "ORDER BY account_id LIMIT :n", key=self.keys.current, n=limit).all()
            for row in rows:
                data_key = self.keys.open("sync-key", row["account_id"], row["key_id"], row["key_cipher"])
                self._rows(db, "UPDATE sync_space SET key_cipher=:c,key_id=:key WHERE account_id=:a", a=row["account_id"],
                           c=self.keys.seal("sync-key", row["account_id"], data_key), key=self.keys.current)
        return len(rows)
