"""Deletion must survive cross-device recovery, duplicate requests and an empty inbox."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import create_engine, event, text

from backend.snow_app.accounts.hosted_letters import current
from backend.snow_app.accounts.letter_inbox import EVENTS, INBOX, save
from backend.snow_app.accounts.notifications import PATH as APNS
from backend.snow_app.accounts.runtime import create_local_schema
from backend.snow_app.chat_sync.objects import DirectoryObjectStore
from backend.snow_app.chat_sync.records import SyncError
from backend.snow_app.chat_sync.routes import PREFIX as RECORDS
from backend.snow_app.chat_sync.store import SyncStore
from backend.snow_app.public_store import PublicStore
from tests.test_accounts_store import sign_up
from tests.test_letter_worker import WorkerFixture


class InboxCleanupTests(WorkerFixture):
    async def asyncSetUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.cloud_root = root / "objects"
        if not hasattr(self, "store_engine"):
            # Two simultaneous transactions need separate connections to one
            # real file. The PostgreSQL runner supplies its own isolated engine.
            self.store_engine = create_engine(f"sqlite+pysqlite:///{(root / 'db.sqlite').as_posix()}")
            self.addCleanup(self.store_engine.dispose)
            event.listen(self.store_engine, "connect", lambda db, _: db.execute("PRAGMA foreign_keys=ON"))
            PublicStore("", engine=self.store_engine).create_schema()
            create_local_schema(self.store_engine)
        await super().asyncSetUp()
        await self.enable()
        result = await self.client.post(APNS + "/register", headers=self.headers,
            json={"installation_id": str(uuid4()), "environment": "sandbox", "device_token": uuid4().hex})
        self.assertEqual(result.status_code, 204)
        self.account = self.owner.account_id

    def copies(self, *characters):
        with self.accounts._begin() as db:
            grant = current(db, self.settings, self.accounts, self.account)
            for character in characters:
                payload = SimpleNamespace(request_id=uuid4(), character_id=character,
                                          model="synthetic", provider="openai")
                save(db, self.accounts, grant, payload, {"content_blocks": [], "usage": {}}, notify=True)

    async def clear(self, **body):
        response = await self.client.post(INBOX + "/clear", json=body, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        return response.json()

    async def records(self, action, body, status=200, headers=None):
        response = await self.client.post(RECORDS + action, json=body,
                                          headers=self.headers if headers is None else headers)
        self.assertEqual(response.status_code, status)
        return response.json() if status == 200 else response.json()["detail"]["code"]

    async def test_bounded_clear_preserves_delivery_between_immediate_and_queued_cross_device_clear(self):
        records = (await self.records("/enable", {}))["records"]
        self.assertIs(records["letter_clear_through"], True)
        self.copies(self.actor, self.other)
        before = await self.inbox()
        cutoff = before["high_watermark"]
        stream = "thread:" + self.actor
        pending = {"stream_id": stream, "expected_epoch": 0, "cursor": records["timeline"] + ".0",
                   "letter_through": cutoff}
        self.assertEqual((await self.clear(scope="thread", character_id=self.actor, through=cutoff))["removed"], 1)
        self.copies(self.actor)
        self.switch(sign_up(self.accounts))
        queued = await self.inbox()
        self.assertEqual(len(queued["items"]), 2)
        self.assertGreater(queued["high_watermark"], cutoff)
        self.assertEqual(await self.records("/clear", pending), {"stream_id": stream, "epoch": 1})
        self.assertEqual(await self.inbox(), queued)
        self.copies(self.actor)
        self.switch(self.owner)
        self.assertEqual((await self.records("/clear", pending))["epoch"], 1)
        self.assertEqual(len((await self.inbox())["items"]), 3)
        self.assertEqual(len(self.query("SELECT 1 FROM acct_apns_dispatch")), 3)
        self.assertTrue((await self.status_v2())["enabled"])
        self.model.assert_not_awaited()

    async def test_bounded_clear_and_delivery_in_concurrent_transactions_keep_new_event(self):
        sync = SyncStore(self.accounts.engine, DirectoryObjectStore(self.cloud_root), self.accounts.keys,
                         clock=self.clock)
        sync.enable(self.account)
        cursor = sync.pull(self.account)["cursor"]
        self.copies(self.actor)
        old, = (await self.inbox())["items"]
        barrier = Barrier(2)

        def rendezvous(connection):
            barrier.wait(timeout=10)

        # Both transactions have their own database connection before either
        # can write. Either lock order must yield the same surviving message.
        event.listen(sync.engine, "begin", rendezvous)
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                delivery = pool.submit(self.copies, self.actor)
                clear = pool.submit(sync.clear, self.account, "thread:" + self.actor, 0, cursor,
                                    letter_through=old["seq"])
                delivery.result(timeout=15)
                self.assertEqual(clear.result(timeout=15), 1)
        finally:
            event.remove(sync.engine, "begin", rendezvous)
        new, = (await self.inbox())["items"]
        self.assertGreater(new["seq"], old["seq"])
        notice, = self.query("SELECT event_id FROM acct_apns_dispatch")
        self.assertEqual(notice.event_id, new["event_id"])
        for item, expected in ((old, 404), (new, 200)):
            target = await self.client.get(EVENTS + "/" + item["event_id"], headers=self.record_headers)
            self.assertEqual(target.status_code, expected)

    async def test_zero_never_deletes_unread_mail_and_invalid_or_future_cursors_fail_closed(self):
        records = (await self.records("/enable", {}))["records"]
        pending = {"stream_id": "thread:" + self.actor, "expected_epoch": 0,
                   "cursor": records["timeline"] + ".0", "letter_through": 0}
        self.copies(self.actor)
        unread = await self.inbox()
        for invalid in (None, False, "0", -1, 1.5, 2**53):
            await self.records("/clear", {**pending, "letter_through": invalid}, 422)
        for patch_body in ({"cursor": ""}, {"expected_epoch": None}, {"stream_id": "shared"},
                           {"stream_id": "group:fixture"}):
            await self.records("/clear", {**pending, **patch_body}, 422)
        for headers in ({"Origin": self.headers["Origin"]}, {**self.headers, "X-Snow-Record-Session": str(uuid4())}):
            self.assertEqual(await self.records("/clear", pending, 409, headers), "record_session_changed")
        future = {**pending, "letter_through": unread["high_watermark"] + 1}
        self.assertEqual(await self.records("/clear", future, 409), "record_space_changed")
        self.assertFalse(self.query("SELECT 1 FROM sync_stream"))
        self.assertEqual((await self.records("/clear", pending))["epoch"], 1)
        self.assertEqual(await self.inbox(), unread)
        self.assertEqual(len(self.query("SELECT 1 FROM acct_apns_dispatch")), 1)
        # Older clients never sent a bound. Keep their existing deletion contract.
        await self.records("/clear", {"stream_id": pending["stream_id"]})
        self.assertFalse((await self.inbox())["items"])
        self.assertFalse(self.query("SELECT 1 FROM acct_apns_dispatch"))

    async def test_chat_only_disable_keeps_delivered_letters_dispatch_and_fee_grant_across_devices(self):
        await self.new_worker(notify=True).run_once()
        before = await self.inbox()
        letter, = before["items"]
        permit = await self.status_v2()
        off = {"records": {"enabled": False}}
        self.assertEqual(await self.records("/disable", {"scope": "chat", "timeline": "a" * 12}), off)
        self.assertEqual(await self.inbox(), before)
        records = (await self.records("/enable", {}))["records"]
        self.assertIs(records["chat_only_disable"], True)
        account = (await self.client.get("/public/v2/account", headers=self.headers)).json()
        self.assertEqual(account["records"], records)
        request = {"scope": "chat", "timeline": records["timeline"]}
        stream = "thread:" + letter["character_id"]
        block = {"block_id": str(uuid4()), "stream_id": stream, "epoch": 0, "records": [
            {"id": "m:" + letter["message_id"], "v": self.accounts.now_ms(), "data": {"source": "letter"}}]}
        await self.records("/push", block)
        self.switch(sign_up(self.accounts))
        page = (await self.client.get(RECORDS, headers=self.headers)).json()
        self.assertEqual(len(page["blocks"]), 1)
        self.assertEqual(page["cursor"].partition(".")[0], request["timeline"])
        self.assertEqual(await self.records("/disable", request), off)
        self.assertEqual(await self.records("/disable", request), off)
        for table in ("sync_space", "sync_stream", "sync_block"):
            self.assertFalse(self.query(f"SELECT 1 FROM {table}"))
        self.assertEqual(len(self.query("SELECT 1 FROM sync_object WHERE state='garbage'")), 1)
        self.assertEqual(len(self.query("SELECT 1 FROM acct_apns_dispatch")), 1)
        self.assertEqual(await self.inbox(), before)
        self.assertEqual(await self.status_v2(), permit)
        self.switch(self.owner)
        self.assertEqual(await self.inbox(), before)
        event = await self.client.get(EVENTS + "/" + letter["event_id"], headers=self.record_headers)
        self.assertEqual(event.status_code, 200)

        # A late retry or clear from the old device must not delete the new space.
        fresh = (await self.records("/enable", {}))["records"]
        self.assertNotEqual(fresh["timeline"], request["timeline"])
        reset = (await self.client.get(RECORDS, params={"cursor": page["cursor"]}, headers=self.headers)).json()
        self.assertTrue(reset["reset"])
        self.assertFalse(reset["blocks"])
        await self.records("/push", {**block, "block_id": str(uuid4()), "records": [
            {"id": "new", "v": self.accounts.now_ms(), "data": {"source": "chat"}}]})
        self.assertEqual(await self.records("/disable", request, 409), "record_space_changed")
        stale = {"stream_id": stream, "expected_epoch": 0, "cursor": page["cursor"]}
        self.assertEqual(await self.records("/clear", stale, 409), "record_space_changed")
        current_page = (await self.client.get(RECORDS, headers=self.headers)).json()
        self.assertEqual(current_page["blocks"][0]["records"][0]["id"], "new")
        self.assertEqual(await self.inbox(), before)
        await self.records("/clear", {**stale, "cursor": current_page["cursor"]})
        self.assertFalse((await self.inbox())["items"])
        self.assertFalse(self.query("SELECT 1 FROM acct_apns_dispatch"))
        self.assertEqual(self.model.await_count, 1)

    async def test_chat_only_disable_rejects_ambiguous_stale_or_unconfirmed_requests_and_preserves_legacy(self):
        self.copies(self.actor)
        records = (await self.records("/enable", {}))["records"]
        request = {"scope": "chat", "timeline": records["timeline"]}
        for bad in ({"scope": "chat"}, {"timeline": records["timeline"]}, {**request, "timeline": "old"},
                    {**request, "scope": "all"}, {**request, "account_id": self.account}):
            await self.records("/disable", bad, 422)
        for session in (None, str(uuid4())):
            headers = {"Origin": self.headers["Origin"]}
            if session:
                headers["X-Snow-Record-Session"] = session
            self.assertEqual(await self.records("/disable", request, 409, headers), "record_session_changed")
        self.clock.pass_time(minutes=16)
        self.assertEqual(await self.records("/disable", request, 403), "confirmation_required")
        self.assertEqual(len((await self.inbox())["items"]), 1)
        self.switch(sign_up(self.accounts))
        self.assertEqual(await self.records("/disable", {}), {"records": {"enabled": False}})
        self.assertFalse((await self.inbox())["items"])
        self.assertTrue((await self.status_v2())["enabled"])
        self.model.assert_not_awaited()

    async def test_upload_in_flight_cannot_restore_a_block_or_delete_account_mail_after_reenable(self):
        sync = SyncStore(self.accounts.engine, DirectoryObjectStore(self.cloud_root), self.accounts.keys,
                         clock=self.clock)
        self.copies(self.actor)
        before = await self.inbox()
        sync.enable(self.account)
        expected = sync.usage(self.account)["timeline"]
        upload = sync._upload

        def replace_during_upload(*args):
            upload(*args)
            sync.disable(self.account, chat_timeline=expected)
            sync.enable(self.account)

        deletion = [{"id": "m:" + before["items"][0]["message_id"], "v": self.accounts.now_ms(), "data": None}]
        with patch.object(sync, "_upload", replace_during_upload), self.assertRaisesRegex(SyncError, "record_space_changed"):
            sync.push(self.account, self.owner.session_id, str(uuid4()), "thread:" + self.actor, 0, deletion)
        self.assertEqual(sync.pull(self.account)["blocks"], [])
        self.assertEqual(await self.inbox(), before)

    async def test_clear_one_or_all_preserves_watermark_quota_and_next_delivery(self):
        await self.new_worker(notify=True).run_once()
        self.clock.pass_time(minutes=30)
        await self.new_worker(notify=True).run_once()
        page = await self.inbox()
        first, second = page["items"]
        cutoff = page["high_watermark"]
        self.assertEqual(cutoff, second["seq"])
        self.assertEqual(self.store.letter_schedule(self.subject)["remaining"], 1)
        self.switch(sign_up(self.accounts))
        result = await self.clear(scope="thread", character_id=first["character_id"], through=cutoff)
        self.assertEqual(result, {"removed": 1, "through": cutoff})
        self.assertEqual((await self.inbox())["items"], [second])
        self.assertEqual(len(self.query("SELECT * FROM acct_apns_dispatch")), 1)
        event = await self.client.get(EVENTS + "/" + first["event_id"], headers=self.record_headers)
        self.assertEqual(event.status_code, 404)
        self.assertEqual((await self.clear(scope="all", through=cutoff))["removed"], 1)
        self.assertEqual(await self.inbox(), {"high_watermark": cutoff, "items": [], "more": False})
        self.assertFalse(self.query("SELECT * FROM acct_apns_dispatch"))
        self.assertEqual(self.store.letter_schedule(self.subject)["remaining"], 1)
        self.assertTrue((await self.status_v2())["enabled"])
        self.clock.pass_time(minutes=-3)  # even a backward clock cannot reuse the old position
        self.copies(first["character_id"])
        self.assertEqual((await self.clear(scope="all", through=cutoff))["removed"], 0)
        fresh, = (await self.inbox(cutoff))["items"]
        self.assertGreater(fresh["seq"], cutoff)

    async def test_strict_session_and_scope_and_independent_page_resume(self):
        self.copies(*([self.actor] * 53))
        page = await self.inbox()
        self.assertTrue(page["more"])
        self.assertEqual(len(page["items"]), 50)
        rest = await self.inbox(page["items"][-1]["seq"])
        self.assertEqual(len(rest["items"]), 3)
        self.assertFalse(rest["more"])
        self.assertEqual(rest["items"][-1]["seq"], page["high_watermark"])
        for body in ({}, {"scope": "thread"}, {"scope": "all", "character_id": self.actor},
                     {"scope": "all", "through": True}, {"scope": "all", "through": -1}):
            result = await self.client.post(INBOX + "/clear", json=body, headers=self.headers)
            self.assertEqual(result.status_code, 422)
        self.switch(sign_up(self.accounts, "separate@example.test"))
        self.assertEqual(await self.clear(scope="all"), {"removed": 0, "through": 0})
        self.switch(self.owner)
        self.assertEqual(page, await self.inbox())
        with self.accounts._begin() as db:
            db.execute(text("UPDATE acct_letter_inbox SET payload_cipher='bad' WHERE account_id=:a"),
                       {"a": self.account})
        self.assertEqual((await self.client.get(INBOX, headers=self.record_headers)).status_code, 503)
        self.assertEqual((await self.clear(scope="all"))["removed"], 53)

    async def test_cloud_tombstone_thread_clear_and_delete_never_resurrect_copies(self):
        with TemporaryDirectory() as root:
            sync = SyncStore(self.accounts.engine, DirectoryObjectStore(Path(root)), self.accounts.keys, clock=self.clock)
            sync.enable(self.account)
            self.copies(self.actor, self.actor, self.other)
            one, two, three = (await self.inbox())["items"]
            stream = "thread:" + self.actor
            deletion = [{"id": "m:" + one["message_id"], "v": self.accounts.now_ms(), "data": None}]
            block = str(uuid4())
            for _ in range(2):
                sync.push(self.account, self.owner.session_id, block, stream, 0, deletion)
            self.assertEqual((await self.inbox())["items"], [two, three])
            sync.clear(self.account, stream, expected_epoch=0)
            self.assertEqual((await self.inbox())["items"], [three])
            self.copies(self.actor)
            sync.clear(self.account, stream, expected_epoch=0)
            self.assertEqual(len((await self.inbox())["items"]), 2)
            sync.disable(self.account)
            self.assertFalse((await self.inbox())["items"])
            self.assertTrue((await self.status_v2())["enabled"])
            self.copies(self.other)
            sync.disable(self.account)  # no remaining cloud space, no second clear
            self.assertEqual(len((await self.inbox())["items"]), 1)

    async def test_account_purge_removes_every_inbox_device_and_cursor_row(self):
        self.copies(self.actor)
        self.assert_purged()

    async def test_account_purge_also_removes_independent_mail_after_chat_only_disable(self):
        self.copies(self.actor)
        records = (await self.records("/enable", {}))["records"]
        await self.records("/disable", {"scope": "chat", "timeline": records["timeline"]})
        self.assertEqual(len((await self.inbox())["items"]), 1)
        await self.records("/enable", {})
        self.assert_purged(*self.app.state.before_account_purge)

    def assert_purged(self, *hooks):
        self.accounts.close(self.account)
        self.clock.pass_time(days=8)
        self.assertEqual(self.accounts.purge_due(*hooks), 1)
        for table in ("sync_space", "acct_letter_grant", "acct_letter_cursor", "acct_letter_inbox",
                      "acct_apns_dispatch", "acct_apns_device"):
            self.assertFalse(self.query(f"SELECT * FROM {table}"))
