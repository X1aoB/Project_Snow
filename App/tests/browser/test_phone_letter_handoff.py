"""Leave a live, frozen page in the same storage partition as the restricted worker."""
from copy import copy
from time import monotonic

import pytest

from tests.browser.site import LIFU, MIYA
from tests.browser.test_groups import start_group
from tests.browser.test_phone_invitation import check_session_summary
from tests.browser.test_phone_lifecycle import APP
from tests.browser.test_phone_letter_worker import asleep, check, cold_start, prepared, request_for


def register(me, plan):
    me.run("""const log=lettersProbe;
        log.task=value; log.released=[];
        SnowPhone.letterHandoff=(id,at)=>log.consent!==false && id===log.task.planId && at===log.task.at;
        addEventListener('snow:phone-letter-released', e=>log.released.push(e.detail));
        log.leave=(detail=value)=>!dispatchEvent(new CustomEvent('snow:phone-letter-handoff',{cancelable:true,detail}));
        log.back=()=>dispatchEvent(new CustomEvent('snow:phone-letter-return',{detail:{v:1}}))""", plan)


def relinquish(me, plan):
    register(me, plan)
    asleep(me, "lock")
    assert me.run("return lettersProbe.leave()")
    assert me.until("return lettersProbe.released.at(-1)") == plan
    assert me.run("""return !host.state.writerOwned &&
        !(await navigator.locks.query()).held.some(l=>l.name==='project-snow-public:writer:v1')""")


def worker_page(me, plan):
    worker = copy(me)
    # cold_start discards its own prior document. The main page stays open.
    worker.page = me.context.new_page()
    calls = cold_start(worker, plan)
    return worker, calls


def come_back(me):
    me.run("""lettersProbe.consent=false; lettersProbe.back();
        delete document.hidden; SnowPhone.resume(); document.dispatchEvent(new Event("visibilitychange"))""")
    me.until("return host.state.writerOwned && !host.busy()")


def test_frozen_page_hands_its_lock_to_a_durable_worker_without_a_foreground_replay(visitor, site):
    me, plan = prepared(visitor)
    relinquish(me, plan)
    if me.context.browser.browser_type.name != "chromium":
        pytest.skip("Suspending only the main JS target requires Chromium CDP")
    # In headless mode a visible target can ignore setWebLifecycleState.
    # Require an acknowledged main-page JS pause throughout worker execution.
    cdp = me.context.new_cdp_session(me.page)
    cdp.send("Debugger.enable")
    events = []
    cdp.on("Debugger.paused", lambda _: events.append("paused"))
    cdp.on("Debugger.resumed", lambda _: events.append("resumed"))
    me.run("setTimeout(()=>{debugger},0)")
    deadline = monotonic() + 5
    while not events and monotonic() < deadline:
        me.page.wait_for_timeout(20)
    assert events == ["paused"]
    try:
        worker, calls = worker_page(me, plan)
        assert check(worker, plan) == "delivered"
        assert calls.count("/public/v2/letters") == site.count("letter") == 1
        assert not any(path.endswith(("/arrival", "/consent", "/action")) for path in calls)
        assert worker.run("""const m=lettersProbe.messages[0];
            return lettersProbe.messages.length===1 && (await host.storeGet('messages',m.id))?.requestId===value.planId""", plan)
        worker.page.unroute_all(behavior="wait")
        worker.page.close()
        assert events == ["paused"]
    finally:
        cdp.send("Debugger.resume")
        cdp.detach()
    come_back(me)
    assert events == ["paused", "resumed"]
    assert me.run("""return [...host.state.threads.values()].some(t=>host.unread(t.characterId)>0 &&
        t.messages.some(m=>m.requestId===value.planId)) && !lettersProbe.messages.length""", plan)
    assert site.count("letter") == 1
    me.page.unroute_all(behavior="wait")


