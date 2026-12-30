"""Real public ASGI stack and account sessions. All data and provider responses are synthetic."""

import asyncio
import json
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.snow_app.accounts.store import DAY_MS
from backend.snow_app.heim_circle import NOTICE, PREFIX, receipts
from backend.snow_app.heim_circle.store import DAILY, Feed
from backend.snow_app.public_main import create_app
from backend.snow_app.public_providers import ProviderRequestError, simple_completion
from backend.snow_app.public_security import issue_byok_credential
from backend.snow_app.public_store import PublicStoreUnavailable
from tests.test_account_routes import settings_for
from tests.test_accounts_store import sign_up, stored_text
from tests.test_hosted_letters import HostedFixture


def test_switch_requires_accounts_and_allows_disabling_without_cloud_sync(tmp_path):
    for enabled in (True, False):
        with TestClient(
            create_app(settings_for(tmp_path, cloud_records_v1=False, heim_circle_v1=enabled))
        ) as client:
            assert client.get("/public/v1/config").json()["heim_circle"] == {
                "enabled": enabled,
                "notice_version": NOTICE,
                # Candidate probes check the three effective switches even
                # on a closed feed. No existing invitation field changes.
                "auto_enabled": False,
                "worker_enabled": False,
                "weather_enabled": False,
            }
            assert not any(route.path.startswith(PREFIX + "/auto/") for route in client.app.routes)
            response = client.post(PREFIX + "/feed", headers={"Origin": "http://testserver"}, json={})
            assert response.status_code in ({401} if enabled else {404, 405})
    with TestClient(create_app(settings_for(tmp_path, accounts_v1=False, cloud_records_v1=False))) as client:
        assert "heim_circle" not in client.get("/public/v1/config").json()
        reply = client.post(PREFIX + "/feed", headers={"Origin": "http://testserver"}, json={})
        assert reply.status_code in {404, 405}


def test_closed_circle_receipt_does_not_read_posts_or_notifications():
    from backend.snow_app.heim_circle.contracts import Receipt

    class ChargeOnly:
        now = 203

        def request(self, uid):
            return (
                {"operation": "generate", "status": "completed", "request_id": uid, "started_ms": 200},
                {"usage": {"provider_calls": 1}, "character_id": "speaker", "post_id": "do-not-read"},
            )

    body = Receipt(request_id=str(uuid4()))
    assert receipts.lookup(ChargeOnly(), body, include_content=False) == {
        "request_id": body.request_id,
        "started_ms": 200,
        "character_id": "speaker",
        "status": "completed",
        "terminal_error": "",
        "idempotent_replay": True,
        "usage": {"provider_calls": 1},
    }


def generated(prose="合成的近况", like=None):
    return (
        json.dumps({"text": prose, "like": like}, ensure_ascii=False),
        {
            "prompt_tokens": 20,
            "completion_tokens": 10,
            "total_tokens": 30,
            "provider_calls": 99,
            "prompt_tokens_details": {"cached_tokens": 5},
            "ignored": "private metadata",
        },
    )


