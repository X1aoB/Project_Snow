"""Browser -> isolated site -> speaker transport -> IndexedDB -> private chat."""
import base64
import json
from types import SimpleNamespace

import pytest

from backend.snow_app.dialogue_history import sign_link
from backend.snow_app.group_speaker_round import RoundCalls
from tests.browser.site import FENNI, LIFU, MIYA
from tests.browser.test_groups import settled, start_group
from tests.browser.test_preview_feedback import click, preview, running_site  # noqa: F401


@pytest.mark.parametrize("phone", [True, False])
def test_speaker_handoff_in_persisted_room_and_back_to_the_participant(visitor, site, monkeypatch, phone):
    me = visitor(phone=phone)
    page = preview(me)
    seen = []
    evidence = []
    complete = RoundCalls.complete
    settings = site.app.state.chat_service.public_settings

    async def check(self, purpose, cid, system, prompt, max_tokens):
        if purpose == "speaker":
            seen.append((cid == FENNI, "own_continuity" in prompt, bool(prompt.get("user_supplied_context", {}).get("group_name"))))
            cues = prompt.get("own_continuity", [])
            text = ("@芬妮 刚才呢？", "@芬妮 接下来呢？")
            matches = len(evidence) < 2 and prompt.get("user_input") == [{"type":"message", "text":text[len(evidence)]}]
            evidence.append((matches, len(prompt.get("untrusted_continuity", {}).get("rounds", [])),
                             any(c.get("from") == "偶遇" and c.get("activity") == "手工制作" for c in cues)))
            assert "speaker_links" not in prompt and "一起折纸飞机" not in json.dumps(prompt, ensure_ascii=False)
        return await complete(self, purpose, cid, system, prompt, max_tokens)

    monkeypatch.setattr(RoundCalls, "complete", check)

    def arrival(route):
        data = route.request.post_data_json
        binding = json.loads(base64.urlsafe_b64decode(data["session_context_package"].split(".")[0] + "==="))["subject_binding"]
        blocks = [{"type":"speech", "text":"我们一起折纸飞机吧。"}]
        link = sign_link(settings, binding, SimpleNamespace(character_id=FENNI, segment_id=data["segment_id"]),
                         blocks, encounter=True)
        route.fulfill(json={"arrival_id":data["arrival_id"], "character_id":FENNI, "reaction": {
            "content_blocks":blocks, "expression_state":"happy", "dialogue_link":link}})

    page.route("**/public/v2/presence/arrival", arrival)
    assert me.run("return host.visitCharacter(value)", FENNI)
    me.run("host.go('home')")
    page.reload()
    me.started()
    me.until("return !host.busy() && host.groups()")
    start_group(me, FENNI, LIFU, MIYA)
    form = page.locator(".group-composer")
    field = form.get_by_role("textbox", name="输入消息")
    send = form.get_by_role("button", name="发送", exact=True)
    field.fill("@芬妮 刚才呢？")
    send.click()
    settled(me, 1)
    assert seen[0] == (True, True, True)
    field.fill("@芬妮 接下来呢？")
    send.click()
    me.until("""const s=await host.groups().client.store.state();
        return s.records.filter(r=>r.phase==='committed').length === 2""")
    assert seen[1] == (True, True, True)
    assert evidence[:2] == [(True, 0, True), (True, 1, True)]
    page.locator(".group-surface .start-gathering").click()
    dialog = page.get_by_role("dialog", name="发起小聚")
    assert not any("房间" in name or "宿舍" in name for name in dialog.locator(".place-pills button").all_text_contents())
    click(dialog, "开始小聚")
    me.until("return !!host.groups().gathering && !host.busy()")
    me.until("""const s = await host.groups().client.store.state();
        return s.records.some(r=>r.phase==='committed' && r.snapshot.envelope.chat.gathering_id)""")
    assert len(seen) == 5
    assert all(owns == has_context and not named for owns, has_context, named in seen[-3:])
    assert all(owner == row[2] for (owner, _, _), row in zip(seen[-3:], evidence[-3:]))
    me.until("""const row = await host.storeGet('app_state', 'dialogue_context_v1:'+value);
        return row?.memories?.some(item=>item.memory.source_message_ids[0]?.startsWith('group:in_person:'))""", FENNI)
    me.run("await host.groups().endGathering()")
    page.reload()
    me.started()
    me.until("return !host.busy()")
    assert me.run("return host.openCharacter(value)", FENNI)
    with page.expect_request("**/public/v2/chat/stream") as sent:
        me.say("还记得刚才大家说了什么？")
    data = sent.value.post_data_json
    assert any(item["memory"]["memory_id"].startswith("g:") for item in data["memory_candidates"])
    me.until("return !host.busy()")