@pytest.mark.parametrize("group", [False, True], ids=["same-person", "group"])
def test_a_worker_delivery_and_the_live_draft_both_survive_return(visitor, site, group):
    me, plan = prepared(visitor)
    actor = me.run("""const world=host.worldPresence();
        return host.state.characters.map(c=>c.character_id).find(id=>
            world[id]?.location && world[id].location!==host.here() && !host.unread(id))""")
    assert actor
    if group:
        start_group(me, LIFU, MIYA)
    else:
        assert me.run("return host.openCharacter(value)", actor)
    field = ".group-composer textarea[aria-label]" if group else "#message-input"
    me.page.locator(field).first.wait_for()
    me.run("""const later=window.setTimeout;
        window.setTimeout=(fn,ms,...args)=>later(fn,[220,400].includes(ms)?60000:ms,...args);
        const field=document.querySelector(value);
        field.value="synthetic-draft";
        field.dispatchEvent(new Event("input",{bubbles:true}))""", field)
    relinquish(me, plan)
    assert me.run("""if(value){
            const g=host.groups(), result=await g.client.store.state(g.selectedId);
            return result.groups[0]?.drafts.text?.text==='synthetic-draft';
        }
        return Object.values((await host.storeGet('app_state','drafts')).values).includes('synthetic-draft')""", group)
    worker, _ = worker_page(me, plan)
    others = worker.run("return host.state.characters.map(c=>c.character_id).filter(id=>id!==value)", actor)
    worker.page.route(APP + "/public/v2/proactive/schedule",
                      lambda r: r.fulfill(json={"remaining": 1, "wait_seconds": 0, "recent": others}))
    assert check(worker, plan) == "delivered"
    assert worker.run("""const m=lettersProbe.messages[0];
        return m.letterPlanId===value.planId && m.room===value.actor && host.unread(m.room)===m.bubbles""",
                      {"actor": actor, "planId": plan["planId"]})
    worker.page.unroute_all(behavior="wait")
    worker.page.close()
    me.page.bring_to_front()
    come_back(me)
    assert me.run("""const row=host.state.threads.get(value.actor);
        return row?.messages.filter(m=>m.requestId===value.planId).length===1 &&
            !lettersProbe.messages.length && document.querySelector(value.field)?.value==='synthetic-draft'""",
                  {"actor": actor, "planId": plan["planId"], "field": field})
    if group:
        assert me.run("return host.groups().visible && host.unread(value)>0", actor)
    else:
        me.until("return host.readingRoom(value) && host.unread(value)===0", actor)
    assert site.count("letter") == 1
    me.page.unroute_all(behavior="wait")


@pytest.mark.parametrize("grant", ["tab", "tab-grant", "durable"])
def test_busy_or_non_durable_owner_does_not_surrender_the_lock(visitor, site, grant):
    me, plan = prepared(visitor, persistent=grant != "tab", duration="tab" if grant == "tab-grant" else "2h")
    register(me, plan)

    def refuses(reason, hold="", let_go="", detail="lettersProbe.task"):
        assert me.run(f"""{hold};
            const left=lettersProbe.leave({detail});
            {let_go};
            return !left && !lettersProbe.released.length && host.state.writerOwned &&
                (await navigator.locks.query()).held.some(l=>l.name==='project-snow-public:writer:v1')"""), reason

    if grant == "durable":
        refuses("foreground")
    asleep(me, "lock")
    if grant != "durable":
        refuses(grant)
    else:
        refuses("native", "lettersProbe.consent=false", "lettersProbe.consent=true")
        refuses("chat", "host.state.arrivalPending=true", "host.state.arrivalPending=false")
        refuses("cloud", "host.state.cloud.working=true", "host.state.cloud.working=false")
        refuses("bad-detail", detail="{...lettersProbe.task,extra:true}")
        # Nothing else stood in the way: without those reasons the same page does let go.
        assert me.run("return lettersProbe.leave()")
        assert me.until("return lettersProbe.released.at(-1)") == plan
    assert site.count("letter") == 0
    me.page.unroute_all(behavior="wait")


