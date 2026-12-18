"""Explicit follow-up while the first round still owns the generation lock."""
import threading

import pytest

from tests.browser.site import FENNI, LIFU, MIYA
from tests.browser.test_groups import say, settled, start_group
from tests.browser.test_preview_feedback import preview, running_site  # noqa: F401


def room(me):
    page = preview(me)
    me.scene_settled()
    start_group(me, FENNI, LIFU, MIYA)
    requests = []

    def observe(request):
        if request.url.endswith("/group/chat/stream"):
            requests.append(request.post_data_json["chat"]["round_seq"])
        elif request.url.endswith("/group/chat/stop"):
            requests.append("stop")

    page.on("request", observe)
    return page, requests


@pytest.mark.parametrize("change", [
    "none", "edit", "late_edit", "reopen", "account", "writer", "membership", "missing_ack", "failure", "partial"
])
def test_follow_up_during_memory_delivery(visitor, change):
    me = visitor(phone=True)
    page, requests = room(me)
    # Pause only the first memory handoff. The response and IndexedDB commit are real.
    me.run("""const c=host.groups().client, deliver=c.deliverMemories.bind(c), stop=c.stop.bind(c), send=c.send.bind(c);
        window.checks={stops:0};
        c.deliverMemories=async (...args)=>{
            c.deliverMemories=deliver;
            await new Promise(resolve=>checks.release=resolve);
            return deliver(...args);
        };
        c.stop=async (...args)=>{
            checks.stops++;
            const ack=await stop(...args);
            checks.checked=true;
            return value==='missing_ack'?null:ack;
        };
        c.send=async (...args)=>{
            c.send=send;
            const result=await send(...args);
            checks.finished=true;
            if(value==='failure')return null;
            return value==='partial'?{...result,disposition:'partial'}:result;
        }""", change)
    say(me, "@芬妮 第一轮")
    settled(me, 1)
    me.until("return !!checks.release && !!host.groups().client.active")
    field = page.locator(".group-composer textarea[aria-label]").first
    second = "@芬妮 第二轮"
    field.fill(second)
    page.get_by_role("button", name="插话", exact=True).click()
    page.locator(".group-composer").evaluate("form=>form.requestSubmit()")
    me.until("return checks.checked")
    assert requests == [1] and me.run("return checks.stops") == 1
    if change == "edit":
        field.fill("已修改")
    elif change == "late_edit":
        me.run("""const h=host.groups().client.host, read=h.historyForMember.bind(h);
            h.historyForMember=async (...args)=>{
                h.historyForMember=read;
                await new Promise(resolve=>checks.resume=resolve);
                return read(...args);
            }""")
    elif change == "reopen":
        me.run("""const g=host.groups(), id=g.selectedId;
            g.leave(); await host.openGroup(id)""")
        field.fill(second)
    elif change == "account":
        me.run("host.state.account={...host.state.account,session_id:'other-synthetic-session'}")
    elif change == "writer":
        me.run("await host.groups().client.store.claimWriter()")
    elif change == "membership":
        me.run("""const g=host.groups();
            await g.client.store.updateLocal(g.selectedId, group=>{group.membershipRevision++});
            await g.client.refresh()""")
    me.run("checks.release()")
    if change == "late_edit":
        me.until("return !!checks.resume")
        field.fill("已修改")
        me.run("checks.resume()")
    me.until("return checks.finished && !host.busy() && !host.groups().client.active")
    if change == "none":
        settled(me, 2)
        assert requests == [1, 2]
        assert not field.input_value()
    else:
        assert requests == [1]
        assert field.input_value() == ("已修改" if change in ("edit", "late_edit") else second)
    assert me.run("""const s=await host.groups().client.store.state();
        return s.records.length===value && s.records.every(r=>r.phase==='committed') &&
          s.messages.filter(m=>m.role==='user').length===value""", len(requests))


def test_real_interruption_waits_for_final_confirmation(visitor, site, monkeypatch):
    me = visitor(phone=True)
    page, requests = room(me)
    started, release = threading.Event(), threading.Event()
    sources = site.app.state.group_service.sources
    original = sources.speaker_rules

    def pause(*args, **kwargs):
        started.set()
        assert release.wait(timeout=12)
        return original(*args, **kwargs)

    monkeypatch.setattr(sources, "speaker_rules", pause)
    page.expose_function("preparingSpeaker", started.is_set)
    try:
        say(me, "@芬妮 第一轮")
        me.until("return window.preparingSpeaker()")
        with page.expect_response("**/public/v2/group/chat/stop") as ack:
            say(me, "@芬妮 第二轮")
        assert ack.value.ok and ack.value.json()["disposition"] == "stopped" and ack.value.json()["in_progress"]
        assert requests == [1, "stop"]
    finally:
        release.set()
    settled(me, 1)
    assert requests == [1, "stop", 2]
    assert me.run("""const s=await host.groups().client.store.state();
        return s.records.length===2 && s.records.filter(r=>r.stopped).length===1 &&
            s.records.every(r=>r.phase==='committed')""")