def test_committed_round_keeps_next_draft_until_final_refresh(visitor, site):
    me = visitor(phone=False)
    page = preview(me)
    me.scene_settled()
    start_group(me, FENNI, LIFU, MIYA)
    # Hold the final IndexedDB read, after the transport stops accepting interruptions.
    me.run("""const client = host.groups().client, refresh = client.refresh.bind(client);
        client.refresh = async (record, ...args) => {
            if (record?.operation === 'chat' && !client.active) {
                client.refresh = refresh;
                await new Promise(resolve => window.finishGroupRefresh = resolve);
            }
            return refresh(record, ...args);
        }""")
    form = page.locator(".group-composer")
    field = form.get_by_role("textbox", name="输入消息")
    button = form.locator("button[type=submit]")
    field.fill("@芬妮 第一轮")
    button.click()
    settled(me, 1)
    me.until("return !!window.finishGroupRefresh && host.busy() && !host.groups().client.active")
    second = "@芬妮 第二轮"
    try:
        field.fill(second)
        assert button.is_disabled() and button.get_attribute("aria-label") == "发送"
    finally:
        me.run("window.finishGroupRefresh()")
    me.until("return !host.busy() && !host.groups().unresolved")
    assert field.input_value() == second and button.is_enabled() and site.count("group") == 1
    button.click()
    settled(me, 2)
    assert site.count("group") == 2 and not field.input_value()
    assert me.run("""const s=await host.groups().client.store.state();
        return s.records.length === 2 && s.records.every(r=>r.phase==='committed' && !r.stopped)
            && s.messages.filter(m=>m.role==='user').length === 2""")


def test_synced_history_rebuilds_only_the_current_conversations_keys(visitor):
    me = visitor(phone=True)
    page = preview(me)
    me.run("""await host.openCharacter(value);
        const t = host.currentThread(), records=[], now=Date.now();
        for (let i=0;i<92;i++) records.push(host.normalizeMessage({
          id:'fresh-'+i, characterId:value, status:'sent', role:i===0||i%2===1?'assistant':'user',
          source:i===0?'letter':'chat', content:'合成', createdAt:now-150000+i*1000,
          conversationSegmentId:t.conversationSegmentId, communicationChannel:'text'}));
        records.push({...records[0],id:'other-period',conversationSegmentId:crypto.randomUUID()});
        const meta = await host.storeGet('threads',value);
        await host.writeHistoryRows({threads:[{...meta,messageCount:records.length}],messages:records})""", FENNI)
    page.reload()
    me.started()
    me.until("return !host.busy() && !!host.currentThread()?.hasOlderMessages")
    assert me.run("return host.currentThread().historyPins.letter === 'fresh-0'")
    with page.expect_request("**/public/v2/chat/stream") as sent:
        me.say("今天呢？")
    history = sent.value.post_data_json["chat"]["recent_history"]
    assert sum(row.get("origin") == "letter" for row in history) == 1 and len(history) <= 24
    me.until("return !host.busy()")
    me.run("await host.writeHistoryRows({removeMessages:['fresh-0']})")
    with page.expect_request("**/public/v2/chat/stream") as sent:
        me.say("再看看")
    assert all(not row.get("origin") for row in sent.value.post_data_json["chat"]["recent_history"])
    me.until("return !host.busy()")


def test_oversize_history_keeps_the_encounter_and_recent_whole_exchanges(visitor):
    me = visitor(phone=True)
    page = preview(me)
    me.run("""await host.openCharacter(value);
        const t=host.currentThread(), now=Date.now();
        for (let i=0;i<23;i++) t.messages.push(host.normalizeMessage({
          id:'synthetic-'+i, characterId:value, status:'sent', role:i%2?'user':'assistant',
          source:i?'chat':'presence_arrival', encounter:!i, content:i?'语'.repeat(1250)+i:'偶遇',
          conversationSegmentId:t.conversationSegmentId, createdAt:now-30000+i*1000,
          communicationChannel:i?'text':'in_person'}))""", FENNI)
    with page.expect_request("**/public/v2/chat/stream") as sent:
        me.say("再接着说")
    assert len(sent.value.post_data_buffer) <= 63 * 1024
    history = sent.value.post_data_json["chat"]["recent_history"]
    assert 3 <= len(history) < 23 and history[0]["origin"] == "encounter"
    assert [m["role"] for m in history[1:]] == ["user","assistant"] * (len(history)//2)
    assert history[-1]["content_blocks"][0]["text"].endswith("22")
    me.until("return !host.busy()")
    assert me.run("""const fit=window.__projectSnowTest.fitPublicRequestPayload;
        const limit=65536, exact={message:"x".repeat(limit-JSON.stringify({message:""}).length)};
        if (fit(exact,{targetBytes:limit}).message!==exact.message) return false;
        try { fit({message:exact.message+"!"},{targetBytes:limit+1}); }
        catch(e) { return e.message==="request_too_large"; }
        return false""")