@pytest.mark.parametrize("change", ["return", "revoked", "busy", "storage"])
def test_return_or_revocation_during_draft_write_wins_before_release(visitor, site, change):
    me, plan = prepared(visitor)
    register(me, plan)
    asleep(me, "lock")
    assert me.run("""const save=host.saveDraftNow, log=lettersProbe;
        log.events.length=0;
        host.saveDraftNow=async()=>{
            await new Promise(resolve=>log.release=resolve);
            if(value==="storage") throw Error("history_storage_required");
            await save();
        };
        return log.leave() && !log.leave()""", change)
    me.until("return !!lettersProbe.release")
    assert me.run("""const log=lettersProbe;
        if(value==="return") log.back();
        if(value==="revoked") host.localPreferences.removeItem("project-snow-public:proactive-consent:v1");
        if(value==="busy") host.state.activityPending=true;
        log.release();
        return host.state.writerOwned && !log.released.length""", change)
    me.until("return lettersProbe.events.includes('ready')")
    assert me.run("return host.state.writerOwned && !lettersProbe.released.length")
    assert not site.count("letter")
    me.page.unroute_all(behavior="wait")


def test_return_waits_for_the_actual_writer_and_cannot_steal_or_replay(visitor, site):
    me, plan = prepared(visitor)
    relinquish(me, plan)
    # Only the rejected alarm is due. Leaving its clock in place would let
    # the foreground scheduler start a separate letter when the page resumes.
    assert me.run("""const p=lettersProbe, key="project-snow-public:writer:v1";
        void navigator.locks.request(key,()=>new Promise(resolve=>p.finish=resolve));
        const {delta, request}=p;
        try {
            return !p.ask(value) && Date.now()>=value.at && !p.leave();
        } finally {
            p.delta=delta;
            p.request=request;
        }""", plan)
    me.until("return !!lettersProbe.finish")
    me.run("lettersProbe.consent=false; lettersProbe.back(); lettersProbe.back()")
    me.until("""const s=await navigator.locks.query();
        return s.pending.filter(l=>l.name==='project-snow-public:writer:v1').length===1""")
    assert me.run("return !host.state.writerOwned && lettersProbe.released.length===1")
    me.run("lettersProbe.beforeReturn=lettersProbe.plans.length; lettersProbe.finish()")
    come_back(me)
    me.until("""const p=lettersProbe, next=p.plans.at(-1);
        return p.plans.length>p.beforeReturn && next.planId===value.planId && next.at===value.at""", plan)
    assert me.run("""return value.at>Date.now() &&
        !await host.storeGet("app_state","letter_request_v1:"+value.planId)""", plan)
    assert me.run("""const s=await navigator.locks.query();
        return !s.pending.length && s.held.filter(l=>l.name==='project-snow-public:writer:v1').length===1 &&
            !lettersProbe.results.length && !lettersProbe.messages.length""")
    assert not site.count("letter")
    me.page.unroute_all(behavior="wait")


