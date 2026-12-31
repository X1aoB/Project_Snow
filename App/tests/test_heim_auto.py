"""Synthetic hosted and browser sessions. Every model and weather request is intercepted."""
import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from sqlalchemy import text

from backend.snow_app.accounts.keys import KeyRing
from backend.snow_app.accounts.routes import DOCUMENTS
from backend.snow_app.accounts.store import DAY_MS
from backend.snow_app.heim_circle import auto_grants as grants
from backend.snow_app.heim_circle import auto_queue as queue
from backend.snow_app.heim_circle import contracts as api
from backend.snow_app.heim_circle import plan, weather
from backend.snow_app.heim_circle.sealing import unseal
from backend.snow_app.heim_circle.store import DAILY, Feed, transact
from backend.snow_app.heim_circle.worker import HeimWorker
from backend.snow_app.public_main import create_app
from backend.snow_app.public_providers import ProviderRequestError, simple_completion
from backend.snow_app.public_security import issue_byok_credential
from backend.snow_app.public_store import PublicStoreUnavailable
from tests import test_heim_routes as heim
from tests.test_accounts_store import NEW_KEY, OLD_KEY, sign_up, stored_text
from tests.test_hosted_letters import HostedFixture

CLOCK = dict(offset=0, quiet_start=1380, quiet_end=480, city="")


def schedule(actor, due, *, post_id=None, comment_id=None, player=False, like=False):
    kind = "like" if like else "reply" if comment_id else "comment" if post_id else "post"
    return dict(kind=kind, character_id=actor, due_ms=due, post_id=post_id, comment_id=comment_id,
                player=player, chain=[], short=False, forced=False, topic="schedule" if not post_id else "")


def generated(prose="一杯热茶刚好。"):
    return json.dumps({"text": prose}, ensure_ascii=False), {
        "prompt_tokens": 24, "completion_tokens": 7, "total_tokens": 31, "provider_calls": 42,
    }


