"""Count actual arrival requests, including refresh/reconciliation, on a temporary site."""
import pytest

from tests.browser.site import FENNI, LIFU
from tests.browser.test_preview_feedback import preview, running_site  # noqa: F401
from tests.browser.test_voice_channels import change


def arrivals(me, hold=False):
    calls, pending = [], []

    def greet(route):
        data = route.request.post_data_json
        calls.append((data["arrival_id"], route.request.headers.get("x-snow-recovery-only")))
        response = {"arrival_id": data["arrival_id"], "character_id": data["character_id"], "reaction": {
            "content_blocks": [{"type": "speech", "text": "来了。"}], "expression_state": "neutral"}}
        if hold and len(calls) == 1:
            pending.append(route)
        else:
            route.fulfill(json=response)

    me.page.route("**/public/v2/presence/arrival", greet)
    return calls, pending


def visit(me):
    assert me.run("return await host.visitCharacter(value)", FENNI)
    me.until("return !host.busy() && host.currentThread().channel === 'in_person'")


@pytest.mark.parametrize("phone", [True, False])
def test_returning_to_the_stage_is_not_a_second_paid_visit(visitor, phone):
    me = visitor(phone=phone)
    preview(me)
    calls, _ = arrivals(me)
    visit(me)
    assert len(calls) == 1
    change(me, "text")
    change(me, "in_person")
    assert len(calls) == 1
    change(me, "text")
    me.page.reload()
    me.started()
    me.until("return !host.busy() && host.currentThread()?.channel === 'text'")
    change(me, "in_person")
    assert len(calls) == 1
    assert me.run("return host.currentThread().messages.filter(m => m.source === 'presence_arrival').length") == 1
    change(me, "text")
    me.run("host.go('home')")
    visit(me)
    assert len(calls) == 2
    assert calls[0][0] != calls[1][0]


def test_reloading_an_inflight_visit_only_recovers_the_original_request(visitor):
    me = visitor(phone=True)
    preview(me)
    calls, pending = arrivals(me, hold=True)
    with me.page.expect_request("**/public/v2/presence/arrival"):
        me.run("void host.visitCharacter(value); void host.visitCharacter(value)", FENNI)
    for _ in range(100):
        if pending:
            break
        me.page.wait_for_timeout(20)
    assert len(pending) == 1
    me.page.reload()
    me.started()
    me.until("""return !host.busy() && host.currentThread()?.messages.filter(
        m => m.source === 'presence_arrival').length === 1""")
    assert calls == [(calls[0][0], None), (calls[0][0], "1")]
    change(me, "text")
    change(me, "in_person")
    assert len(calls) == 2


def test_return_after_another_visit_and_explicit_letter_visit_each_greet_but_a_new_day_does_not(visitor, site):
    me = visitor(phone=True)
    page = preview(me)
    calls, _ = arrivals(me)
    visit(me)
    change(me, "text")
    with page.expect_request("**/public/v2/chat/stream"):
        me.say("你好")
    me.until("""return !host.busy() && host.currentThread().messages.some(m =>
        m.role === 'assistant' && m.source === 'chat' && m.status === 'sent')""")
    # Letters require the sender and recipient to be in different places.
    other = me.run("""return host.state.characters.find(c => c.character_id !== value &&
        host.presenceOf(c.character_id).location !== host.here())?.character_id""", FENNI)
    assert other
    assert me.run("return await host.visitCharacter(value)", other)
    assert len(calls) == 2
    assert me.run("return await host.openCharacter(value)", FENNI)
    page.unroute("**/public/v2/letters")
    me.run("""await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false}}}, true);
        const {proactive} = await host.features();
        await proactive.enable({acceptedCostNotice:true, duration:'tab'});
        void proactive.letter(value)""", FENNI)
    me.until("""return !host.state.typingByCharacter.has(value) &&
        host.currentThread().messages.some(m=>m.source==='letter')""", FENNI)
    assert site.count("letter") == 1
    change(me, "in_person")
    assert len(calls) == 3  # The previous face-to-face visit was with someone else.
    change(me, "text")
    page.reload()
    me.started()
    me.until("return !host.busy() && host.currentThread()?.channel === 'text'")
    menu = me.run("return host.currentThread().messages.find(m => m.source === 'letter')?.id")
    assert menu
    page.locator(f'#timeline [data-message-menu="{menu}"]').click()
    page.get_by_role("menuitem", name="去找她").click()
    me.until("return !host.busy() && host.currentThread().channel === 'in_person'")
    assert len(calls) == 4
    change(me, "text")
    me.run("""const t = host.currentThread(); t.localDayKey = '2001-01-01';
        host.state.dayContinuityPreference = 'start_today'; window.oldSegment = t.conversationSegmentId""")
    change(me, "in_person")
    assert me.run("return oldSegment !== host.currentThread().conversationSegmentId")
    assert len(calls) == 4
    assert len({request_id for request_id, _ in calls}) == 4


@pytest.mark.parametrize("kind,finished,owner,remain", [
    ("communicator", True, "old", False),
    ("communicator", False, "old", True),
    ("communicator", True, "new", True),
    ("stage", True, "old", True),
])
def test_switch_cancels_only_the_finished_communicator_owner(visitor, kind, finished, owner, remain):
    me = visitor(phone=True)
    preview(me)
    assert me.run("return await host.openCharacter(value)", FENNI)
    # Hold the delay between network completion and the final text bubble.
    result = me.run("""const {from,to,kind,finished,owner}=value, state=host.state;
        const queue={characterId:from,requestId:'old',kind,running:true,terminal:true,
            controller:new AbortController(),blocks:[],visibleCount:0};
        const typing={channel:'text',requestId:owner,networkDone:finished};
        state.typingByCharacter.set(from,typing);
        state.presentationByCharacter.set(from,queue);
        await host.openCharacter(to);
        await wait(40);
        return [state.selected===to, queue.cancelled, queue.controller.signal.aborted,
          state.presentationByCharacter.has(from),state.typingByCharacter.get(from)===typing]""",
        {"from":FENNI, "to":LIFU, "kind":kind, "finished":finished, "owner":owner})
    assert result == [True, True, True, False, remain]