@pytest.mark.parametrize("arrival", ["missed", "visible", "contended", "read-rejected"])
def test_notification_restores_its_writer_and_reads_the_committed_letter(visitor, site, arrival):
    me, plan = prepared(visitor)
    relinquish(me, plan)
    worker, _ = worker_page(me, plan)
    assert check(worker, plan) == "delivered"
    actor = worker.run("return lettersProbe.messages[0].room")
    worker.page.unroute_all(behavior="wait")
    worker.page.close()
    me.page.bring_to_front()
    assert me.run("""const p=lettersProbe, key='project-snow-public:writer:v1';
        p.consent=false; p.calls=0;
        const channel=host.state.writerChannel, post=channel.postMessage.bind(channel);
        channel.postMessage=d=>{ if(d.type==='take-over') p.calls++; post(d); };
        p.target=Object.freeze({kind:'thread', room:value.actor, remote:false});
        SnowPhone.acceptsRoom=(detail,owner)=>detail===p.target && !!owner;
        p.tap=()=>dispatchEvent(new CustomEvent('snow:open-room',{detail:p.target}));
        if(value.arrival==='contended')
            void navigator.locks.request(key,()=>new Promise(resolve=>p.release=resolve));
        if(value.arrival==='read-rejected'){
            const get=host.storeGet;
            host.storeGet=async(store,...args)=>{
                if(store==='threads' && !p.faulted){ p.faulted=true; throw Error('temporary'); }
                return get(store,...args);
            };
        }
        return (await host.storeGet('app_state','ui_preferences')).unread[value.actor]>0""",
                  {"actor": actor, "arrival": arrival})
    if arrival == "contended":
        me.until("return !!lettersProbe.release")
    me.run("""const p=lettersProbe;
        delete document.hidden;
        if(value==='visible'){
            document.dispatchEvent(new Event('visibilitychange'));
            dispatchEvent(new Event('focus'));
        } else if(value!=='missed'){
            p.back(); SnowPhone.resume();
        }
        if(value!=='visible') p.tap();""", arrival)
    if arrival == "visible":
        me.until("return host.state.writerOwned")
        assert me.run("""dispatchEvent(new CustomEvent('snow:open-room',{detail:{...lettersProbe.target}}));
            return !host.foreground() || !host.readingRoom(value)""", actor)
        assert me.run("return host.unread(value)>0", actor)
        me.run("lettersProbe.tap()")
    if arrival == "contended":
        me.until("""const locks=await navigator.locks.query();
            return locks.pending.filter(l=>l.name==='project-snow-public:writer:v1').length===1""")
        # A previous wall-clock timeout abandoned this request after 8 s,
        # even when the renderer had been frozen for part of that interval.
        me.page.wait_for_timeout(8500)
        assert me.run("return !host.state.writerOwned && !lettersProbe.calls")
        me.run("lettersProbe.release()")
    me.until("""const s=host.state;
        return s.writerOwned && s.selected===value.actor && host.readingRoom(value.actor) &&
            s.threads.get(value.actor)?.messages.some(m=>m.requestId===value.planId) &&
            !host.unread(value.actor) &&
            !(await host.storeGet('app_state','ui_preferences')).unread?.[value.actor]""",
             {"actor": actor, "planId": plan["planId"]})
    assert me.run("""return !lettersProbe.calls && !lettersProbe.messages.length &&
        document.querySelector('#tab-session-banner').hidden && !document.querySelector('#message-input').disabled &&
        (value!=='read-rejected' || lettersProbe.faulted)""", arrival)
    assert site.count("letter") == 1
    me.page.unroute_all(behavior="wait")


@pytest.mark.parametrize("change", ["pause", "session", "manual", "expired", "navigated", "clearing"])
def test_withdrawn_notification_does_not_reopen_or_take_over_a_conversation(visitor, site, change):
    me, plan = prepared(visitor)
    relinquish(me, plan)
    worker, _ = worker_page(me, plan)
    assert check(worker, plan) == "delivered"
    actor = worker.run("return lettersProbe.messages[0].room")
    worker.page.unroute_all(behavior="wait")
    worker.page.close()
    me.page.bring_to_front()
    me.run("""const p=lettersProbe, key='project-snow-public:writer:v1';
        p.calls=p.navigations=0;
        const ch=host.state.writerChannel, post=ch.postMessage.bind(ch);
        ch.postMessage=d=>{ if(d.type==='take-over') p.calls++; post(d); };
        host.on('route-changed',({view})=>{if(view==='chat') p.navigations++});
        p.waiting=async()=> (await navigator.locks.query()).pending.filter(l=>l.name===key).length;
        void navigator.locks.request(key,()=>new Promise(resolve=>p.release=resolve));
        p.consent=false;
        const detail=Object.freeze({kind:'thread',room:value,remote:false});
        SnowPhone.acceptsRoom=(d,owner)=>d===detail && !!owner;
        p.tap=()=>dispatchEvent(new CustomEvent('snow:open-room',{detail}))""", actor)
    me.until("return !!lettersProbe.release")
    me.run("delete document.hidden; lettersProbe.back(); SnowPhone.resume(); lettersProbe.tap()")
    me.until("return (await lettersProbe.waiting())===1")
    with check_session_summary(me, change == "session"):
        me.run("""const p=lettersProbe;
            if(value==='pause') SnowPhone.pause();
            if(value==='session'){
                host.state.account={...host.state.account,session_id:crypto.randomUUID()};
                host.emit('account-changed',{signedIn:true});
            }
            if(value==='manual') p.manual=host.takeOverSession();
            if(value==='expired') p.delta+=45001;
            if(value==='navigated') host.go('page','me');
            if(value==='clearing'){
                const get=host.storeGet;
                host.storeGet=async(s,k)=>k==='groups_clear_pending'? {pending:true} : get(s,k);
            }""", change)
    if change in ("pause", "session"):
        me.until("return !await lettersProbe.waiting()")
    if change == "manual":
        me.until("return lettersProbe.calls===1 && (await lettersProbe.waiting())===1")
    me.run("lettersProbe.release()")
    if change in ("pause", "session", "clearing"):
        me.until("return !(await lettersProbe.waiting()) && !document.querySelector('#tab-session-banner').hidden")
        assert me.run("return !host.state.writerOwned")
    if change == "pause":
        me.run("SnowPhone.resume()")
    if change == "manual":
        assert me.run("return await lettersProbe.manual")
    if change not in ("session", "clearing"):
        me.until("return host.state.writerOwned && !host.busy()")
    assert me.run("""return !lettersProbe.navigations && location.hash!=='#chat' &&
        lettersProbe.calls===(value.change==='manual'?1:0) &&
        (await host.storeGet('app_state','ui_preferences')).unread[value.actor]>0""",
                  {"change": change, "actor": actor})
    assert site.count("letter") == 1
    me.page.unroute_all(behavior="wait")


