"""Rooms, local drafts and read-only activity boundaries, using synthetic dialogue only."""
import pytest

from tests.browser.site import FENNI, LIFU, MIYA
from tests.browser.test_groups import start_group
from tests.browser.test_preview_feedback import click, preview, shot


def rounds(me):
    requests = []

    def respond(route):
        ask = route.request.post_data_json
        requests.append((ask["phase"], list(ask["participants"]), ask["published"]))
        route.fulfill(json={"request_id": ask["request_id"], "usage": {"provider_calls": 1},
                            "answers": [{"text": "我会挑下过雨的那天。"}]})

    me.page.route("**/public/v2/activities/play", respond)
    me.page.route("**/public/v2/activities/note", lambda route: route.fulfill(json={"memories": {}}))
    return requests


def open_truth(p, *, face=False):
    p.locator("#stage-activities" if face else ".start-games").click()
    sheet = p.locator("dialog.activity-sheet[open]")
    sheet.locator("[data-kind=truth]").click()
    click(sheet, "在这里开始")
    room = p.locator(".play-chat-controls")
    room.wait_for()
    assert not sheet.count()
    return room


@pytest.mark.parametrize("phone", [True, False])
def test_single_stage_keeps_regular_draft_outside_truth(visitor, site, phone):
    from tests.browser.test_dialogue_visits import arrivals

    me = visitor(phone=phone)
    p = preview(me)
    requests = rounds(me)
    greetings, _ = arrivals(me)
    assert me.run("return host.visitCharacter(value)", FENNI)
    p.locator("#arrival-curtain").wait_for(state="hidden")
    me.until("return !host.busy()")
    p.locator("#message-input").fill("还没发的普通草稿")
    room = open_truth(p, face=True)
    assert p.locator("#stage-dialogue .play-chat-stage").is_visible()
    assert not p.locator("#message-input").is_visible()
    room.locator("textarea").fill("这句仅在真心话里出现")
    click(room, "回答")
    done = room.get_by_role("button", name="记入手账", exact=True)
    done.wait_for()
    assert p.locator(".play-chat-stage .plate").inner_text() == "芬妮"
    assert requests == [("react", [FENNI], ["这句仅在真心话里出现"])]
    shot(me, "inline-face-" + ("touch" if phone else "desktop"))
    done.click()
    room.wait_for(state="detached")
    assert p.locator("#message-input").input_value() == "还没发的普通草稿"
    assert not p.locator(".play-after").count()
    assert not me.run("return JSON.stringify(host.currentThread().messages).includes('仅在真心话')")
    assert not me.run("return host.groups().rows().length")
    assert len(greetings) == 1
    assert not site.spent


@pytest.mark.parametrize("phone", [True, False])
def test_group_round_changes_neither_group_nor_private_history(visitor, site, phone):
    me = visitor(phone=phone)
    p = preview(me)
    requests = rounds(me)
    start_group(me, FENNI, LIFU)
    first = me.run("return host.groups().selectedId")
    ordinary = p.locator(".group-composer textarea[aria-label]").first
    ordinary.fill("老群的未发草稿")
    room = open_truth(p)
    room.locator("textarea").fill("还没回答")
    click(room, "暂停")
    assert ordinary.input_value() == "老群的未发草稿"
    start_group(me, FENNI, MIYA)
    second = me.run("return host.groups().selectedId")
    assert second and second != first
    assert not room.count() and not ordinary.input_value()
    me.run("return host.openGroup(value)", first)
    p.locator(".start-games").click()
    room.locator("textarea").wait_for()
    assert room.locator("textarea").input_value() == "还没回答"
    click(room, "回答")
    click(room, "问里芙")
    room.get_by_role("button", name="记入手账", exact=True).wait_for()
    assert len(requests) == 2 and requests[-1][2] == ["还没回答", "我会挑下过雨的那天。"]
    assert p.locator(".play-chat-feed article").count() == 4
    assert me.run("return document.body.scrollWidth <= innerWidth + 1")
    shot(me, "inline-group-" + ("touch" if phone else "desktop"))
    click(room, "记入手账")
    room.wait_for(state="detached")
    assert ordinary.input_value() == "老群的未发草稿"
    assert not me.run("return (await host.groups().client.store.state()).messages.length")
    p.locator(".group-surface [data-play-note]").click()
    box = p.locator("dialog.activity-sheet[open]")
    assert "还没回答" in box.inner_text()
    click(box, "关闭")
    me.run("await host.openGroup(value)", second)
    assert not p.locator(".group-surface [data-play-note]").count()
    assert not ordinary.input_value()
    me.run("""const {client}=host.groups();
        await client.store.edit(value.id, value.people, '新成员加入');
        await client.refresh();await host.openGroup(value.id);""", {"id": first, "people": [FENNI, MIYA]})
    assert not p.locator(".group-surface [data-play-note]").count()
    assert not site.spent


def test_meeting_created_for_truth_saves_read_only_even_without_chat_messages(visitor, site):
    me = visitor(phone=True)
    p = preview(me)
    requests = rounds(me)
    p.locator(".home-tiles").get_by_text("基地日常").click()
    sheet = p.locator("dialog.activity-sheet[open]")
    click(sheet, "找人一起玩")
    sheet.locator("[data-kind=truth]").click()
    sheet.get_by_role("radio", name="面对面小聚").click()
    for cid in (LIFU, FENNI):
        sheet.locator(f'.play-people [data-cid="{cid}"]').click()
    click(sheet, "进入小聚并开始")
    room = p.locator(".group-composer .play-chat-controls")
    click(room, "跳过我的回答")
    click(room, "问芬妮")
    click(room, "记入手账")
    room.wait_for(state="detached")
    assert len(requests) == 2 and not site.spent
    assert not p.locator(".play-after").count()
    assert not p.locator(".group-composer textarea[aria-label]").first.input_value()
    click(p, "结束小聚")
    memories = p.locator(".meeting-memories[open]")
    memories.get_by_text("活动手账").click()
    sheet.locator(".play-line").nth(1).wait_for()
    assert not sheet.locator("input,textarea").count()
    assert not me.run("return host.groups().rows().length")
    assert not site.spent
