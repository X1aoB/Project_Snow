"""Unrelated receipts must not strand a writable composer after a failed response."""
from tests.browser.site import FENNI, LIFU, MIYA
from tests.browser.test_groups import say, start_group


def test_unsettled_summary_leaves_manual_chat_and_only_queries_the_original_receipt(visitor, site):
    me = visitor(phone=True)
    start_group(me, LIFU, MIYA)
    say(me, "先把这一轮留在群里")
    me.until("return !host.busy() && (await host.groups().client.store.state()).messages.some(m=>m.role==='character')")
    group_id, request_id = me.run("""
        const c=host.groups().client, db=c.store, g=(await db.state()).groups[0];
        const id=crypto.randomUUID();
        const record=await db.begin({endpoint:'/public/v2/group/chat/summarize',
          envelope:{protocol:'public-group-summary-v1',summary:{
            group_id:g.groupId,request_id:id,members:g.members,former_members:g.formerMembers,
            summary_through_seq:g.summaryThroughSeq,history_summary:g.summary,target_through_seq:1}}});
        await db.commit(record,[],{phase:'recovering',errorCode:'network_error'});
        await c.refresh();
        return [g.groupId,id];
    """)
    page = me.page
    page.get_by_text("群聊前情的结果", exact=False).wait_for()
    assert me.run("return host.groups().unresolved && !host.busy()")
    field = page.locator(".group-composer textarea[aria-label]").first
    field.fill("不删掉草稿")
    assert page.locator(".group-composer .csend").is_enabled()
    me.run("await host.openCharacter(value)", FENNI)
    me.say("手动聊天仍可用")
    me.until("return !host.busy() && (await host.messagesOf(value)).some(m=>m.role==='assistant' && m.status==='sent')", FENNI)
    me.run("await host.openGroup(value)", group_id)
    field.wait_for()
    assert field.input_value() == "不删掉草稿"
    say(me, "继续原来的聊天")
    me.until("""const c=host.groups().client;
      return !host.busy() && (await c.store.state()).records.filter(r=>r.operation==='chat'&&r.phase==='committed').length===2""")
    spent_before = len(site.spent)
    calls = []

    def receipt(route):
        req = route.request
        envelope = req.post_data_json
        assert req.headers.get("x-snow-recovery-only") == "1"
        assert "credential" not in envelope["summary"]
        calls.append(envelope["summary"]["request_id"])
        route.fulfill(json=dict(protocol=envelope["protocol"], request_id=request_id,
                                group_id=group_id, summary="已确认", summary_through_seq=1, usage=None))

    page.route("**/public/v2/group/chat/summarize", receipt)
    page.get_by_role("button", name="看看结果").click()
    me.until("return !host.groups().unresolved && !host.busy()")
    assert calls == [request_id]
    assert len(site.spent) == spent_before
    assert not page.get_by_role("button", name="看看结果").count()
    assert me.run("""const s=await host.groups().client.store.state();
        return s.messages.filter(m=>m.role==='user').length===2 && s.groups[0].summary==='已确认'""")


def test_empty_speaker_result_unlocks_without_erasing_history(visitor, site):
    me = visitor(phone=True, expected=("422 /public/v2/group/chat/stream",))
    start_group(me, LIFU, MIYA)
    page = me.page
    page.route("**/public/v2/group/chat/stream", lambda route: route.fulfill(
        status=422, json={"detail": {"code": "generation_validation"}}), times=1)
    say(me, "这次没人说话")
    page.locator(".round-trouble").wait_for()
    me.until("return !host.busy() && !host.groups().unresolved")
    field = page.locator(".group-composer textarea[aria-label]").first
    field.fill("下一句")
    page.locator(".group-composer .csend").click()
    me.until("return !host.busy() && (await host.groups().client.store.state()).messages.some(m=>m.role==='character')")
    assert me.run("""const s=await host.groups().client.store.state();
        return s.records.filter(r=>r.operation==='chat').map(r=>r.phase).sort()""") == ["committed", "failed"]
    assert site.count("group") > 0