def test_manual_takeover_while_releasing_cancels_the_old_background_return(visitor, site):
    me, plan = prepared(visitor)
    register(me, plan)
    asleep(me, "lock")
    assert me.run("""const p=lettersProbe,s=host.state, acquire=host.phoneLetters.acquireWriter;
        p.count=0;
        host.phoneLetters.acquireWriter=(...args)=>{ p.count++;return acquire(...args); };
        s.writerDone=s.writerDone.then(()=>new Promise(resolve=>p.done=resolve));
        return p.leave()""")
    me.until("return !!lettersProbe.done && !host.state.writerOwned")
    me.run("""const p=lettersProbe,key='project-snow-public:writer:v1';
        void navigator.locks.request(key,()=>new Promise(resolve=>p.finish=resolve));
        const other=new BroadcastChannel(key);
        host.state.writerChannel.addEventListener("message",event=>{
            if(event.data.type==="take-over") p.transferred=true;
        });
        other.postMessage({type:'take-over',sender:crypto.randomUUID()});""")
    me.until("return !!lettersProbe.finish && lettersProbe.transferred")
    result=me.run("""const p=lettersProbe, done=host.state.writerDone;
        p.done(); await done;
        const locks=await navigator.locks.query(); p.finish();
        return [p.count,locks.pending.length,host.state.writerOwned,p.released.length]""")
    assert result == [0,0,False,0]
    assert site.count("letter") == 0
    me.page.unroute_all(behavior="wait")


def test_active_writer_still_honors_a_real_tab_takeover_and_stays_read_only(visitor, site):
    me, plan = prepared(visitor)
    register(me, plan)
    assert me.run("""const p=lettersProbe,s=host.state;
        p.other=new BroadcastChannel('project-snow-public:writer:v1');
        p.other.onmessage=({data})=>{if(data.type==='released') p.handed=true};
        p.other.postMessage({type:'take-over',sender:crypto.randomUUID()});
        return s.writerOwned""")
    me.until("return lettersProbe.handed && !host.state.writerOwned")
    assert me.run("""const p=lettersProbe;
        p.back();SnowPhone.resume();p.other.close();
        const locks=await navigator.locks.query();
        return !host.state.writerOwned && !p.released.length &&
            ![...locks.held,...locks.pending].some(l=>l.name==='project-snow-public:writer:v1')""")
    assert site.count("letter") == 0
    me.page.unroute_all(behavior="wait")


