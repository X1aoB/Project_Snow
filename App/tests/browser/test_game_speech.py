"""Real local activity, group, speech and receipt routes. Mock provider and generated sound only."""
import json

import httpx
import pytest

from tests.browser.test_conversation import lose_answer
from tests.browser.site import FENNI, LIFU, MIYA
from tests.browser.test_groups import settled, start_group
from tests.browser.test_inline_rounds import open_truth
from tests.browser.test_preview_feedback import click, preview
from tests.browser.test_preview_voices import choose
from tests.browser.test_subscription_activities import ConnectedPreview
from tests.test_voice_draw import build_library


class Games(ConnectedPreview):
    def _model(self, request):
        if request.method == "POST" and request.url.path.endswith("chat/completions"):
            rows = json.loads(request.content)["messages"]
            prompt = json.loads(rows[-1]["content"])
            if "activity" in prompt:
                after = "游戏已结束" in rows[0]["content"]
                self.spent.append(("after" if after else "play", ""))
                answer = {"text": "现在就去看看窗外的雪吧。" if after else "我想坐在靠窗的座位。",
                          "expression_state": "embarrassed", "stage_motion": "lean_in", "choice": 0}
                return httpx.Response(200, json={"choices":[{"message":{"content":json.dumps(answer)}}],
                                                "usage":{"total_tokens":15}})
        return super()._model(request)


@pytest.fixture(scope="module")
def running_site(tmp_path_factory):
    root = tmp_path_factory.mktemp("played-messages")
    with Games(root, voice_draw_v1=True, voice_library_root=build_library(root / "library"),
               enabled_providers=("deepseek", "openai", "dashscope")).running() as site:
        yield site


def ready(me):
    p = preview(me)
    choose(me)
    me.until("return window.projectSnowVoice?.offered(value)", FENNI)
    me.run("""window.sounds=0;
        const start=AudioBufferSourceNode.prototype.start;
        AudioBufferSourceNode.prototype.start=function(...args){sounds++;return start.apply(this,args)};
        host.go('home');""")
    return p


def face_before_game(me):
    # Account for the game alone. The preceding greeting has no playback proof.
    from tests.browser.test_dialogue_visits import arrivals

    p = ready(me)
    calls, _ = arrivals(me)
    assert me.run("return host.visitCharacter(value)", FENNI)
    p.locator("#arrival-curtain").wait_for(state="hidden")
    me.until("return !host.busy()")
    assert len(calls) == 1 and not me.run("return sounds") and not me.site.count("voice")
    return p


def test_game_speaks_once_then_returns_to_the_same_face_with_no_user_message(visitor, site):
    me = visitor(phone=True)
    p = face_before_game(me)
    p.locator("#message-input").fill("普通聊天的原草稿")
    before = me.run("return host.currentThread().messages.length")
    asks = []
    p.on("request", lambda req: asks.append(req.post_data_json["phase"]) if req.url.endswith("activities/play") else None)
    panel = open_truth(p, face=True)
    panel.locator("textarea").fill("仅本局可见的合成回答")
    click(panel, "回答")
    panel.get_by_role("button", name="接着聊", exact=True).wait_for()
    assert site.count("play") == site.count("voice") == 1 and me.run("return sounds") == 1
    assert p.locator(".play-chat-stage .plate").inner_text() == "芬妮"
    click(p.locator(".play-chat-stage"), "回放声音")
    me.until("return sounds === 2")
    assert site.count("voice") == 1
    with p.expect_request("**/public/v2/activities/play") as handoff:
        click(panel, "接着聊")
    request = handoff.value.post_data_json
    assert not request["published"] and "仅本局" not in request["question"] and "靠窗" not in request["question"]
    me.until("return !host.busy() && !host.state.playingActivity")
    p.locator("#stage-speech").get_by_text("现在就去看看窗外的雪吧。").wait_for()
    assert asks == ["react", "follow"] and site.count("after") == 1
    assert me.run("""const rows=host.currentThread().messages.slice(value);
        return rows.length===1 && rows[0].role==="assistant" && rows[0].expressionState==="embarrassed"
          && rows[0].stageMotion==="lean_in" && rows[0].source==="activity";""", before)
    assert p.locator("#message-input").input_value() == "普通聊天的原草稿"
    assert not p.locator(".play-after").count()
    assert site.count("voice") == 2