class HeimTests(HostedFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.invited = AsyncMock(return_value=generated())
        self.enterContext(patch("backend.snow_app.heim_circle.generation.simple_completion", self.invited))
        self.switch(self.owner)

    def switch(self, proof):
        self.login(proof)
        self.headers = {"Origin": "http://testserver", "X-Snow-Record-Session": proof.session_id}

    async def send(self, action, expected=200, /, headers=None, **data):
        response = await self.client.post(
            PREFIX + "/" + action, json=data, headers={**self.headers, **(headers or {})}
        )
        self.assertEqual(response.status_code, expected, response.text[:200])
        if expected == 200:
            self.assertEqual(response.headers.get("cache-control"), "no-store")
            return response.json()
        self.assertNotIn("synthetic-secret", response.text)
        return response.json()["detail"]["code"]

    def invitation(self, **changes):
        return (
            dict(
                request_id=str(uuid4()),
                character_id=self.actor,
                model="synthetic",
                provider="openai",
                credential=self.line,
                notice_version=NOTICE,
                accepted_cost_notice=True,
            )
            | changes
        )

    async def publish(self, prose="今天的合成动态"):
        return (await self.send("post", request_id=str(uuid4()), text=prose))["post"]["post_id"]

    async def comment(self, post, prose="一条合成评论", reply=None):
        result = await self.send("comment", request_id=str(uuid4()), post_id=post, reply_to=reply, text=prose)
        return result["post"]["comments"][-1]["comment_id"]

    async def test_player_threads_reactions_and_replays_never_call_a_model(self):
        first, second = await self.publish(), await self.publish("另一个动态")
        comment = await self.comment(first)
        reply = await self.comment(first, reply=comment)
        self.assertEqual(
            await self.send(
                "comment", 404, request_id=str(uuid4()), post_id=second, text="跨帖", reply_to=comment
            ),
            "heim_entry_missing",
        )
        for verb, extras in [("like", {"liked": True}), ("delete", {})]:
            await self.send(verb, 404, post_id=second, comment_id=comment, **extras)
            await self.send(verb, 404, post_id=second, comment_id=second, **extras)
        for target in (None, comment):
            for liked in (True, True, False, False):
                state = await self.send("like", post_id=first, comment_id=target, liked=liked)
                item = state["post"]["comments"][0] if target else state["post"]
                self.assertEqual(
                    (item["like_count"], item["liked"], item["liked_by"]), (int(liked), liked, [])
                )
                self.assertEqual(state["unread"], 0)
        for _ in range(3):
            self.assertEqual(len((await self.send("feed"))["items"]), 2)
            detail = (await self.send("detail", post_id=first))["post"]
            self.assertEqual(detail["comments"][1]["comment_id"], reply)
            self.assertEqual(detail["comments"][1]["reply_to"], comment)
            self.assertEqual((await self.send("notifications"))["unread"], 0)
        await self.send("delete", post_id=first, comment_id=comment)
        self.assertEqual((await self.send("detail", post_id=first))["post"]["comments"], [])
        self.invited.assert_not_awaited()
        self.model.assert_not_awaited()

    async def test_only_characters_can_be_saved_and_unsaving_a_stale_root_keeps_the_charge(self):
        mine = await self.publish()
        result = await self.send("like", post_id=mine, liked=True)
        self.assertEqual(result["post"]["expires_ms"], result["server_ms"] + 30 * DAY_MS)
        self.assertEqual(await self.send("favorite", 409, post_id=mine, favorite=True),
                         "heim_favorite_unavailable")
        invite = self.invitation()
        response = await self.send("generate", **invite)
        root = response["post"]["post_id"]
        self.assertEqual(response["post"]["expires_ms"], response["server_ms"] + 7 * DAY_MS)
        await self.send("favorite", 422, post_id=root, favorite="true")
        await self.send("favorite", 422, post_id=root, favorite=True, comment_id=mine)
        await self.send("favorite", 422, post_id=root, favorite=True, headers={"X-Snow-Recovery-Only": "1"})
        await self.send("feed", 422, favorites_only=1)
        await self.send("like", post_id=root, liked=True)
        comment = await self.comment(root)
        self.assertEqual((await self.send("feed", favorites_only=True))["items"], [])
        for _ in range(2):
            state = await self.send("favorite", post_id=root, favorite=True)
            self.assertTrue(state["post"]["favorite"] and state["post"]["liked"])
            self.assertIsNone(state["post"]["expires_ms"])
            self.assertFalse(state["deleted"])
        self.switch(sign_up(self.accounts, "second@example.test"))
        await self.send("favorite", 404, post_id=root, favorite=False)
        self.assertEqual((await self.send("feed", favorites_only=True))["items"], [])
        self.clock.pass_time(days=45)
        self.switch(sign_up(self.accounts))
        self.assertEqual((await self.send("feed"))["items"], [])
        saved = (await self.send("feed", favorites_only=True, recent_comments=True))["items"]
        self.assertEqual([item["post_id"] for item in saved], [root])
        self.assertEqual(saved[0]["recent_comments"][0]["comment_id"], comment)
        self.assertTrue((await self.send("detail", post_id=root))["post"]["favorite"])
        await self.comment(root, "仍可回复")
        removed = await self.send("favorite", post_id=root, favorite=False)
        self.assertEqual(removed, dict(deleted=True, post=None, unread=0, server_ms=self.accounts.now_ms()))
        await self.send("detail", 404, post_id=root)
        await self.send("favorite", 404, post_id=root, favorite=True)
        replay = await self.send("generate", **invite)
        self.assertIsNone(replay["post"])
        self.assertEqual(replay["usage"], response["usage"])
        self.invited.assert_awaited_once()

    async def test_expiry_precedes_interaction_or_provider_dispatch_and_does_not_revive_replays(self):
        ask = self.invitation()
        root = (await self.send("generate", **ask))["post"]["post_id"]
        comment = dict(post_id=root, text="页内的合成回复", request_id=str(uuid4()))
        await self.send("comment", **comment)
        await self.send("like", post_id=root, liked=True)
        self.clock.pass_time(days=7, milliseconds=-1)
        last = await self.send("detail", post_id=root)
        self.assertEqual(last["post"]["expires_ms"], last["server_ms"] + 1)
        self.clock.pass_time(milliseconds=1)
        for path, payload in (("detail", {"post_id": root}), ("comment", comment),
                              ("like", {"post_id": root, "liked": False}),
                              ("favorite", {"post_id": root, "favorite": True}),
                              ("generate", self.invitation(post_id=root))):
            self.assertEqual(await self.send(path, 404, **payload), "heim_entry_missing")
        self.assertEqual((await self.send("feed"))["items"], [])
        self.assertIsNone((await self.send("receipt", request_id=ask["request_id"]))["post"])
        self.assertIsNone((await self.send("generate", **ask))["post"])
        self.invited.assert_awaited_once()

    async def test_historical_list_is_account_private_and_never_replays_the_invitation(self):
        await self.send("feed", 422, legacy_only=1)
        await self.send("feed", 422, legacy_only=True, favorites_only=True)
        await self.send("feed", 422, legacy_until_ms=self.accounts.now_ms())
        invite = self.invitation()
        root = (await self.send("generate", **invite))["post"]["post_id"]
        with self.store.engine.begin() as db:
            db.execute(text("DELETE FROM acct_heim_player_post WHERE post_id=:p"), {"p": root})
        self.clock.pass_time(days=40)
        self.switch(sign_up(self.accounts))
        page = await self.send("feed")
        self.assertEqual(page["items"], [])
        self.assertIsNone(page["legacy_until_ms"])
        old = (await self.send("feed", legacy_only=True, recent_comments=True))["items"]
        self.assertEqual([item["post_id"] for item in old], [root])
        self.assertTrue(old[0]["legacy"])
        self.assertFalse(old[0]["favorite"])
        self.assertNotIn("expires_ms", old[0])
        self.assertFalse((await self.send("favorite", post_id=root, favorite=False))["deleted"])
        await self.send("favorite", post_id=root, favorite=True)
        self.assertEqual((await self.send("feed", legacy_only=True))["items"], [])
        self.assertTrue((await self.send("feed", favorites_only=True))["items"][0]["favorite"])
        self.assertTrue((await self.send("favorite", post_id=root, favorite=False))["deleted"])
        self.assertIsNone((await self.send("generate", **invite))["post"])
        self.invited.assert_awaited_once()

    async def test_session_header_strict_bodies_explicit_consent_and_recovery_only(self):
        self.assertEqual(
            (
                await self.client.post(PREFIX + "/feed", headers={"Origin": self.headers["Origin"]}, json={})
            ).status_code,
            409,
        )
        await self.send("feed", 422, account_id=self.owner.account_id)
        await self.send("feed?player_id=someone", 422)
        await self.send("post", 422, request_id=str(uuid4()), text="合成", author="character")
        await self.send("post", 422, request_id=str(uuid4()), text="a" * 1001)
        await self.send("feed", 422, limit=31)
        await self.send("like", 422, post_id=str(uuid4()), liked="true")
        await self.send("comment", 422, post_id=str(uuid4()), request_id=str(uuid4()), text=" ")
        invitation = self.invitation()
        for bad in (
            dict(accepted_cost_notice=False),
            dict(accepted_cost_notice="true"),
            dict(notice_version="old"),
            dict(character_id="fake-role-12345"),
            dict(reply_to=str(uuid4())),
            dict(session_id=self.owner.session_id),
            dict(world_post_id=str(uuid4())),
            dict(history_summary="synthetic-secret"),
            dict(query="synthetic-secret"),
            dict(player_id="any"),
            dict(state_package=self.state),
            dict(text="forged"),
        ):
            await self.send("generate", 422, **(invitation | bad))
        await self.send("generate", 404, headers={"X-Snow-Recovery-Only": "1"}, **invitation)
        await self.send("receipt", 404, request_id=invitation["request_id"])
        with patch.object(self.service, "_tone_reference") as reference:
            await self.send("generate", 404, **self.invitation(post_id=str(uuid4())))
            reference.assert_not_called()
        self.invited.assert_not_awaited()
        self.client.cookies.clear()
        self.assertEqual(await self.send("feed", 401), "sign_in_required")

    async def test_recovery_header_cannot_mutate_entries_even_if_empty_or_repeated(self):
        post = await self.publish()
        for action, data in (
            ("post", dict(request_id=str(uuid4()), text="合成新帖")),
            ("comment", dict(request_id=str(uuid4()), post_id=post, text="合成评论")),
            ("like", dict(post_id=post, liked=True)),
            ("read", dict(notification_ids=[str(uuid4())])),
            ("delete", dict(post_id=post)),
        ):
            for marker in ("", "0", "1"):
                code = await self.send(action, 422, headers={"X-Snow-Recovery-Only": marker}, **data)
                self.assertEqual(code, "invalid_request")
        invitation = self.invitation(post_id=post)
        for markers in ([""], ["1", "1"], ["1", "0"], ["", "1"]):
            headers = list(self.headers.items()) + [("X-Snow-Recovery-Only", value) for value in markers]
            response = await self.client.post(PREFIX + "/generate", headers=headers, json=invitation)
            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.json()["detail"]["code"], "invalid_request")
        await self.send("generate", 404, headers={"X-Snow-Recovery-Only": "1"}, **invitation)
        await self.send("receipt", 404, request_id=invitation["request_id"])
        entries = (await self.send("feed", headers={"X-Snow-Recovery-Only": "1"}))["items"]
        self.assertEqual(
            [(r["post_id"], r["comment_count"], r["like_count"]) for r in entries], [(post, 0, 0)]
        )
        self.invited.assert_not_awaited()

    async def test_account_switch_colliding_names_same_role_and_same_request_id_never_cross(self):
        action = self.invitation()
        item = await self.send("generate", **action)
        post = item["post"]["post_id"]
        comment = await self.comment(post)
        # A standalone character post no longer produces an inbox id.
        await self.send("generate", **self.invitation(post_id=post, reply_to=comment))
        notice = (await self.send("notifications"))["items"][0]["notification_id"]
        second = sign_up(self.accounts, "second@example.test")
        self.login(second)  # old tab retained a displayed session
        for verb, args in [
            ("feed", {}),
            ("notifications", {}),
            ("post", {"text": "滞留的草稿", "request_id": str(uuid4())}),
            ("generate", action),
            ("read", {"notification_ids": [notice]}),
        ]:
            self.assertEqual(await self.send(verb, 409, **args), "record_session_changed")
        self.switch(second)
        self.assertEqual((await self.send("feed"))["items"], [])
        self.assertEqual((await self.send("notifications"))["unread"], 0)
        for verb, args in [
            ("detail", {"post_id": post}),
            ("like", {"post_id": post, "liked": True}),
            ("delete", {"post_id": post, "comment_id": comment}),
            ("delete", {"post_id": post}),
            (
                "comment",
                {"request_id": str(uuid4()), "post_id": post, "text": "合成回复", "reply_to": comment},
            ),
            ("receipt", {"request_id": action["request_id"]}),
            ("read", {"notification_ids": [notice]}),
        ]:
            await self.send(verb, 404, **args)
        await self.send("generate", 401, **action)  # credential from a different account
        line = self.accounts.save_line(
            second.account_id,
            provider="openai",
            secret={"api_key": "synthetic"},
            retention="tab",
            lifetime_ms=3_600_000,
        )
        own = action | {"credential": "acct1." + line["line_id"]}
        with patch.object(self.service, "_tone_reference") as reference:
            await self.send("generate", 404, **(own | {"post_id": post}))
            own_post = await self.publish("第二个账号的合成动态")
            await self.send("generate", 404, **(own | {"post_id": own_post, "reply_to": comment}))
            reference.assert_not_called()
        self.assertEqual(self.invited.await_count, 2)
        self.invited.return_value = generated("第二个账号的角色")
        other = await self.send("generate", **own)
        self.assertNotEqual(other["post"]["post_id"], post)
        self.assertEqual(other["post"]["text"], "第二个账号的角色")
        self.switch(sign_up(self.accounts))  # another device of the original account
        self.assertEqual((await self.send("detail", post_id=post))["post"]["like_count"], 0)
        self.assertEqual((await self.send("notifications"))["unread"], 1)
        self.assertEqual(
            (await self.send("receipt", request_id=action["request_id"]))["post"]["text"], "合成的近况"
        )
        await self.send("detail", 404, post_id=own_post)
        self.assertEqual(self.invited.await_count, 3)

    async def test_only_selected_post_comment_and_self_reaction_are_in_the_prompt(self):
        await self.publish("合成的其他动态")
        root = await self.publish("选择的合成动态")
        await self.comment(root, "不相关的合成评论")
        reply = await self.comment(root, "选择的合成评论")
        self.invited.return_value = generated("角色的合成回复", True)
        action = self.invitation(post_id=root, reply_to=reply, model="synthetic-heim-model")
        answer = await self.send("generate", **action)
        self.assertEqual(answer["status"], "completed")
        self.assertEqual(answer["usage"]["provider_calls"], 1)
        self.assertEqual(answer["usage"]["total_tokens"], 30)
        self.assertEqual(answer["usage"]["prompt_cache_hit_tokens"], 5)
        self.assertEqual(answer["character_id"], action["character_id"])
        self.assertGreater(answer["started_ms"], 0)
        receipt = await self.send("receipt", request_id=action["request_id"])
        self.assertEqual(
            (receipt["character_id"], receipt["started_ms"]), (action["character_id"], answer["started_ms"])
        )
        self.assertNotIn("private metadata", str(answer))
        self.assertEqual(answer["unread"], 2)
        prompt = self.invited.await_args.kwargs
        self.assertEqual(prompt["max_provider_http_calls"], 1)
        self.assertEqual(
            json.loads(prompt["user_prompt"]),
            {
                "post": {"author": "分析员", "text": "选择的合成动态"},
                "comment": {"author": "分析员", "text": "选择的合成评论"},
                "already_liked": False,
            },
        )
        self.assertNotIn(self.owner.account_id, str(prompt))
        self.assertNotIn(self.owner.session_id, str(prompt))
        self.assertNotIn(self.line, str(prompt))
        selected, response = answer["post"]["comments"][-2:]
        self.assertEqual(selected["liked_by"], [self.actor])
        self.assertEqual(response["reply_to"], reply)
        self.assertEqual(response["character_id"], self.actor)
        self.assertEqual(response["author"], "character")
        self.assertEqual((await self.send("generate", **action))["idempotent_replay"], True)
        await self.send("generate", 409, **(action | {"character_id": self.other}))
        self.assertEqual(self.invited.await_count, 1)
        self.invited.return_value = generated("换个看法", False)
        result = await self.send("generate", **self.invitation(post_id=root, reply_to=reply))
        self.assertTrue(json.loads(self.invited.await_args.kwargs["user_prompt"])["already_liked"])
        self.assertEqual(result["post"]["comments"][1]["liked_by"], [])
        self.assertEqual(result["unread"], 2)
        self.assertEqual(self.invited.await_count, 2)
        raw = stored_text(self.accounts.engine, "acct_heim_")
        for value in (
            "合成",
            "换个看法",
            self.line,
            self.actor,
            self.owner.session_id,
            "synthetic-heim-model",
        ):
            self.assertNotIn(value, raw)

    async def test_character_to_character_post_comment_like_reply_read_and_cleanup(self):
        invitation = self.invitation()
        posted = await self.send("generate", **invitation)
        root = posted["post"]["post_id"]
        self.invited.return_value = generated("另一位的合成评论", True)
        response = await self.send("generate", **self.invitation(post_id=root, character_id=self.other))
        self.assertEqual(response["post"]["liked_by"], [self.other])
        comment = response["post"]["comments"][0]
        self.assertEqual(comment["character_id"], self.other)
        self.invited.return_value = generated("我的合成回复", True)
        await self.send("generate", **self.invitation(post_id=root, reply_to=comment["comment_id"]))
        liked = await self.send("like", post_id=root, liked=True)
        self.assertEqual(liked["post"]["like_count"], 2)
        # No inbox notifications for character-to-character chatter. Keep
        # the old read/pagination checks on events addressed to the player.
        self.assertEqual(liked["unread"], 0)
        mine = await self.comment(root, reply=comment["comment_id"])
        await self.send("generate", **self.invitation(post_id=root, reply_to=mine))
        recent = await self.send("notifications", limit=1)
        rest = await self.send("notifications", before=recent["next_before"])
        events = recent["items"] + rest["items"]
        self.assertEqual([item["kind"] for item in events], ["reply", "like"])
        self.assertEqual(events[1]["comment_id"], mine)
        for _ in range(2):
            self.assertEqual(
                await self.send("read", notification_ids=[events[0]["notification_id"]]),
                {"unread": 1, "server_ms": self.accounts.now_ms()},
            )
        self.switch(sign_up(self.accounts))
        self.assertTrue((await self.send("notifications"))["items"][0]["read"])
        await self.send("delete", post_id=root)
        self.assertEqual((await self.send("notifications"))["unread"], 0)
        await self.send("read", 404, notification_ids=[events[-1]["notification_id"]])
        self.assertIsNone((await self.send("generate", **invitation))["post"])
        self.assertEqual(self.invited.await_count, 4)
        self.model.assert_not_awaited()

    async def test_one_claim_replay_lost_ack_and_rolling_cap(self):
        action = self.invitation()
        finish = receipts.finish

        def commit_then_fail(*args):
            finish(*args)
            raise PublicStoreUnavailable("synthetic acknowledgement loss")

        with patch.object(receipts, "finish", side_effect=commit_then_fail), patch.dict(DAILY, generate=1):
            result = await self.send("generate", **action)
            self.assertEqual(result["status"], "completed")
            self.assertTrue(result["idempotent_replay"])
            self.assertEqual(await self.send("generate", **action), result)
            self.assertEqual(await self.send("generate", 429, **self.invitation()), "heim_daily_limit")
            self.assertEqual((await self.send("receipt", request_id=action["request_id"])), result)
        self.assertEqual(self.invited.await_count, 1)
        with self.accounts.engine.connect() as db:
            self.assertEqual(
                dict(
                    db.execute(
                        text("SELECT scope,count FROM public_rate_limit WHERE subject_hash=:s"),
                        {"s": self.subject},
                    ).all()
                ),
                {"chat_hour": 1, "chat_day": 1},
            )
            self.assertEqual(db.execute(text("SELECT COUNT(*) FROM public_request_cache")).scalar_one(), 0)

    async def test_failed_detail_read_does_not_undo_generation_or_its_charge(self):
        root = await self.publish()
        ask = self.invitation(post_id=root)
        self.invited.return_value = generated("已生成但详情暂不可读", True)
        with patch.object(Feed, "tree", side_effect=PublicStoreUnavailable("synthetic read failure")):
            await self.send("generate", 503, **ask)
        recovered = await self.send("receipt", request_id=ask["request_id"])
        self.assertEqual(recovered["status"], "completed")
        self.assertEqual(recovered["usage"]["total_tokens"], 30)
        self.assertEqual(recovered["post"]["comments"][0]["text"], "已生成但详情暂不可读")
        self.assertEqual(recovered["post"]["liked_by"], [self.actor])
        self.assertEqual(recovered["unread"], 2)
        self.assertEqual(await self.send("generate", **ask), recovered)
        self.assertEqual(self.invited.await_count, 1)

    async def test_timeout_invalid_response_and_lost_commit_are_never_reissued(self):
        root = await self.publish()
        for effect, status in [
            (ProviderRequestError("provider_timeout", 504), "uncertain"),
            (ProviderRequestError("provider_rate_limited", 429), "failed"),
            (RuntimeError("synthetic-secret"), "uncertain"),
        ]:
            action = self.invitation(post_id=root)
            self.invited.side_effect = effect
            result = await self.send("generate", **action)
            self.assertEqual(result["status"], status)
            self.assertEqual(result["usage"]["provider_calls"], 1)
            self.assertNotIn("synthetic-secret", str(result))
            self.assertEqual((await self.send("generate", **action))["status"], status)
        self.invited.side_effect = None
        self.invited.return_value = ('{"text":"forged","like":true,"author":"player"}', {"total_tokens": 13})
        rejected = await self.send("generate", **self.invitation(post_id=root))
        self.assertEqual(rejected["terminal_error"], "heim_output_rejected")
        self.assertEqual(rejected["usage"]["total_tokens"], 13)
        self.invited.return_value = generated("没有收到提交确认", True)
        action = self.invitation(post_id=root)
        with patch.object(receipts, "finish", side_effect=PublicStoreUnavailable("synthetic")):
            self.assertEqual((await self.send("generate", **action))["status"], "pending")
        self.clock.pass_time(minutes=4)
        self.assertEqual((await self.send("generate", **action))["status"], "uncertain")
        self.assertEqual(self.invited.await_count, 5)
        detail = (await self.send("detail", post_id=root))["post"]
        self.assertEqual(
            (detail["text"], detail["like_count"], detail["comments"]), ("今天的合成动态", 0, [])
        )

    async def test_deleted_target_or_revoked_login_during_generation_never_publishes(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def wait_for_change(*args, **kwargs):
            entered.set()
            await release.wait()
            return generated("延迟的合成回复", True)

        self.invited.side_effect = wait_for_change
        root = await self.publish()
        for logout in (False, True):
            entered.clear()
            release.clear()
            comment = await self.comment(root)
            action = self.invitation(post_id=root, reply_to=comment)
            task = asyncio.create_task(self.send("generate", 401 if logout else 200, **action))
            try:
                await asyncio.wait_for(entered.wait(), 5)
                self.assertEqual((await self.send("generate", **action))["status"], "pending")
                if logout:
                    self.accounts.sign_out(self.owner.account_id, self.owner.session_id)
                else:
                    await self.send("delete", post_id=root, comment_id=comment)
            finally:
                release.set()
                await task
            if logout:
                self.switch(sign_up(self.accounts))
            cost = await self.send("receipt", request_id=action["request_id"])
            self.assertEqual(cost["status"], "failed")
            self.assertEqual(cost["usage"]["total_tokens"], 30)
            self.assertEqual(cost["terminal_error"], "session_expired" if logout else "heim_entry_missing")
            self.assertEqual(cost["unread"], 0)
        self.assertEqual(self.invited.await_count, 2)
        self.assertNotIn("延迟的合成回复", str(await self.send("detail", post_id=root)))

    async def test_queue_wait_rechecks_deleted_target_and_expired_session_before_dispatch(self):
        entered, ready = asyncio.Event(), asyncio.Event()
        gate = self.service.chat.gate
        acquire = gate.acquire

        async def queue():
            entered.set()
            await ready.wait()
            await acquire()

        with patch.object(gate, "acquire", side_effect=queue):
            for logout in (False, True):
                entered.clear()
                ready.clear()
                root = await self.publish()
                ask = self.invitation(post_id=root)
                task = asyncio.create_task(self.send("generate", 401 if logout else 404, **ask))
                try:
                    await asyncio.wait_for(entered.wait(), 5)
                    if logout:
                        self.accounts.sign_out(self.owner.account_id, self.owner.session_id)
                    else:
                        await self.send("delete", post_id=root)
                finally:
                    ready.set()
                    await task
                if logout:
                    self.switch(sign_up(self.accounts))
                await self.send("receipt", 404, request_id=ask["request_id"])
        self.invited.assert_not_awaited()

    async def test_browser_credential_scoped_and_validation_error_never_causes_a_second_http_call(self):
        owner = self.accounts.resolve(self.owner.token)
        browser_token, _ = issue_byok_credential(
            self.settings, anonymous_id=owner.subject_id, provider="openai", api_key="synthetic"
        )
        ask = self.invitation(credential=browser_token)
        other = sign_up(self.accounts, "another@example.test")
        self.switch(other)
        await self.send("generate", 401, **ask)
        self.switch(self.owner)
        refusal = httpx.Response(400, json={"error": {
            "type": "invalid_request_error", "param": "temperature", "code": "unsupported_parameter",
        }})
        http = AsyncMock()
        http.post.return_value = refusal
        with (
            patch.object(self.service, "http", http),
            patch("backend.snow_app.heim_circle.generation.simple_completion", simple_completion),
        ):
            first = await self.send("generate", **ask)
            repeat = await self.send("generate", **ask)
        self.assertEqual(first["status"], repeat["status"])
        self.assertNotEqual(first["status"], "completed")
        self.assertTrue(repeat["idempotent_replay"])
        self.assertEqual(first["usage"]["provider_calls"], 1)
        self.assertEqual(http.post.await_count, 1)
        self.assertNotIn(browser_token, stored_text(self.accounts.engine, "acct_heim_"))