def test_only_a_real_letter_has_a_native_plan_reference(visitor, site):
    me, _ = prepared(visitor)
    assert me.run("return host.openCharacter(value)", LIFU)
    me.page.locator("#message-input").fill("synthetic")
    me.page.locator("#send-message").click()
    me.until("return !host.busy() && lettersProbe.messages.length===1")
    assert me.run("""const item=lettersProbe.messages[0];
        if ((await host.storeGet("messages",item.id))?.source!=="chat") return false;
        const row={id:crypto.randomUUID(), requestId:crypto.randomUUID(), role:"assistant", status:"sent",
            source:"letter", imported:true, characterId:value, communicationChannel:"text",
            contentBlocks:[{type:"message",text:"synthetic"}]};
        host.notifyMessage(row,false);
        host.notifyMessage({...row,groupId:crypto.randomUUID(),messageId:crypto.randomUUID(),bubbles:1},true);
        return lettersProbe.messages.every(m=>!("letterPlanId" in m))""", LIFU)
    assert not site.count("letter")
    me.page.unroute_all(behavior="wait")


def test_failed_group_draft_holds_the_lock_until_the_replacement_is_saved(visitor, site):
    me, plan = prepared(visitor)
    start_group(me, LIFU, MIYA)
    me.page.locator(".group-composer textarea[aria-label]").first.wait_for()
    me.until("""return host.phoneLetters.current() && host.phoneLetters.idle() &&
        !host.busy() && !host.groups().busy && !host.state.selectionController""")
    register(me, plan)
    me.run("""const log=lettersProbe, store=host.groups().client.store, save=store.saveDraft.bind(store);
        store.saveDraft=(...args)=>{
            if(!log.failed) { log.failed=true; return Promise.reject(Error("history_storage_required")); }
            return save(...args);
        };
        log.edit=text=>{
            const field=document.querySelector(".group-composer textarea[aria-label]");
            field.value=text;
            // Only hold this edit's debounce. The lock event must flush it
            // even on a busy runner that takes over 400ms between commands.
            const later=window.setTimeout;
            window.setTimeout=(fn,ms,...args)=>later(fn,ms===400?60000:ms,...args);
            try { field.dispatchEvent(new Event("input",{bubbles:true})); }
            finally { window.setTimeout=later; }
        };
        log.edit("first"); log.events.length=0""")
    assert not me.run("return !!lettersProbe.failed")
    asleep(me, "lock")
    assert me.run("return lettersProbe.failed")
    assert me.run("return lettersProbe.leave()")
    me.until("return lettersProbe.events.includes('ready') || lettersProbe.released.length")
    assert me.run("return !lettersProbe.released.length && host.state.writerOwned")
    come_back(me)
    me.run("lettersProbe.consent=true; lettersProbe.edit('replacement')")
    asleep(me, "lock")
    assert me.run("return lettersProbe.leave()")
    assert me.until("return lettersProbe.released.at(-1)") == plan
    assert me.run("""const g=host.groups(), rows=await g.client.store.state(g.selectedId);
        return rows.groups[0]?.drafts.text?.text==='replacement' && !host.state.writerOwned""")
    come_back(me)
    assert not site.count("letter")
    me.page.unroute_all(behavior="wait")


@pytest.mark.parametrize("claimed", [False, True])
def test_a_new_grant_can_replace_only_an_unclaimed_future_alarm_in_this_page(visitor, site, claimed):
    me, old = prepared(visitor, persistent=False)
    if claimed:
        me.run("""await host.saveFeatureState("letter_request_v1:"+value.planId,
            {status:"unknown",letter:true,dispatched:true})""", old)
    assert me.run("""lettersProbe.plans.length=0;
        const {proactive}=await host.features();
        const answer=await proactive.enable({acceptedCostNotice:true,duration:"tab"});
        dispatchEvent(new Event("snow:phone-sync"));
        return answer.ok""")
    found = me.until("return lettersProbe.plans.at(-1)")
    if claimed:
        assert found["at"] == found["expiresAt"] == 0 and found["planId"] == ""
        assert me.run("""const v=await host.storeGet("app_state","letters_visit_v1");
            return v.phone.planId===value.planId && !lettersProbe.plans.some(p=>p.at>0)""", old)
    else:
        replacement = request_for(found, recoverable=False)
        assert replacement["planId"] != old["planId"] and replacement["at"] == old["at"]
    assert not me.run("return lettersProbe.ask(value)", old)
    assert not site.count("letter")
    me.page.unroute_all(behavior="wait")