@pytest.mark.parametrize("meeting", [False, True])
def test_group_and_meeting_continue_in_place_without_an_analyst_line(visitor, site, meeting):
    me = visitor(phone=meeting)
    p = ready(me)
    if meeting:
        p.locator(".home-tiles").get_by_text("基地日常").click()
        sheet = p.locator("dialog.activity-sheet[open]")
        click(sheet, "找人一起玩")
        sheet.locator("[data-kind=truth]").click()
        sheet.get_by_role("radio", name="面对面小聚").click()
        for cid in (FENNI, LIFU):
            sheet.locator(f'.play-people [data-cid="{cid}"]').click()
        click(sheet, "进入小聚并开始")
        panel = p.locator(".play-chat-controls")
    else:
        start_group(me, FENNI, LIFU)
        p.locator(".group-composer textarea[aria-label]").first.fill("群里原有的草稿")
        panel = open_truth(p)
    panel.locator("textarea").fill("合成雏菊回答")
    click(panel, "回答")
    click(panel, "问里芙")
    panel.get_by_role("button", name="接着聊", exact=True).wait_for()
    assert site.count("play") == 2 and site.count("voice") == 1 and me.run("return sounds===1")
    assert me.run("return document.body.scrollWidth <= innerWidth + 1")
    with p.expect_request("**/public/v2/group/chat/stream") as dispatch, p.expect_response("**/public/v2/group/chat/stream") as response:
        click(panel, "接着聊")
    chat = dispatch.value.post_data_json["chat"]
    if meeting:
        assert chat["participants"] == [FENNI, LIFU] and bool(chat["state_package"]), (len(chat["participants"]), len(chat["state_package"]))
        assert chat["location"] == me.run("return host.groups().gathering.location") and chat["location"] != "基地"
    assert response.value.ok
    assert chat["trigger"] == "continue" and not chat["content_blocks"]
    assert "刚结束真心话" in chat["topic"] and "2 位" in chat["topic"]
    assert "合成雏菊" not in str(chat) and "靠窗的座位" not in str(chat)
    assert chat["mentions"] == [LIFU]
    messages = settled(me, 1)
    assert messages[1]["who"] == LIFU and not messages[0]["text"]
    if not meeting:
        assert p.locator(".group-composer textarea[aria-label]").first.input_value() == "群里原有的草稿"
    else:
        assert me.run("return host.groups().gathering?.id===value", chat["gathering_id"])


@pytest.mark.parametrize("game", ["match", "poll"])
def test_only_open_match_explanations_are_read_aloud(visitor, site, game):
    me = visitor(phone=True)
    p = ready(me)
    start_group(me, FENNI, LIFU)
    p.locator(".start-games").click()
    box = p.locator("dialog.activity-sheet[open]")
    box.locator(f"[data-kind={game}]").click()
    click(box, "在这里开始")
    room, feed = p.locator(".play-chat-controls"), p.locator(".play-chat-feed")
    with p.expect_response("**/public/v2/activities/play") as response:
        room.locator(".play-chat-choices .btn").last.click()
    reveal = "公布票数" if game == "poll" else "一起翻牌"
    room.get_by_role("button", name=reveal).wait_for()
    assert not site.count("voice") and not me.run("return sounds")
    assert feed.locator("article").count() == 1 and not feed.locator(".replay-speech").count()
    click(room, reveal)
    room.get_by_role("button", name="接着聊", exact=True).wait_for()
    assert site.count("play") == 2
    if game == "poll":
        assert "answers" not in response.value.json() and not site.count("voice")
        assert feed.locator("article").count() == 1 and not feed.locator(".replay-speech").count()
        with p.expect_request("**/public/v2/group/chat/stream") as dispatch:
            click(room, "接着聊")
        chat = dispatch.value.post_data_json["chat"]
        assert "各项票数为" in chat["topic"] and not chat["mentions"] and not chat["content_blocks"]
        assert "靠窗" not in str(chat)
        settled(me, 1)
    else:
        assert me.run("return sounds") == site.count("voice") == 1
        assert len(response.value.json()["answers"]) == 2
        assert feed.locator('article[data-speaker=""] .replay-speech').count() == 0
        click(feed, "回放声音")
        me.until("return sounds===2")
        click(room, "记入手账")
        room.wait_for(state="detached")
        p.locator(".group-surface [data-play-note]").click()
        click(box, "回放声音")
        me.until("return sounds===3")
        assert site.count("voice") == 1 and site.count("play") == 2