class AutoTests(HostedFixture):
    send = heim.HeimTests.send
    switch = heim.HeimTests.switch
    publish = heim.HeimTests.publish
    comment = heim.HeimTests.comment
    invitation = heim.HeimTests.invitation

    async def asyncSetUp(self):
        def build(settings, *args):
            settings = replace(settings, heim_auto_v1=True, heim_auto_worker_v1=True, weather_v1=True)
            return create_app(settings, *args)

        with patch("tests.test_hosted_letters.create_app", side_effect=build):
            await super().asyncSetUp()
        self.clock.now = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        self.line = self.connect(8 * DAY_MS)
        self.switch(self.owner)
        self.session = self.accounts.resolve(self.owner.token)
        self.auto = self.app.state.heim_auto
        self.worker = HeimWorker(self.auto.settings, self.accounts, self.app.state.async_store, self.service)
        self.service.chat._default_state = lambda subject, schedule_day=None: {"presence": {}}
        self.service.chat.repository.graph_edges.return_value = []
        self.paid = AsyncMock(return_value=generated())
        self.enterContext(patch("backend.snow_app.heim_circle.auto.simple_completion", self.paid))
        self.invited = AsyncMock(return_value=heim.generated())
        self.enterContext(patch("backend.snow_app.heim_circle.generation.simple_completion", self.invited))
        self.city_lookup = weather.current
        self.weather = self.enterContext(patch("backend.snow_app.heim_circle.weather.current",
                                               AsyncMock(return_value="晴，约16℃")))
        self.route = dict(provider="openai", model="synthetic", credential=self.line)

    def tx(self, op, *args):
        return transact(self.accounts, self.session, op, *args)

    def tasks(self):
        return self.tx(lambda feed: [unseal(feed.keys, "schedule", row) for row in feed.query(
            "SELECT * FROM acct_heim_schedule WHERE account_id=:a ORDER BY due_ms,task_id").mappings()])

    def insert(self, *tasks):
        for task in tasks:
            self.tx(queue._queue, task)

    def now(self):
        return self.accounts.now_ms()

    async def consent(self, **changes):
        data = await self.send("auto/status")
        return dict(**self.route, **CLOCK, notice_version=grants.NOTICE, accepted_cost_notice=True,
                    background=False, nonce=data["nonce"]) | changes

    async def enable(self, **changes):
        return await self.send("auto/enable", **await self.consent(**changes))

    async def tick(self, **changes):
        return await self.send("auto/tick", **(self.route | changes))

    def previous_hosting(self):
        # Simulate an upgraded account with its original, still-live hosting consent.
        with self.accounts._begin() as db:
            db.execute(text("""UPDATE acct_consent SET version='2026-12-08'
                WHERE account_id=:a AND document='key_hosting'"""), {"a": self.owner.account_id})
        return {**self.route, "expected_model": self.route["model"],
                "accepted_key_hosting": DOCUMENTS["key_hosting"], "confirmed": True}

    async def hosting(self, body, status=200, **headers):
        reply = await self.client.post("/public/v2/account/line/hosting", json=body,
                                       headers={**self.headers, **headers})
        self.assertEqual(reply.status_code, status)
        if status != 200:
            return reply.json()["detail"]["code"]
        self.assertEqual(set(reply.json()), {"line", "accepted_key_hosting"})
        self.assertEqual(reply.json()["accepted_key_hosting"], DOCUMENTS["key_hosting"])
        return reply.json()["line"]

    async def test_renew_hosting_does_not_enable_or_duplicate_paid_work(self):
        body = self.previous_hosting()
        owner = self.owner.account_id
        before = (await self.client.get("/public/v2/account")).json()
        self.assertFalse(before["accepted"]["key_hosting"])
        self.assertEqual(before["line"]["credential"], self.line)
        old = await self.consent()
        self.assertEqual(await self.send("auto/enable", 409, **old), "key_hosting_required")
        prior = self.accounts.consents(owner)
        renewed = await asyncio.gather(self.hosting(body), self.hosting(body))
        self.assertTrue(all(line == before["line"] for line in renewed))
        prior["key_hosting"].add(DOCUMENTS["key_hosting"])
        self.assertEqual(self.accounts.consents(owner), prior)
        self.assertFalse((await self.send("auto/status"))["enabled"])
        self.assertFalse(self.tasks())
        self.assertEqual(await self.send("auto/enable", 409, **old), "heim_auto_consent_changed")
        await self.send("auto/enable", 422, **await self.consent(accepted_cost_notice=False))
        self.assertTrue((await self.enable())["enabled"])
        grant, tasks = self.tx(grants.load), self.tasks()
        self.clock.pass_time(seconds=1)
        self.assertTrue(await self.hosting(body) == before["line"])
        self.assertEqual(self.tx(grants.load), grant)
        self.assertEqual(self.tasks(), tasks)
        self.assertFalse((await self.send("auto/usage"))["items"])
        self.paid.assert_not_awaited()
        self.weather.assert_not_awaited()

    async def test_renew_hosting_binds_exact_owner_session_line_model_and_document(self):
        body = self.previous_hosting()
        owner = self.owner.account_id
        before = self.accounts.line(owner)
        for bad in ({"confirmed": False}, {"confirmed": "true"}, {"accepted_key_hosting": "2026-12-08"},
                    {"accepted_cost_notice": True}, {"accepted": DOCUMENTS}, {"credential": "not-a-handle"}):
            await self.hosting(body | bad, 422)
        for bad in ({"model": "different"}, {"expected_model": "different"},
                    {"credential": "acct1." + str(uuid4())}, {"provider": "forged"}):
            await self.hosting(body | bad, 409)
        self.assertEqual(await self.hosting(body, 409, **{"X-Snow-Record-Session": "stale"}),
                         "record_session_changed")
        await self.hosting(body, 422, **{"X-Snow-Recovery-Only": "1"})
        self.switch(sign_up(self.accounts, "other-hosting@example.test"))
        await self.hosting(body, 409)
        self.switch(self.owner)
        self.assertEqual(self.accounts.line(owner), before)
        self.assertNotIn(DOCUMENTS["key_hosting"], self.accounts.consents(owner)["key_hosting"])
        self.connect()
        self.assertEqual(await self.hosting(body, 409), "heim_auto_line_changed")
        self.assertNotIn(DOCUMENTS["key_hosting"], self.accounts.consents(owner)["key_hosting"])
        self.paid.assert_not_awaited()

    async def test_renew_hosting_only_fills_an_explicitly_empty_model(self):
        body = self.previous_hosting()
        owner = self.owner.account_id
        self.accounts.choose_model(owner, "")
        self.assertEqual(await self.send("auto/enable", 409, **await self.consent()), "line_model_required")
        await self.hosting(body, 409)
        body["expected_model"] = ""
        self.assertEqual(await self.hosting(body | {"model": ""}, 409), "line_model_required")
        for bad in ("synthetic-tts", " model", "x" * 161, "a\nb"):
            await self.hosting(body | {"model": bad}, 422)
        self.assertEqual(self.accounts.line(owner)["model"], "")
        self.assertNotIn(DOCUMENTS["key_hosting"], self.accounts.consents(owner)["key_hosting"])
        result = await self.hosting(body)
        self.assertEqual(result["model"], body["model"])
        self.assertEqual(await self.hosting(body), result)
        self.assertFalse((await self.send("auto/status"))["enabled"])
        self.accounts.choose_model(owner, "different")
        self.assertEqual(await self.hosting(body, 409), "heim_auto_line_changed")
        self.assertEqual(self.accounts.line(owner)["model"], "different")
        self.paid.assert_not_awaited()

    async def test_renew_hosting_cannot_restore_withdrawn_missing_or_expired_lines(self):
        body = self.previous_hosting()
        owner = self.owner.account_id
        body["credential"] = self.connect(120_000)
        self.clock.pass_time(milliseconds=120_000)
        self.assertEqual(await self.hosting(body, 409), "line_expired")
        body["credential"] = self.connect()
        with self.accounts._begin() as db:
            db.execute(text("""UPDATE acct_consent SET withdrawn_ms=:now
                WHERE account_id=:a AND document='key_hosting'"""), {"a": owner, "now": self.now()})
        self.assertEqual(await self.hosting(body, 409), "key_hosting_revoked")
        consent = await self.consent(credential=body["credential"])
        self.assertEqual(await self.send("auto/enable", 409, **consent), "key_hosting_revoked")
        self.accounts.drop_line(owner, withdraw_consent=True)
        self.assertEqual(await self.hosting(body, 409), "line_expired")
        self.assertFalse(self.accounts.consents(owner)["key_hosting"])
        self.assertIsNone(self.accounts.line(owner))
        self.paid.assert_not_awaited()

    async def test_independent_explicit_consent_original_session_nonce_and_clock(self):
        config = (await self.client.get("/public/v1/config")).json()["heim_circle"]
        self.assertTrue(config["auto_enabled"] and config["worker_enabled"] and config["weather_enabled"])
        self.assertIn("上海", config["cities"])
        self.assertEqual(config["notice_version"], "heim-v1")
        self.assertEqual(config["auto_notice_version"], grants.NOTICE)
        await self.publish()
        self.assertEqual(self.tasks(), [])
        self.assertFalse((await self.tick())["enabled"])
        valid = await self.consent()
        for change in ({"notice_version": "heim-v1"}, {"accepted_cost_notice": False},
                       {"accepted_cost_notice": "true"}, {"city": "输入地址"}, {"offset": -900},
                       {"world_post_id": str(uuid4())}, {"session_id": self.owner.session_id}):
            await self.send("auto/enable", 422, **(valid | change))
        await self.send("auto/tick", 422, headers={"X-Snow-Recovery-Only": "1"}, **self.route)
        await self.send("auto/tick", 409, headers={"X-Snow-Record-Session": "changed"}, **self.route)
        await self.send("auto/settings", 409, **CLOCK)
        await self.send("auto/enable", 409, **(valid | {"model": "other"}))
        await self.send("auto/enable", 503, **(valid | {"background": True}))
        self.switch(sign_up(self.accounts))
        await self.send("auto/enable", 409, **valid)
        self.switch(self.owner)
        approved = await self.send("auto/enable", **valid)
        self.assertTrue(approved["enabled"] and approved["hosted"] and not approved["background"])
        self.assertEqual(approved["tier"], "standard")
        self.assertIn(approved["today"]["own_limit"], (10, 14))
        self.assertEqual(approved["today"]["player_limit"], 12)
        await self.send("auto/enable", 409, **valid)
        edit = await self.send("auto/settings", **(CLOCK | {"city": "上海", "offset": 480}))
        self.assertEqual((edit["city"], edit["offset"]), ("上海", 480))
        await self.send("auto/disable")
        self.assertEqual(self.tasks(), [])
        await self.send("auto/enable", 409, **valid)
        expired = await self.consent()
        self.clock.pass_time(minutes=6)
        await self.send("auto/enable", 409, **expired)
        self.paid.assert_not_awaited()
        self.weather.assert_not_awaited()

    async def test_budget_bound_to_grant_and_session_never_enables_or_reissues_consent(self):
        original = await self.consent()
        choose = dict(tier="economy", nonce=original["nonce"])
        self.switch(sign_up(self.accounts))
        await self.send("auto/budget", 409, **choose)
        self.switch(self.owner)
        await self.send("auto/budget", 422, **(choose | {"tier": "unlimited"}))
        await self.send("auto/budget", 422, accepted_cost_notice="true", **choose)
        disabled = await self.send("auto/budget", **choose)
        self.assertFalse(disabled["enabled"])
        self.assertEqual(self.tasks(), [])
        await self.send("auto/enable", 409, **original)
        on = await self.enable(city="上海")
        self.assertEqual(on["tier"], "economy")
        self.assertEqual(on["today"], dict(own_used=0, own_limit=6, player_used=0, player_limit=4))
        tasks = self.tasks()
        self.assertEqual(len({t["character_id"] for t in tasks}), 6)
        upgrade = dict(tier="active", nonce=on["budget_nonce"])
        await self.send("auto/budget", 422, **upgrade)
        raised = await self.send("auto/budget", accepted_cost_notice=True, **upgrade)
        self.assertEqual(raised["today"]["player_limit"], 30)
        self.assertEqual(raised["city"], "上海")
        self.assertEqual(self.tasks(), tasks)
        lower = await self.send("auto/budget", tier="economy", nonce=raised["budget_nonce"])
        await self.send("auto/budget", 409, accepted_cost_notice=True, **upgrade)
        self.assertEqual((await self.send("auto/settings", **CLOCK))["tier"], "economy")
        off = await self.send("auto/disable")
        self.assertEqual(off["tier"], "economy")
        await self.send("auto/budget", 409, tier="active", nonce=lower["budget_nonce"],
                        accepted_cost_notice=True)
        self.clock.pass_time(minutes=6)
        await self.send("auto/budget", 409, tier="standard", nonce=off["budget_nonce"])
        self.paid.assert_not_awaited()
        self.weather.assert_not_awaited()

    async def test_lower_budget_during_preparation_preserves_debits_and_prevents_dispatch(self):
        with (patch.object(plan, "daily", return_value=[]),
              patch.object(plan, "interactions", return_value=[])):
            await self.enable()
            self.paid.side_effect = [generated(s) for s in (
                "茶还热着。", "帽子找到啦！", "窗台上有只小鸟。",
                "门口的雪化了。", "今晚吃面吧。", "画笔借我一下？"
            )]
            for i in range(6):
                self.clock.pass_time(milliseconds=10)
                self.insert(schedule(self.actor, self.now()))
                response = await self.tick()
                self.assertEqual(response["receipt"]["status"], "completed")
                self.assertEqual(response["today"]["own_used"], i+1)
            self.insert(schedule(self.other, self.now()))
            payload = api.Line(**self.route)
            job, _ = self.tx(self.auto.select, payload)
            self.assertIsNotNone(job)
            status = await self.send("auto/status")
            lower = await self.send("auto/budget", tier="economy", nonce=status["budget_nonce"])
            self.assertEqual(lower["today"]["own_used"], 6)
            self.assertFalse(self.tx(self.auto.reserve, job, payload))
            self.assertIsNone((await self.tick())["receipt"])
            await self.send("auto/disable")
            self.assertEqual((await self.enable())["today"]["own_used"], 6)
            self.assertEqual(self.paid.await_count, 6)
            self.assertEqual(self.buckets(), {"chat_hour": 6, "chat_day": 6})

    async def test_legacy_enabled_grant_keeps_its_original_ceiling(self):
        await self.enable()

        def legacy(feed):
            grant = grants.load(feed)
            del grant["tier"]
            grants.save(feed, grant)

        self.tx(legacy)
        status = await self.send("auto/status")
        self.assertTrue(status["enabled"])
        self.assertEqual(status["tier"], "active")
        self.assertIn(status["today"]["own_limit"], (16, 24))
        self.assertEqual(status["today"]["player_limit"], 30)
        self.paid.assert_not_awaited()

    async def test_fact_lookups_and_receipts_do_not_spend_the_text_budget(self):
        now = self.now()
        observation = {"current": {"time": now // 1000, "temperature_2m": 18, "weather_code": 61},
                       "current_units": {"temperature_2m": "°C"}}
        fetch = AsyncMock(return_value=observation)
        model = AsyncMock()
        prose, usage = generated()
        model.post.return_value = httpx.Response(200, json={"usage": usage,
            "choices": [{"message": {"content": prose}, "finish_reason": "stop"}]})
        with (
            patch.object(plan, "daily", return_value=[]),
            patch.object(weather, "current", self.city_lookup),
            patch.object(weather, "time", SimpleNamespace(time=lambda: now / 1000)),
            patch.object(weather, "_cache", {}), patch.object(weather, "_retry_after", {}),
            patch.object(weather, "_locks", {}), patch.object(weather, "_request", fetch),
            patch.object(self.service, "http", model),
            patch("backend.snow_app.heim_circle.auto.simple_completion", simple_completion),
        ):
            await self.enable(city="上海")
            await self.send("feed")
            await self.send("auto/status")
            fetch.assert_not_awaited()
            lookups = await asyncio.gather(*(weather.current("上海", now) for _ in range(30)))
            self.assertEqual(lookups, ["小雨，约18℃"] * 30)
            fetch.assert_awaited_once_with("上海")
            model.post.assert_not_awaited()
            self.assertEqual(self.buckets(), {})
            self.insert(schedule(self.actor, now) | {"topic": "weather"})
            receipt = (await self.tick())["receipt"]
            self.assertEqual((receipt["status"], receipt["usage"]["provider_calls"]), ("completed", 1))
            await self.send("receipt", request_id=receipt["request_id"])
            await self.send("auto/usage")
            await self.send("feed")
            model.post.assert_awaited_once()
            fetch.assert_awaited_once()
            self.assertEqual(self.buckets(), {"chat_hour": 1, "chat_day": 1})
            body = model.post.await_args.kwargs["json"]
            self.assertFalse({"tools", "plugins", "enable_search", "web_search_options"}.intersection(body))
            facts = json.loads(body["messages"][-1]["content"])["事实"]
            self.assertEqual(facts["天气"], "小雨，约18℃")
            self.assertTrue(facts["季节"] and facts["星期"])
            self.assertNotIn("上海", str(facts))

    async def test_plan_once_replay_before_due_key_rotation_and_single_invitation_accounting(self):
        enabled = await self.enable(city="上海")
        planned = self.tasks()
        self.assertEqual(len(planned), 6)
        self.assertEqual(len({task["character_id"] for task in planned}), 6)
        self.assertTrue(all(t["kind"] == "post" and "text" not in t for t in planned))
        self.assertEqual(enabled["next_ms"], planned[0]["due_ms"])
        before = await self.tick()
        self.assertIsNone(before["receipt"])
        self.assertEqual(self.tasks(), planned)
        self.accounts.keys = KeyRing({**NEW_KEY, **OLD_KEY})
        self.assertGreater(self.accounts.reseal(), 0)
        self.accounts.keys = KeyRing(NEW_KEY)
        self.assertEqual(self.tasks(), planned)
        self.clock.pass_time(milliseconds=planned[0]["due_ms"]-self.now()+1)
        result = await self.tick()
        receipt = result["receipt"]
        self.assertTrue(result["changed"] and receipt["automatic"] and receipt["usage"]["automatic"])
        self.assertEqual(receipt["status"], "completed")
        self.assertEqual(receipt["usage"]["provider_calls"], 1)
        self.assertEqual(receipt["post"]["created_ms"], planned[0]["due_ms"])
        self.assertEqual(result["today"]["own_used"], 1)
        self.assertEqual(result["unread"], 0)
        self.assertEqual(self.paid.await_args.kwargs["max_provider_http_calls"], 1)
        self.assertEqual(self.weather.await_count, int(planned[0]["topic"] == "weather"))
        read = await self.send("receipt", request_id=receipt["request_id"])
        self.assertEqual(read["usage"]["total_tokens"], 31)
        page = await self.send("auto/usage")
        self.assertEqual([item["request_id"] for item in page["items"]], [receipt["request_id"]])
        self.assertNotIn("post", page["items"][0])
        await self.send("generate", 409, **self.invitation(request_id=receipt["request_id"]))
        with patch.dict(DAILY, generate=1):
            invitation = await self.send("generate", **self.invitation())
            self.assertNotIn("automatic", invitation)
            await self.send("generate", 429, **self.invitation())
        self.assertEqual(len((await self.send("auto/usage"))["items"]), 1)
        residues = stored_text(self.accounts.engine, "acct_heim_")
        for value in (self.line, self.owner.session_id, "上海", planned[0]["character_id"], "一杯热茶"):
            self.assertNotIn(value, residues)
        self.paid.assert_awaited_once()
        self.invited.assert_awaited_once()
        self.switch(sign_up(self.accounts, "foreign@example.test"))
        self.assertFalse((await self.send("auto/status"))["enabled"])
        self.assertFalse((await self.send("auto/usage"))["items"])
        await self.send("receipt", 404, request_id=receipt["request_id"])

    async def test_local_credentials_never_grant_background_line_or_model_change_stops(self):
        token, _ = issue_byok_credential(self.settings, anonymous_id=self.session.subject_id,
                                        provider="openai", api_key="synthetic-secret")
        grants.heartbeat(self.auto.settings, self.accounts)
        await self.send("auto/enable", 503, **await self.consent(credential=token, background=True))
        local = await self.enable(credential=token)
        self.assertTrue(local["enabled"])
        self.assertFalse(local["hosted"])
        self.assertFalse(await self.worker.run_once())
        switched = await self.tick(credential=token, model="changed")
        self.assertFalse(switched["enabled"])
        self.assertEqual(switched["stopped_reason"], grants.CHANGED)
        self.assertNotIn(token, stored_text(self.accounts.engine, "acct_heim_"))
        await self.enable()
        self.accounts.choose_model(self.owner.account_id, "changed")
        self.accounts.choose_model(self.owner.account_id, "synthetic")
        self.assertEqual((await self.send("auto/status"))["stopped_reason"], grants.CHANGED)
        self.assertFalse(self.tasks())
        await self.enable()
        self.accounts.sign_out(self.owner.account_id, self.owner.session_id)
        self.switch(sign_up(self.accounts))
        self.assertEqual((await self.send("auto/status"))["stopped_reason"], "line_expired")
        self.paid.assert_not_awaited()

    async def test_deleting_nested_targets_removes_only_their_tasks_and_retries_do_not_schedule(self):
        await self.enable()
        uid = str(uuid4())
        body = dict(request_id=uid, text="给分析员留点茶。")
        root = (await self.send("post", **body))["post"]["post_id"]
        scheduled = self.tasks()
        await self.send("post", **body)
        self.assertEqual(scheduled, self.tasks())
        mine = await self.comment(root)
        await self.comment(root, reply=mine)
        self.assertTrue(any(t["comment_id"] for t in self.tasks()))
        await self.send("delete", post_id=root, comment_id=mine)
        self.assertFalse(any(t["comment_id"] for t in self.tasks()))
        self.assertTrue(any(t["post_id"] == root for t in self.tasks()))
        await self.send("delete", post_id=root)
        self.assertFalse(any(t["post_id"] for t in self.tasks()))
        self.paid.assert_not_awaited()

    async def test_response_wait_coalesces_latest_player_comment_and_preserves_original_due(self):
        await self.enable()
        post = self.tx(Feed.append, self.actor, "角色的合成近况")
        first = await self.comment(post, "补充第一句。")
        one = next(t for t in self.tasks() if t["character_id"] == self.actor and t["kind"] == "reply")
        self.assertTrue(120_000 <= one["due_ms"] - self.now() <= 7_200_000)
        self.clock.pass_time(minutes=1)
        latest = await self.comment(post, "补充第二句。")
        direct = [t for t in self.tasks() if t["kind"] == "reply" and t["character_id"] == self.actor]
        self.assertEqual(len(direct), 1)
        self.assertLessEqual(direct[0]["due_ms"], one["due_ms"])
        self.assertEqual(direct[0]["comment_id"], latest)
        self.assertNotEqual(first, latest)
        self.clock.pass_time(milliseconds=direct[0]["due_ms"]-self.now())
        # A second character may be due before the required speaker.
        self.paid.side_effect = [generated("我也想看看。"), generated("我选另一杯。")]
        for _ in range(2):
            result = await self.tick()
            if result["receipt"]["character_id"] == self.actor:
                break
        self.assertEqual(result["receipt"]["post"]["comments"][-1]["reply_to"], latest)
        prompt = self.paid.await_args.kwargs["user_prompt"]
        self.assertIn("补充第一句", prompt)
        self.assertIn("补充第二句", prompt)
        self.assertNotIn(self.owner.account_id, prompt)
        self.assertNotIn(self.line, prompt)

    async def test_uncertain_and_bad_output_are_final_three_failures_stop_then_quota_stops_at_once(self):
        await self.enable()
        with patch.object(plan, "interactions", return_value=[]):
            for i, (outcome, expected) in enumerate((
                    (ProviderRequestError("provider_timeout", 504), "uncertain"),
                    (RuntimeError("synthetic-secret"), "uncertain"),
                    (('{"text":"合成","extra":true}', {"total_tokens": 15}), "failed"))):
                self.insert(schedule(self.actor, self.now()))
                self.paid.side_effect = [outcome]
                result = await self.tick()
                self.assertEqual(result["receipt"]["status"], expected)
                self.assertEqual(result["enabled"], i < 2)
                self.assertFalse((await self.tick())["receipt"])
                self.assertEqual(self.paid.await_count, i+1)
        self.assertEqual(result["stopped_reason"], queue.FAILED)
        self.assertEqual(result["receipt"]["usage"]["total_tokens"], 15)
        self.assertFalse((await self.send("feed"))["items"])
        await self.enable()
        self.insert(schedule(self.actor, self.now()))
        self.paid.side_effect = ProviderRequestError(queue.QUOTA, 402)
        self.assertEqual((await self.tick())["stopped_reason"], queue.QUOTA)
        page = await self.send("auto/usage", limit=2)
        rest = await self.send("auto/usage", before=page["next_before"])
        self.assertEqual(len({i["request_id"] for i in page["items"] + rest["items"]}), 4)
        self.assertEqual(rest["today"]["own_used"], 4)

    async def test_shared_hour_day_rejection_rolls_back_task_and_both_counters(self):
        await self.enable()
        self.insert(schedule(self.actor, self.now()))
        planned = self.tasks()
        self.store.consume_limits(self.subject, [("chat_day", "day", 600)], now=self.accounts.now())
        with self.accounts.engine.begin() as db:
            db.execute(text("UPDATE public_rate_limit SET count=600 WHERE subject_hash=:s"),
                       {"s": self.subject})
        await self.send("auto/tick", 429, **self.route)
        self.assertEqual(planned, self.tasks())
        self.assertEqual((await self.send("auto/usage"))["items"], [])
        self.assertEqual(self.buckets(), {"chat_day": 600})
        self.paid.assert_not_awaited()

    def buckets(self):
        with self.accounts.engine.connect() as db:
            return dict(db.execute(text("SELECT scope,count FROM public_rate_limit WHERE subject_hash=:s"),
                                   {"s": self.subject}).all())

    async def test_capacity_has_separate_automatic_pools_likes_do_not_charge(self):
        await self.enable()
        mine = self.tx(Feed.append, "", "玩家发言")
        with patch.object(plan, "limits", return_value=(1, 1)), patch.object(plan, "interactions",
                                                                          return_value=[]):
            self.insert(schedule(self.actor, self.now()), schedule(self.other, self.now()))
            self.assertEqual((await self.tick())["today"]["own_used"], 1)
            self.assertIsNone((await self.tick())["receipt"])
            self.paid.return_value = generated("这杯要留给谁？")
            self.insert(schedule(self.actor, self.now(), post_id=mine, player=True))
            self.assertEqual((await self.tick())["today"]["player_used"], 1)
            self.insert(schedule(self.other, self.now(), post_id=mine, player=True))
            self.assertIsNone((await self.tick())["receipt"])
            self.assertEqual((await self.send("detail", post_id=mine))["post"]["liked_by"], [self.other])
        self.assertEqual(self.buckets(), {"chat_hour": 2, "chat_day": 2})
        self.assertEqual(self.paid.await_count, 2)

    async def test_lost_ack_crash_reconcile_never_reissues_charged_work(self):
        with patch.object(plan, "daily", return_value=[schedule(self.other, self.now()+3_600_000)]):
            await self.enable()
        self.insert(schedule(self.actor, self.now()))
        with patch.object(self.auto, "_finish", side_effect=PublicStoreUnavailable("interrupted")):
            receipt = (await self.tick())["receipt"]
        self.assertEqual(receipt["status"], "pending")
        self.clock.pass_time(minutes=4)
        self.assertIsNone((await self.tick())["receipt"])
        lookup = await self.send("receipt", request_id=receipt["request_id"])
        self.assertEqual(lookup["status"], "uncertain")
        self.assertEqual(self.tasks()[0]["kind"], "post")
        self.assertEqual(self.buckets(), {"chat_hour": 1, "chat_day": 1})
        self.paid.assert_awaited_once()

    async def test_clock_only_update_never_changes_an_opted_in_city(self):
        await self.enable(city="北京")
        before = self.tasks()
        sync = dict(offset=0, quiet_start=1200, quiet_end=300)
        changed = await self.send("auto/settings", **sync)
        self.assertEqual((changed["city"], changed["quiet_end"]), ("北京", 300))
        self.assertEqual(self.tasks(), before)
        with patch.object(self.auto, "settings", replace(self.auto.settings, weather_v1=False)):
            self.assertEqual((await self.send("auto/settings", **sync))["city"], "北京")
            await self.send("auto/settings", 422, city="上海", **sync)
            self.assertEqual((await self.send("auto/settings", city="", **sync))["city"], "")
        self.assertEqual(self.tasks(), before)
        self.weather.assert_not_awaited()
        self.paid.assert_not_awaited()

    async def test_quiet_hours_do_not_move_six_posts_and_interactions_leave_room_for_each(self):
        with (patch.object(plan, "limits", return_value=(16, 30)),
              patch.object(plan, "interactions", return_value=[]),
              patch("backend.snow_app.heim_circle.topics.parse", return_value="合成互动")):
            enabled = await self.enable()
            posts = self.tasks()
            self.assertEqual(len(posts), 6)
            self.assertEqual(enabled["today"]["own_used"], 0)
            self.assertEqual(self.buckets(), {})
            self.assertEqual((await self.send("auto/usage"))["items"], [])
            await self.send("auto/settings", **(CLOCK | {"quiet_start": 0, "quiet_end": 1439}))
            self.assertEqual(self.tasks(), posts)
            actor = self.tx(Feed.append, self.actor, "一条邀请动态")
            grant = self.tx(grants.load)
            for used, full in ((17, False), (18, True)):
                holiday = dict(own_used=used, own_limit=24, player_used=0, player_limit=30)
                interaction = schedule(self.other, self.now(), post_id=actor)
                self.assertEqual(self.tx(queue._full, grant, interaction, holiday), full)
                self.assertFalse(self.tx(queue._full, grant, posts[0], holiday))
                self.assertFalse(self.tx(queue._full, grant, interaction | {"player": True}, holiday))
            for _ in range(10):
                self.clock.pass_time(milliseconds=10)
                self.insert(schedule(self.other, self.now(), post_id=actor))
                self.assertEqual((await self.tick())["receipt"]["status"], "completed")
            self.clock.pass_time(milliseconds=10)
            self.insert(schedule(self.other, self.now(), post_id=actor))
            limited = await self.tick()
            self.assertIsNone(limited["receipt"])
            self.assertEqual(limited["today"]["own_used"], 10)
            self.assertEqual(self.tx(Feed.tree, actor)["liked_by"], [self.other])
            self.assertEqual(self.tasks(), posts)
            for i, task in enumerate(posts, 11):
                self.clock.pass_time(milliseconds=task["due_ms"]-self.now())
                state = await self.tick()
                self.assertEqual(state["receipt"]["post"]["created_ms"], task["due_ms"])
                self.assertEqual(state["today"]["own_used"], i)
            self.assertEqual(self.paid.await_count, 16)
            self.weather.assert_not_awaited()

    async def test_late_first_consent_and_reactivation_do_not_catch_up_missed_slots(self):
        morning = schedule(self.actor, self.now()+10_000)
        evening = schedule(self.other, self.now()+3_600_000)
        self.clock.pass_time(minutes=1)
        with patch.object(plan, "daily", return_value=[morning, evening]):
            await self.enable()
            self.assertEqual(self.tasks(), [evening])
            await self.send("auto/disable")
            self.clock.pass_time(hours=2)
            await self.enable()
            self.assertEqual(self.tasks(), [])
            self.assertIsNone((await self.tick())["receipt"])
        self.assertEqual(self.buckets(), {})
        self.paid.assert_not_awaited()

    async def test_expired_context_drops_before_dispatch_and_archived_detail_is_only_a_target(self):
        await self.enable()
        old = self.tx(lambda feed: feed.append(self.actor, "马上到期", created_ms=feed.now-7*DAY_MS+5))
        self.insert(schedule(self.other, self.now()))
        payload = api.Line(**self.route)
        job, _ = self.tx(self.auto.select, payload)
        self.assertEqual(job.context["recent_posts"][0]["post_id"], old)
        self.clock.pass_time(milliseconds=5)
        self.assertFalse(self.tx(self.auto.reserve, job, payload))
        self.assertIsNone(self.tx(Feed.tree, old))
        self.assertEqual(self.buckets(), {})
        with patch.object(plan, "interactions", return_value=[]):
            response = await self.tick()
        self.assertEqual(response["receipt"]["status"], "completed")
        self.assertNotIn("马上到期", self.paid.await_args.kwargs["user_prompt"])
        self.paid.assert_awaited_once()
        self.clock.pass_time(days=7)
        receipt = await self.send("receipt", request_id=response["receipt"]["request_id"])
        self.assertIsNone(receipt["post"])
        self.assertEqual(receipt["usage"]["total_tokens"], 31)
        saved = self.tx(Feed.append, self.actor, "归档旧帖")
        await self.send("favorite", post_id=saved, favorite=True)
        self.clock.pass_time(days=40)
        proof = sign_up(self.accounts)
        self.switch(proof)
        self.session = self.accounts.resolve(proof.token)
        targeted = schedule(self.actor, self.now(), post_id=saved)
        context = self.tx(queue._history, targeted)
        self.assertEqual(context["post"]["post_id"], saved)
        self.assertEqual(context["recent_posts"], [])
        self.assertEqual(context["own_posts"], [])

    async def test_target_expiring_after_dispatch_retains_usage_and_cleans_queue(self):
        await self.enable()
        root = self.tx(lambda feed: feed.append(self.actor, "即将到期", created_ms=feed.now-7*DAY_MS+2))
        self.insert(schedule(self.other, self.now(), post_id=root),
                    schedule(self.actor, self.now()+3000, post_id=root, like=True))

        async def expire(*args, **kwargs):
            self.clock.pass_time(milliseconds=2)
            return generated()

        self.paid.side_effect = expire
        result = (await self.tick())["receipt"]
        self.assertEqual((result["status"], result["terminal_error"]), ("failed", "heim_entry_missing"))
        self.assertEqual(result["usage"]["total_tokens"], 31)
        self.assertFalse(any(task["post_id"] == root for task in self.tasks()))
        self.assertIsNone(self.tx(Feed.tree, root))
        self.paid.assert_awaited_once()

    async def test_worker_claim_survives_budget_change_but_next_reply_obeys_reduced_ceiling(self):
        grants.heartbeat(self.auto.settings, self.accounts)
        with (patch.object(plan, "daily", return_value=[]),
              patch.object(plan, "interactions", return_value=[]),
              patch("backend.snow_app.heim_circle.topics.parse", return_value="合成互动")):
            await self.enable(background=True)
            post = await self.publish()
            for _ in range(3):
                self.insert(schedule(self.actor, self.now(), post_id=post, player=True))
                self.assertEqual((await self.tick())["receipt"]["status"], "completed")
            self.insert(schedule(self.other, self.now(), post_id=post, player=True))
            self.tx(lambda feed: grants.save(feed, grants.load(feed)))

            async def reduce_during_request(*args, **kwargs):
                current = await self.send("auto/status")
                self.assertEqual(current["today"]["player_used"], 4)
                lowered = await self.send("auto/budget", nonce=current["budget_nonce"], tier="economy")
                self.assertTrue(lowered["background"] and lowered["enabled"])
                return generated()

            self.paid.side_effect = reduce_during_request
            await self.worker.run_once()
            usage = await self.send("auto/usage")
            self.assertEqual(usage["today"]["player_limit"], 4)
            self.assertEqual([row["status"] for row in usage["items"]], ["completed"]*4)
            self.insert(schedule(self.other, self.now(), post_id=post, player=True))
            self.tx(lambda feed: grants.save(feed, grants.load(feed)))
            await self.worker.run_once()
            self.assertIsNone((await self.tick())["receipt"])
            self.assertEqual(self.paid.await_count, 4)
            self.assertEqual(self.buckets(), {"chat_hour": 4, "chat_day": 4})

    async def test_heartbeat_hosted_only_one_claim_and_revocation_during_generation(self):
        grants.heartbeat(self.auto.settings, self.accounts)
        self.clock.pass_time(seconds=46)
        self.assertFalse((await self.send("auto/status"))["worker_available"])
        grants.heartbeat(self.auto.settings, self.accounts)
        enabled = await self.enable(background=True)
        self.assertTrue(enabled["worker_available"] and enabled["background"])
        self.clock.pass_time(milliseconds=enabled["next_ms"] - self.now())
        entered, release = asyncio.Event(), asyncio.Event()

        async def hold(*args, **kwargs):
            entered.set()
            await release.wait()
            return generated()

        self.paid.side_effect = hold
        task = asyncio.create_task(self.worker.run_once())
        try:
            await asyncio.wait_for(entered.wait(), 8)
            self.switch(sign_up(self.accounts))
            self.assertIsNone((await self.tick())["receipt"])
            await self.worker.run_once()
            self.assertEqual(self.paid.await_count, 1)
            self.assertFalse((await self.send("auto/disable"))["enabled"])
        finally:
            release.set()
            await task
        self.assertFalse((await self.send("feed"))["items"])
        items = (await self.send("auto/usage"))["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["status"], "failed")
        self.assertEqual(items[0]["usage"]["total_tokens"], 31)
        self.assertEqual(self.buckets(), {"chat_hour": 1, "chat_day": 1})

    async def test_worker_ignores_foreground_only_grants_and_stops_after_three_days_away(self):
        await self.enable()
        self.clock.pass_time(hours=20)
        self.assertFalse(await self.worker.run_once())
        await self.send("auto/disable")
        grants.heartbeat(self.auto.settings, self.accounts)
        await self.enable(background=True)
        before = self.tasks()
        self.clock.pass_time(days=3)
        self.assertTrue(await self.worker.run_once())
        self.assertEqual(self.tasks(), before)
        self.assertFalse(await self.worker.run_once())
        self.paid.assert_not_awaited()
        resumed = await self.send("auto/status")
        self.assertTrue(any(t["due_ms"] > self.now()-21*3_600_000 for t in self.tasks()))
        self.clock.pass_time(milliseconds=max(0, resumed["next_ms"]-self.now()))
        self.assertTrue(await self.worker.run_once())
        updated = await self.send("auto/status")
        self.assertEqual(updated["activity_seq"], resumed["activity_seq"] + 1)
        self.assertEqual((await self.send("auto/status"))["activity_seq"], updated["activity_seq"])
        posted = (await self.send("feed"))["items"][0]
        self.assertEqual(posted["created_ms"], resumed["next_ms"])
        self.assertEqual((await self.send("auto/usage"))["items"][0]["status"], "completed")
        self.paid.assert_awaited_once()

    async def test_deleted_target_while_paid_keeps_usage_but_never_recreates_entry(self):
        await self.enable()
        root = self.tx(Feed.append, "", "测试原文")
        self.insert(schedule(self.actor, self.now(), post_id=root, player=True))

        async def delete(*args, **kwargs):
            self.tx(Feed.delete, api.Target(post_id=root))
            return generated()

        self.paid.side_effect = delete
        result = (await self.tick())["receipt"]
        self.assertEqual((result["status"], result["terminal_error"]), ("failed", "heim_entry_missing"))
        self.assertEqual(result["usage"]["total_tokens"], 31)
        self.assertFalse((await self.send("feed"))["items"])
        self.paid.assert_awaited_once()

    async def test_catch_up_keeps_every_player_debt_then_posts_then_discussion(self):
        await self.enable()
        mine = self.tx(Feed.append, "", "玩家测试")
        self.insert(schedule(self.actor, self.now(), post_id=mine, player=True))
        self.insert(*(schedule(self.other, self.now()-2000-i, post_id=mine, like=True)
                      for i in range(12)))
        self.insert(schedule(self.other, self.now()-1000))
        with patch.object(plan, "interactions", return_value=[]):
            first = await self.tick()
            self.assertEqual(first["receipt"]["post"]["post_id"], mine)
            self.assertEqual(sum(t["due_ms"] <= self.now() for t in self.tasks()), 7)
            self.paid.return_value = generated("我又捡到一张书签。")
            second = await self.tick()
            self.assertEqual(second["receipt"]["post"]["created_ms"], self.now()-1000)
            self.assertIsNone((await self.tick())["receipt"])
        self.assertFalse(any(t["due_ms"] <= self.now() for t in self.tasks()))
        self.clock.pass_time(minutes=5)
        self.insert(*(schedule(self.actor, self.now(), post_id=mine, player=True) for _ in range(10)))
        self.insert(schedule(self.other, self.now()))
        await self.tick()
        self.assertEqual(sum(t["due_ms"] <= self.now() for t in self.tasks()), 9)
        self.assertTrue(all(t["player"] for t in self.tasks() if t["due_ms"] <= self.now()))

    async def test_device_switch_and_exact_hosted_expiry_do_not_spend(self):
        await self.enable()
        grants.revoke_for_device(self.accounts, self.session)
        self.assertEqual((await self.send("auto/status"))["stopped_reason"], grants.CHANGED)
        self.assertEqual(self.tasks(), [])
        self.route["credential"] = self.connect(120_000)
        grants.heartbeat(self.auto.settings, self.accounts)
        await self.enable(background=True)
        self.insert(schedule(self.actor, self.now()+120_000))
        await self.send("auto/status")
        self.clock.pass_time(milliseconds=120_000)
        await self.worker.run_once()
        stopped = await self.tick()
        self.assertEqual(stopped["stopped_reason"], "line_expired")
        self.assertEqual(stopped["today"]["own_used"], 0)
        self.assertFalse(self.buckets())
        self.paid.assert_not_awaited()

    async def test_preflight_rechecks_grant_after_prompt_and_ignores_deleted_task(self):
        await self.enable()
        self.insert(schedule(self.actor, self.now()))

        async def revoke(*args, **kwargs):
            self.tx(grants.stop, self.tx(grants.load))
            return "合成说明", "合成输入"

        with patch("backend.snow_app.heim_circle.topics.prepare", side_effect=revoke):
            self.assertFalse((await self.tick())["enabled"])
        self.assertFalse(self.buckets())
        self.paid.assert_not_awaited()
        await self.enable()
        with patch("backend.snow_app.heim_circle.topics.prepare", side_effect=ValueError("unavailable")):
            for _ in range(3):
                self.insert(schedule(self.actor, self.now()))
                result = await self.tick()
        self.assertEqual(result["stopped_reason"], queue.FAILED)
        self.assertEqual((await self.send("auto/usage"))["items"], [])
        self.paid.assert_not_awaited()

    async def test_pending_yesterday_is_counted_in_the_new_days_cooldown(self):
        await self.enable()
        old = self.tasks()
        yesterday = grants.local_day(self.now(), 0)
        self.clock.pass_time(days=1)
        with patch.object(plan, "daily", wraps=plan.daily) as daily:
            await self.send("auto/status")
            await self.send("auto/status")
            daily.assert_called_once()
        self.assertEqual(daily.call_args.kwargs["last_posts"],
                         {task["character_id"]: yesterday for task in old})
        self.paid.assert_not_awaited()

    async def test_more_than_eight_owed_replies_pause_until_the_next_batch(self):
        second = sign_up(self.accounts)
        await self.enable()
        for i in range(9):
            root = self.tx(Feed.append, "", "一则合成动态" + str(i))
            self.insert(schedule(self.actor, self.now(), post_id=root, player=True))
        self.paid.side_effect = [generated(line) for line in (
            "捡到一枚书签。", "茶凉得刚好。", "花盆有点歪。", "这是一盏小灯。", "秋千在晃。",
            "纸飞机落地了。", "我去过那间餐厅。", "我看见一只鸽子。", "蜂蜜有点甜。",
        )]
        with patch.object(plan, "interactions", return_value=[]):
            for _ in range(8):
                self.assertEqual((await self.tick())["receipt"]["status"], "completed")
            self.assertEqual(self.paid.await_count, 8)
            self.switch(second)
            self.clock.pass_time(seconds=30)
            paused = await self.tick()
            self.assertIsNone(paused["receipt"])
            self.assertEqual(paused["next_ms"] - paused["server_ms"], 30_000)
            self.clock.pass_time(seconds=30)
            self.assertEqual((await self.tick())["receipt"]["status"], "completed")
            self.assertEqual(self.paid.await_count, 9)

    async def test_gateway_402_immediately_stops_even_without_the_parameter_adapter(self):
        await self.enable()
        self.insert(schedule(self.actor, self.now()))
        http = AsyncMock()
        http.post.return_value = httpx.Response(402, json={"error": {"message": "synthetic-secret"}})
        with (
            patch.object(self.service, "http", http),
            patch("backend.snow_app.openai_completion.openai_parameter_adapter_enabled", return_value=False),
            patch("backend.snow_app.heim_circle.auto.simple_completion", simple_completion),
        ):
            result = await self.tick()
        self.assertFalse(result["enabled"])
        self.assertEqual(result["stopped_reason"], queue.QUOTA)
        self.assertNotIn("synthetic-secret", str(result))
        http.post.assert_awaited_once()
