"""Separate worker exercising the same encrypted account rows and paid-attempt ledger as the API."""
import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import UUID, uuid4

from sqlalchemy import text

from backend.snow_app import proactive_message
from backend.snow_app.accounts.keys import KeyRing
from backend.snow_app.accounts.letter_inbox import EVENTS, INBOX
from backend.snow_app.accounts.letter_worker import LetterWorker
from backend.snow_app.accounts.store import AccountStore
from backend.snow_app.public_providers import ProviderRequestError
from backend.snow_app.public_security import verify_state
from backend.snow_app.public_store import PublicStoreUnavailable
from tests.test_accounts_store import NEW_KEY, OLD_KEY, sign_up, stored_text
from tests.test_background_letters import BackgroundFixture


class WorkerFixture(BackgroundFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.line = self.connect(7 * 86_400_000)
        for clock in ("public_store._utcnow", "proactive_store._now", "speech_time.utc_now"):
            self.enterContext(patch("backend.snow_app." + clock, self.accounts.now))
        self.enterContext(patch("backend.snow_app.proactive_message._day",
            lambda: self.accounts.now().astimezone(proactive_message.SITE_TIME).date().isoformat()))
        self.service.chat._default_state = lambda subject: {**verify_state(self.settings, self.state),
            "subject_binding": subject, "schedule_date": proactive_message._day()}
        self.worker = self.new_worker()

    def new_worker(self, *, notify=False):
        return LetterWorker(self.settings, self.accounts, self.app.state.async_store, self.service, notify=notify)

    def query(self, sql):
        with self.accounts._begin() as db:
            return db.execute(text(sql)).all()

    @property
    def record_headers(self):
        return {"X-Snow-Record-Session": self.headers["X-Snow-Record-Session"]}

    async def inbox(self, after=0):
        response = await self.client.get(INBOX, params={"after": after}, headers=self.record_headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()


class WorkerTests(WorkerFixture):
    async def test_worker_passes_only_the_first_day_awarded_by_the_shared_claim(self):
        await self.enable()
        days = []
        claim, generate = self.store.claim_letter, self.service.generate

        def award(*args, **kwargs):
            status, _ = claim(*args, **kwargs)
            return status, kwargs["day"] if not days else None

        async def capture(*args, first_letter_day=None, **kwargs):
            days.append(first_letter_day)
            return await generate(*args, **kwargs)

        day = proactive_message._day()
        with patch.object(self.store, "claim_letter", award), patch.object(self.service, "generate", capture):
            await self.worker.run_once()
            self.clock.pass_time(minutes=30)
            await self.new_worker().run_once()
        self.assertEqual(days, [day, None])
        self.assertEqual(self.model.await_count, 2)

    async def test_offline_restarts_crossing_two_hours_and_no_duplicate_paid_attempts(self):
        await self.enable()
        self.client.cookies.clear()  # the client is not required for any of the following deliveries
        for minutes, total in ((0, 1), (29, 1), (1, 2), (30, 3), (30, 3), (30, 4), (30, 5)):
            self.clock.pass_time(minutes=minutes)
            await asyncio.gather(*(self.new_worker().run_once() for _ in range(4)))
            self.assertEqual(self.model.await_count, total)
        self.assertTrue(all(c.kwargs["max_provider_http_calls"] == 1 for c in self.model.await_args_list))
        rows = self.query("SELECT character_id,status FROM public_proactive_attempt ORDER BY created_at")
        self.assertEqual(len(rows), 5)
        self.assertTrue(all(row.status == "completed" for row in rows))
        self.assertEqual(len({r.character_id for r in rows[:3]}), 3)
        self.assertEqual(len({r.character_id for r in rows[-3:]}), 3)
        self.switch(self.owner)
        items = (await self.inbox())["items"]
        self.assertEqual(len(items), 5)
        self.assertEqual(len({item["event_id"] for item in items}), 5)
        self.assertEqual([item["character_id"] for item in items], [row.character_id for row in rows])
        self.assertFalse(self.query("SELECT * FROM acct_apns_dispatch"))

    async def test_encrypted_delivery_repeatable_cursor_event_routing_and_rotation(self):
        await self.enable()
        await self.worker.run_once()
        await self.stop()
        page = await self.inbox()
        item, = page["items"]
        self.assertEqual(page, await self.inbox())
        self.assertEqual((await self.inbox(item["seq"]))["items"], [])
        self.assertEqual(item["message_id"], "proactive:" + item["request_id"])
        self.assertEqual(UUID(item["event_id"]).version, 4)
        self.assertEqual(item["usage"]["provider_calls"], 1)
        self.assertTrue(item["content_blocks"])
        body = self.model.return_value[0]
        self.assertNotIn(body, stored_text(self.store.engine))
        self.assertNotIn(body, str(self.query("SELECT response_json FROM public_request_cache")))
        self.switch(sign_up(self.accounts))
        self.assertEqual(await self.inbox(), page)
        path = EVENTS + "/" + item["event_id"]
        reply = await self.client.get(path, headers=self.record_headers)
        self.assertEqual(reply.json(), {"event_id": item["event_id"], "kind": "thread", "room": item["character_id"]})
        exact = await self.client.get(path + "?message=1", headers=self.record_headers)
        self.assertEqual(exact.json(), {**reply.json(), "message_id": item["message_id"]})
        self.assertIn("no-store", exact.headers["cache-control"])
        self.assertEqual((await self.client.get(path)).status_code, 409)
        self.switch(sign_up(self.accounts, "separate@example.test"))
        self.assertEqual((await self.inbox())["items"], [])
        for url in (path, path + "?message=1", EVENTS + "/" + str(uuid4()), EVENTS + "/invalid"):
            self.assertEqual((await self.client.get(url, headers=self.record_headers)).status_code, 404)
        self.switch(self.owner)
        rotated = AccountStore(self.accounts.engine, KeyRing({**NEW_KEY, **OLD_KEY}), clock=self.clock)
        self.assertGreater(rotated.reseal(), 0)
        self.assertEqual(rotated.reseal(), 0)
        self.accounts.keys = KeyRing(NEW_KEY)
        self.assertEqual(page, await self.inbox())
        self.clock.pass_time(days=31)
        self.assertEqual(self.accounts.cleanup()["acct_letter_inbox"], 1)

    async def test_only_one_copy_after_a_lost_commit_ack_and_shared_old_limits(self):
        old = await self.approve()
        await self.enable()
        original = self.store.complete_proactive

        def lost(*args, **kwargs):
            original(*args, **kwargs)
            raise PublicStoreUnavailable("synthetic ack loss")

        with patch.object(self.store, "complete_proactive", lost):
            await self.worker.run_once()
        await self.new_worker().run_once()
        message, = (await self.inbox())["items"]
        other = self.other if message["character_id"] == self.actor else self.actor
        response = await self.send({**self.body(old), "character_id": other})
        self.assertEqual(response.json()["detail"]["code"], "letter_cooldown")
        self.assertEqual(self.model.await_count, 1)

    async def test_quiet_hours_stop_worker_but_allow_manual_chat_and_receipt_on_same_line(self):
        hour = self.clock.now.hour
        self.headers["X-Snow-Quiet"] = f"{hour:02}:00-{(hour + 1) % 24:02}:00"
        issued = await self.enable()
        await self.worker.run_once()
        self.model.assert_not_awaited()
        self.assertFalse((await self.inbox())["items"])
        self.assertFalse(self.query("SELECT 1 FROM public_proactive_attempt"))

        body = {"protocol": "public-dialogue-v2", "segment_id": str(uuid4()),
                "chat": {"request_id": str(uuid4()), "provider": "openai", "model": "synthetic",
                         "credential": self.line, "character_id": self.actor, "message": "你好",
                         "state_package": self.state}}
        with patch.object(self.service.chat, "chat", wraps=self.service.chat.chat) as manual:
            for extra in ({}, {"X-Snow-Recovery-Only": "1"}):
                response = await self.client.post("/public/v2/chat/stream", json=body,
                    headers={**self.headers, "X-Snow-Stream-Version": "2", **extra})
                self.assertEqual(response.status_code, 200)
                self.assertTrue("event: done\n" in response.text)
                self.assertEqual(manual.await_count, 1)
        self.assertEqual(await self.status_v2(), issued)
        self.model.assert_not_awaited()
        self.assertFalse(self.query("SELECT 1 FROM public_proactive_attempt"))
        self.clock.pass_time(hours=1)
        await self.new_worker().run_once()
        self.assertEqual(self.model.await_count, 1)
        self.assertEqual(len((await self.inbox())["items"]), 1)

    async def test_overnight_quiet_and_site_day_change_never_reset_frequency(self):
        self.headers["X-Snow-Quiet"] = "22:00-07:00"
        self.clock.now = datetime.now(UTC).replace(hour=15, minute=45, second=0, microsecond=0)
        self.clock.pass_time()
        self.line = self.connect(7 * 86_400_000)
        await self.enable()
        await self.worker.run_once()
        self.clock.pass_time(minutes=20)
        await self.new_worker().run_once()
        self.assertEqual(self.model.await_count, 1)
        self.clock.pass_time(hours=6)
        await self.new_worker().run_once()
        self.clock.pass_time(hours=8)
        await self.new_worker().run_once()
        self.assertEqual(self.model.await_count, 1)
        self.clock.pass_time(hours=1)
        await self.new_worker().run_once()
        self.assertEqual(self.model.await_count, 2)
        self.assertEqual(len({row.schedule_date for row in
                              self.query("SELECT schedule_date FROM public_proactive_attempt")}), 2)

    async def test_timeout_failed_and_lost_owner_count_without_resubmission(self):
        await self.enable()
        self.model.side_effect = TimeoutError("synthetic")
        await self.worker.run_once()
        self.clock.pass_time(minutes=30)
        self.model.side_effect = None
        self.model.return_value = ("", {})
        await self.new_worker().run_once()
        self.clock.pass_time(minutes=30)
        self.model.side_effect = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await self.new_worker().run_once()
        self.clock.pass_time(minutes=1)
        self.new_worker().reconcile()
        self.assertEqual([r.status for r in self.query("SELECT status FROM public_proactive_attempt ORDER BY created_at")],
                         ["unknown", "failed", "unknown"])
        self.assertEqual((await self.inbox())["items"], [])
        self.clock.pass_time(minutes=30)
        await self.new_worker().run_once()
        self.assertEqual(self.store.letter_schedule(self.subject)["remaining"], 0)
        self.assertEqual(self.model.await_count, 3)

    async def test_heartbeat_comes_from_running_worker_and_a_paid_reply_can_span_midnight(self):
        self.running = False
        self.clock.now = (datetime.now(UTC) + timedelta(days=1)).replace(hour=15, minute=59, second=55, microsecond=0)
        self.assertFalse((await self.status_v2())["worker_available"])
        task = asyncio.create_task(self.worker.advertise())
        try:
            await asyncio.sleep(0)
            for _ in range(20):
                if (await self.status_v2())["worker_available"]:
                    break
                await asyncio.sleep(0.02)
            await self.enable()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        async def over_midnight(*args, **kwargs):
            self.clock.pass_time(seconds=10)
            return self.model.return_value

        self.model.side_effect = over_midnight
        await self.worker.run_once()
        self.assertEqual(len((await self.inbox())["items"]), 1)
        self.assertEqual(self.model.await_count, 1)
        self.clock.pass_time(minutes=1)
        self.assertFalse((await self.status_v2())["worker_available"])
        await self.stop()
        self.assertEqual(len((await self.inbox())["items"]), 1)

    async def test_revoke_during_model_does_not_block_manual_chat_or_publish(self):
        await self.enable()
        started, done = asyncio.Event(), asyncio.Event()

        async def generation(*args, **kwargs):
            started.set()
            await done.wait()
            return self.model.return_value

        self.model.side_effect = generation
        task = asyncio.create_task(self.worker.run_once())
        try:
            await asyncio.wait_for(started.wait(), 5)
            gate = self.service.chat.gate
            self.assertEqual(gate.snapshot()["active"], 0)
            self.assertFalse(self.app.state.active_subject_requests)
            await asyncio.wait_for(gate.acquire(), 2)
            gate.release()
            await self.stop()
        finally:
            done.set()
        await task
        self.assertFalse((await self.inbox())["items"])
        self.assertEqual(self.store.letter_schedule(self.subject)["remaining"], 2)
        self.clock.pass_time(hours=3)
        self.assertFalse(await self.worker.run_once())
        self.assertEqual(self.model.await_count, 1)

    async def test_after_admission_recheck_and_provider_refusal_retire_the_grant(self):
        await self.enable()
        old = self.service.generate

        async def before_model(*args, **kwargs):
            await self.stop()
            return await old(*args, **kwargs)

        with patch.object(self.service, "generate", before_model):
            await self.worker.run_once()
        self.model.assert_not_awaited()
        await self.enable()
        self.model.side_effect = ProviderRequestError("provider_credential_rejected", 401)
        self.clock.pass_time(minutes=30)
        await self.worker.run_once()
        self.assertFalse((await self.status_v2())["enabled"])
        self.clock.pass_time(hours=3)
        self.assertFalse(await self.new_worker().run_once())
        self.assertEqual(self.model.await_count, 1)

    async def test_guest_stale_origin_and_closing_account_cannot_read_the_inbox(self):
        await self.enable()
        await self.worker.run_once()
        wrong = {**self.record_headers, "Origin": "https://other.invalid"}
        self.assertEqual((await self.client.get(INBOX, headers=wrong)).status_code, 403)
        self.accounts.close(self.owner.account_id)
        self.assertEqual((await self.client.get(INBOX, headers=self.record_headers)).status_code, 401)
        self.client.cookies.clear()
        self.assertEqual((await self.client.get(INBOX, headers=self.record_headers)).status_code, 401)