def test_lost_face_follow_fetches_receipt_and_no_second_paid_answer(visitor, site):
    me = visitor()
    p = face_before_game(me)
    panel = open_truth(p, face=True)
    click(panel, "跳过我的回答")
    panel.get_by_role("button", name="接着聊", exact=True).wait_for()
    lose_answer(p, "**/public/v2/activities/play")
    click(panel, "接着聊")
    with p.expect_response("**/public/v2/activities/receipt") as receipt:
        click(panel, "查询原结果")
    assert receipt.value.ok
    me.until("return !host.state.playingActivity")
    assert site.count("after") == site.count("voice") == 1
    assert me.run("return host.currentThread().messages.filter(m=>m.source==='activity').length") == 1


def test_partial_room_never_shares_results_with_absent_members(visitor, site):
    me = visitor()
    p = ready(me)
    start_group(me, FENNI, LIFU)
    p.locator(".start-games").click()
    box = p.locator("dialog.activity-sheet[open]")
    box.locator("[data-kind=truth]").click()
    box.locator(f'.play-people [data-cid="{LIFU}"]').click()
    click(box, "在这里开始")
    room = p.locator(".play-chat-controls")
    click(room, "跳过我的回答")
    room.get_by_role("button", name="记入手账", exact=True).wait_for()
    assert not room.get_by_role("button", name="接着聊", exact=True).count()
    click(room, "结束本局")
    assert me.run("return (await host.groups().client.store.state()).messages.length") == 0
    assert site.count("play") == site.count("voice") == 1


def test_failed_game_continuation_cannot_be_readdressed_to_a_new_roster(visitor, site):
    me = visitor(expected=("422 /public/v2/group/chat/stream",))
    p = ready(me)
    start_group(me, FENNI, LIFU)
    panel = open_truth(p)
    click(panel, "跳过我的回答")
    click(panel, "问里芙")

    requests = []

    def reject(route):
        requests.append(route.request.post_data_json["chat"]["trigger"])
        route.fulfill(status=422, json={"detail": {"code": "invalid_group_mention"}})

    p.route("**/public/v2/group/chat/stream", reject)
    click(panel, "接着聊")
    retry = p.locator('[data-round="again"]')
    retry.click()
    confirmation = p.locator("dialog[open]").get_by_role("button", name="再发一次", exact=True)
    confirmation.wait_for()
    assert requests == ["continue"]
    me.run("""const {client,selectedId}=host.groups();
        const g=(await client.store.state(selectedId)).groups.find(g=>g.groupId===selectedId);
        await client.store.edit(selectedId,[...g.members,value],g.title);
        await client.refresh();""", MIYA)
    assert not retry.count()
    assert "群成员变了" in p.locator(".round-trouble").inner_text()
    confirmation.click()
    me.until("return !document.querySelector('dialog') && !host.busy()")
    assert me.run("return (await host.groups().client.store.state()).records.length") == 1
    assert requests == ["continue"]
