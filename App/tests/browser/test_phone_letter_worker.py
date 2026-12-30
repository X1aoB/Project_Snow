"""Headless, loopback-only Android alarm protocol with a real local site and synthetic transport."""
from itertools import count
from urllib.parse import urlsplit

import pytest

from tests.browser.site import KEY
from tests.browser.test_account import fill_in
from tests.browser.test_phone_lifecycle import APP, OBSERVE, PHONE, app, phone_loopback, phone_visitor  # noqa: F401

NAMES = count(1)
BRIDGE = PHONE + """
const probe = window.lettersProbe = {events:[], plans:[], results:[], messages:[], allowed:true, cost:0, delta:0};
const clock = Date.now.bind(Date);
// Keep two shifted deadlines inside the site's signed Hong Kong schedule day,
// even if CI starts shortly before midnight. Only the synthetic clock moves.
const hour = 3600000, day = 24 * hour;
probe.midnight = Math.floor((clock() + 8 * hour) / day) * day + 16 * hour;
probe.base = probe.delta = Math.min(0, probe.midnight - 2 * hour - clock());
Date.now = () => clock() + probe.delta;
const postScope = SnowNative.postMessage;
SnowNative.postMessage = body => {
  if (JSON.parse(body).op === "phoneScope") probe.events.push("scope");
  postScope(body);
};
SnowPhone.letterAllowed = (id,at) => id === probe.request?.planId && at === probe.request?.at && probe.allowed;
for (const kind of ["ready","plan","result"]) addEventListener("snow:phone-letter-"+kind, ({detail}) => {
  probe.events.push(kind);
  if (kind !== "ready") probe[kind+"s"].push(detail);
});
addEventListener("snow:device-event", ({detail}) => {
  if (detail?.type !== "message") return;
  probe.messages.push(detail);
  probe.events.push("message");
});
probe.ask = (plan, shift=1) => {
  probe.request = plan;
  probe.delta = plan.at + shift - clock();
  return !dispatchEvent(new CustomEvent("snow:phone-letter-request",{cancelable:true,detail:plan}));
};
"""


def request_for(plan, *, recoverable=True):
    assert sorted(plan) == ["at", "expiresAt", "planId", "reason", "recoverable", "v"]
    assert plan["v"] == 1 and plan["recoverable"] is recoverable
    assert plan["reason"] == ("ready" if recoverable else "session")
    assert isinstance(plan["expiresAt"], int) and plan["expiresAt"] > plan["at"]
    return {key: plan[key] for key in ("v", "planId", "at")}


def prepared(visitor, *, persistent=True, duration="2h", modern=False, local=False):
    features = "SnowPhone.accountLetters=true;" if modern or local else ""
    if local:
        features += """SnowPhone.localLetterConsent=true;
            SnowPhone.registerLocalLetter=fn=>lettersProbe.decide=fn;"""
    me = app(visitor, bridge=BRIDGE + features, letters=True)
    # Sample the schedule-day offset once per synthetic device. Recomputing
    # it in a cold page after 22:00 HK rewinds time to before consent.
    me.letter_base = me.run("return lettersProbe.base")
    me.scene_settled()
    fill_in(me, "alarmcheck" + str(next(NAMES)), new=True, sync=False)
    me.until("""return host.state.account?.signed_in && !host.state.changingAccount &&
        !host.state.staleProactiveWorld && !host.state.account.records.enabled""")
    me.scene_settled()
    me.run("await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false}}},true)")
    me.run("void host.openConnect()")
    box = me.page.locator("dialog[open]")
    box.locator("input[type=password]").fill(KEY)
    box.get_by_label("加密存到我的账号").uncheck()
    if not persistent:
        box.get_by_label("记住 30 天").uncheck()
    box.get_by_role("button", name="接通", exact=True).click()
    box.wait_for(state="detached")
    me.until("return host.configured() && host.phoneLetters?.current()")
    assert me.run("""const {proactive} = await host.features();
        if (value.persistent === (host.state.credentialRetention==='tab')) return false;
        const r=await proactive.enable({acceptedCostNotice:true, duration:value.duration});
        return r.ok && proactive.preferences().enabled""",
                  {"persistent": persistent, "duration": duration if persistent else "tab"})
    # Connecting the line may already have announced a plan under the default
    # consent. The explicit grant can replace its ID at the same deadline.
    # Only take a plan announced after this sync, even if the old ID still
    # matches IndexedDB while the new grant is being checked.
    previous = me.run("""const {letters}=await import('/ui/news.js');
        await letters(host,(await host.features()).proactive);
        const count=lettersProbe.plans.length;
        dispatchEvent(new Event("snow:phone-sync"));
        return count""")
    if local:
        me.until("return !!lettersProbe.decide && !!host.state.config.proactive_messages?.letters?.local_notice_version")
        return me, None
    plan = me.until("""if (lettersProbe.plans.length <= value) return false;
        const p=lettersProbe.plans.at(-1), v=await host.storeGet('app_state','letters_visit_v1');
        return p?.at > Date.now() && p.at === v?.nextAt && p.planId===v.phone?.planId && p""", previous)
    if modern:
        assert len(plan.pop("localGrant")) == 36
    plan = request_for(plan, recoverable=persistent and duration != "tab")
    assert me.run("""const log=lettersProbe.events;
        return log.indexOf("scope")>=0 && log.indexOf("scope")<log.indexOf("ready") &&
          log.indexOf("ready")<log.lastIndexOf("plan") &&
          (await host.storeGet('app_state','letters_visit_v1')).phone.planId===value.planId""", plan)
    return me, plan


def cold_start(me, plan, *, expected=True, due=False, modern=False, local=False):
    earlier = me.page
    earlier.unroute_all(behavior="wait")
    earlier.close()
    page = me.page = me.context.new_page()
    calls = []
    jump = f"probe.delta = {plan['at'] + 1} - clock();" if due else ""
    resume = f"probe.base = probe.delta = {me.letter_base};"
    capabilities = "SnowPhone.accountLetters=true;" if modern or local else ""
    if local:
        capabilities += "SnowPhone.localLetterConsent=true;"
    page.add_init_script(BRIDGE + capabilities + resume + jump + """
        SnowPhone.letterWorker = true;
        Object.defineProperty(document,'hidden',{value:true});
        window.requestAnimationFrame = () => 0;  // paused WebView: no frames
    """)

    def serve(route):
        target = urlsplit(route.request.url)
        if target.path.startswith("/public/"):
            calls.append(target.path)
        response = phone_loopback(route, me.site.origin, target.path, target.query)
        if target.path == "/app.js":
            # Observe completion even when no plan is allowed. Keep the production boot and all gates.
            script = response.text().replace("boot().catch(error =>", "window.workerBoot = boot().catch(error =>")
            route.fulfill(response=response, body=script + OBSERVE)
        else:
            route.fulfill(response=response)

    page.route(APP + "/**", serve)
    page.goto(APP + "/", wait_until="domcontentloaded")
    assert me.run("if (!window.workerBoot) return false; await workerBoot; return true")
    if expected:
        me.until("return window.lettersProbe?.plans.at(-1)?.planId===value.planId", plan)
    return calls


def asleep(me, mode):
    if mode == "lock":
        me.run("""Object.defineProperty(document,'hidden',{value:true,configurable:true});
            document.dispatchEvent(new Event("visibilitychange")); SnowPhone.pause()""")
    elif mode == "pause":
        me.run("SnowPhone.pause()")
    elif mode == "blur":
        me.run("document.hasFocus=()=>false; dispatchEvent(new Event('blur'))")


@pytest.mark.parametrize("mode", ["pause", "lock", "blur", "cold"])
def test_due_native_letter_commits_before_foreground(visitor, site, mode):
    me, plan = prepared(visitor)
    if mode == "cold":
        # An ordinary boot would attempt to recover this personal greeting.
        me.run("""const t=host.currentThread(), key="dialogue_context_v1:"+t.characterId;
            const r=await host.storeGet("app_state",key);
            await host.saveFeatureState(key,{...r,arrivalSnapshot:{status:"pending",dispatched:false,
                envelope:{arrival_id:crypto.randomUUID(),character_id:t.characterId,segment_id:t.conversationSegmentId}}})""")
    calls = cold_start(me, plan) if mode == "cold" else []
    asleep(me, mode)
    assert not site.count("letter")
    assert me.run("return lettersProbe.ask(value)", plan)
    result = me.until("return lettersProbe.results.at(-1)")
    assert result == {**plan, "status": "delivered"}
    assert site.count("letter") == 1
    assert me.run("""const {events,messages,results}=lettersProbe;
        if (messages.length!==1 || results.length!==1 || events.indexOf("message")>events.indexOf("result")) return false;
        const m=messages[0], row=await host.storeGet('messages',m.id);
        const rec=await host.storeGet('app_state','letter_request_v1:'+value.planId);
        return m.kind==='thread' && !m.reading && row?.source==='letter' && row.status==='sent' &&
            row.requestId===value.planId && m.letterPlanId===row.requestId && row.characterId===m.room && rec?.status==='completed' &&
            !document.querySelector('dialog[open]') && (document.hidden || !document.hasFocus() || !host.foreground())""", plan)
    if mode == "cold":
        assert set(calls) <= {"/public/v1/config", "/public/v1/characters", "/public/v2/account",
                              "/public/v2/proactive/schedule", "/public/v2/letters"}
        assert calls.count("/public/v2/letters") == calls.count("/public/v2/proactive/schedule") == 1
        assert me.run("return !host.state.selected && !host.state.writerOwned && !phoneReady.length")
        assert me.run("""return (await host.storeAll("app_state")).some(r =>
            r.arrivalSnapshot?.status === 'pending' && r.arrivalSnapshot.dispatched === false)""")
    me.page.unroute_all(behavior="wait")


def check(me, plan, shift=1):
    before = me.run("return lettersProbe.results.length")
    assert me.run("""Date.now = () => value.plan.at + value.shift;
        return lettersProbe.ask(value.plan, value.shift)""", {"plan": plan, "shift": shift})
    return me.until("return lettersProbe.results[value]?.status", before)


def test_background_gate_rechecks_before_cost_and_accepts_exact_deadline(visitor, site):
    me, plan = prepared(visitor, persistent=False)
    asleep(me, "pause")
    assert me.run("""return !lettersProbe.ask({...value,planId:value.planId.toUpperCase()}) &&
        !lettersProbe.ask({...value,v:2}) && !lettersProbe.ask({...value,at:value.at+1}) &&
        !lettersProbe.ask({...value,unexpected:true}) && !lettersProbe.results.length""", plan)
    assert check(me, plan, -1) == "expired"
    assert check(me, plan, 900001) == "expired"
    me.run("lettersProbe.allowed=1")
    assert check(me, plan) == "unavailable"
    me.run("lettersProbe.allowed=true; Object.defineProperty(navigator,'onLine',{value:false,configurable:true})")
    assert check(me, plan) == "unavailable"
    me.run("delete navigator.onLine; host.state.arrivalPending=true")
    assert check(me, plan) == "busy"
    me.run("host.state.arrivalPending=false; host.state.writerOwned=false")
    assert check(me, plan) == "busy"
    me.run("host.state.writerOwned=true; const s=host.state; window.original={account:s.account,model:s.model,expiry:s.credentialExpiresAt}")
    for change in ("s.account={...s.account,session_id:'changed'}",
                   "s.account={...s.account,history_scope:'f'.repeat(64)}", "s.account={signed_in:false}",
                   "s.model+='-changed'", "s.credentialExpiresAt=Date.now()-1"):
        me.run("const s=host.state;" + change)
        assert check(me, plan) == "unavailable"
        me.run("Object.assign(host.state,{account:original.account,model:original.model,credentialExpiresAt:original.expiry})")
    me.run("""const k='project-snow-public:proactive-consent:v1';
        original.auth=host.tabPreferences.getItem(k);
        const bad=JSON.parse(original.auth); bad.consent.expires_at=new Date(0).toISOString();
        host.tabPreferences.setItem(k,JSON.stringify(bad))""")
    assert check(me, plan) == "unavailable"
    me.run("""host.tabPreferences.setItem('project-snow-public:proactive-consent:v1',original.auth);
        host.state.featurePreferences.viewPreferences.quietHours={enabled:true,start:'00:00',end:'23:59',
          timeZone:new Date(lettersProbe.request.at).getUTCHours()===23?'Asia/Tokyo':'UTC'}""")
    assert check(me, plan) == "skipped"
    assert site.count("letter") == 0
    me.run("host.state.featurePreferences.viewPreferences.quietHours={enabled:false}")
    assert check(me, plan, 900000) == "delivered"
    assert site.count("letter") == 1
    assert not me.run("return lettersProbe.ask(value)", plan)
    me.page.unroute_all(behavior="wait")


def test_unknown_native_receipt_recovers_the_original_id_only(visitor, site):
    me, plan = prepared(visitor)
    attempts = []
    asleep(me, "lock")

    def receipt(route):
        request = route.request
        body = request.post_data_json
        attempts.append((body["request_id"] == plan["planId"], request.headers.get("x-snow-recovery-only"),
                         bool(body["credential"] or body["consent_token"])))
        if len(attempts) != 1:
            route.fallback()
            return
        response = route.fetch(url=me.site.origin + "/public/v2/letters",
                               headers={**request.headers, "origin": me.site.origin, "referer": me.site.origin + "/"},
                               max_redirects=0)
        assert response.ok
        route.fulfill(response=response, json={**response.json(), "request_id": "wrong"})

    me.page.route(APP + "/public/v2/letters", receipt)
    assert me.run("return lettersProbe.ask(value) && lettersProbe.ask(value)", plan)
    me.until("return lettersProbe.results.length === 1")
    assert me.run("return lettersProbe.results[0].status==='unknown' && !lettersProbe.messages.length")
    assert site.count("letter") == 1
    assert check(me, plan) == "delivered"
    assert attempts == [(True, None, True), (True, "1", False)]
    assert site.count("letter") == 1
    assert me.run("return lettersProbe.messages.length===1 && !host.foreground()")
    me.page.unroute_all(behavior="wait")


def test_native_gate_revocation_during_schedule_prevents_a_letter(visitor, site):
    me, plan = prepared(visitor)
    asleep(me, "pause")
    held = []
    me.page.route(APP + "/public/v2/proactive/schedule", lambda route: held.append(route))
    with me.page.expect_request(APP + "/public/v2/proactive/schedule"):
        assert me.run("return lettersProbe.ask(value)", plan)
    me.run("lettersProbe.allowed=false")
    held[0].fallback()
    assert me.until("return lettersProbe.results[0]?.status") == "unavailable"
    assert not site.count("letter")
    assert not me.run("return !!await host.storeGet('app_state','letter_request_v1:'+value.planId)", plan)
    me.page.unroute_all(behavior="wait")


def test_cold_document_never_takes_another_writers_lock(visitor, site):
    me, plan = prepared(visitor)
    calls = cold_start(me, plan)
    me.run("""void navigator.locks.request("project-snow-public:writer:v1", () =>
        new Promise(resolve=>lettersProbe.release=resolve))""")
    me.until("return !!lettersProbe.release")
    assert check(me, plan) == "busy"
    assert me.run("""const locks=await navigator.locks.query();
        return !host.state.writerOwned && locks.held.some(l=>l.name==='project-snow-public:writer:v1') && !locks.pending.length""")
    me.run("lettersProbe.release()")
    assert "/public/v2/letters" not in calls and "/public/v2/proactive/schedule" not in calls
    assert not site.count("letter")
    me.page.unroute_all(behavior="wait")


@pytest.mark.parametrize("reason", ["tab", "revoked", "changed-line", "clearing", "expired-consent", "clock-rewind"])
def test_no_cold_permission_repair(visitor, site, reason):
    me, plan = prepared(visitor, persistent=reason != "tab")
    if reason == "revoked":
        me.run("host.localPreferences.removeItem('project-snow-public:proactive-consent:v1')")
    if reason == "changed-line":
        me.run("""const k="project-snow-public:byok", old=JSON.parse(host.localPreferences.getItem(k));
            host.localPreferences.setItem(k,JSON.stringify({...old, model:old.model+"-changed"}))""")
    if reason == "clearing":
        me.run("await host.saveFeatureState('groups_clear_pending',{pending:true})")
    if reason == "expired-consent":
        me.run("""const k="project-snow-public:proactive-consent:v1", old=JSON.parse(host.localPreferences.getItem(k));
            old.consent.expires_at=new Date(0).toISOString(); host.localPreferences.setItem(k,JSON.stringify(old))""")
    if reason == "clock-rewind":
        me.letter_base -= 60000
    calls = cold_start(me, plan, expected=False)
    if reason == "clock-rewind":
        assert me.run("""const saved=JSON.parse(host.localPreferences.getItem("project-snow-public:proactive-consent:v1"));
            return saved.confirmed_at > Date.now() && !lettersProbe.plans.some(p => p.planId)""")
    assert not me.run("return lettersProbe.ask(value)", plan)
    assert not me.run("return !!lettersProbe.messages.length || !!host.state.selected || !!document.querySelector('dialog[open]')")
    assert set(calls) <= {"/public/v1/config", "/public/v1/characters", "/public/v2/account"}
    assert not site.count("letter")
    me.page.unroute_all(behavior="wait")


@pytest.mark.parametrize("schedule", [
    {"wait_seconds": 180, "remaining": 3, "recent": []},
    {"wait_seconds": 0, "remaining": 0, "recent": []},
], ids=["cooldown", "quota"])
def test_phone_never_overrides_the_server_schedule(visitor, site, schedule):
    me, plan = prepared(visitor)
    asleep(me, "pause")
    me.page.route(APP + "/public/v2/proactive/schedule", lambda route: route.fulfill(json=schedule))
    assert check(me, plan) == "skipped"
    assert not site.count("letter")
    assert me.run("""const next=lettersProbe.plans.at(-1), stored=await host.storeGet("app_state","letters_visit_v1");
        return next.at>Date.now() && next.at===stored.nextAt && next.planId!==value.planId &&
            !await host.storeGet("app_state","letter_request_v1:"+value.planId)""", plan)
    me.page.unroute_all(behavior="wait")


def test_quiet_plan_and_actual_opt_out_cancel_the_deadline(visitor, site):
    me, plan = prepared(visitor)
    me.run("""const d=new Date(value.at), z=d.getUTCHours()===23?"Asia/Tokyo":"UTC";
        await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:true,start:"00:00",end:"23:59",timeZone:z}}}, true);
        host.emit("quiet-hours-changed",{})""", plan)
    me.until("return lettersProbe.plans.at(-1)?.at===0")
    assert me.run("const p=lettersProbe.plans.at(-1);return !p.recoverable && p.expiresAt===0 && p.reason==='quiet'")
    assert not me.run("return lettersProbe.ask(value)", plan)
    me.run("""lettersProbe.delta=lettersProbe.base;
        await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false}}},true);
        dispatchEvent(new Event("snow:phone-sync"))""")
    me.until("return lettersProbe.plans.at(-1)?.planId===value.planId", plan)
    me.run("""const {proactive}=await host.features(); await proactive.disable()""")
    me.until("return lettersProbe.plans.at(-1)?.at===0 && lettersProbe.plans.at(-1)?.planId===''")
    assert not me.run("return lettersProbe.ask(value)", plan)
    assert not site.count("letter")
    me.page.unroute_all(behavior="wait")


@pytest.mark.parametrize("cold", [False, True], ids=["warm", "cold"])
def test_yesterdays_world_never_generates_on_todays_valid_alarm(visitor, site, cold):
    me, _ = prepared(visitor, duration="3d")
    asleep(me, "lock")
    # Plan one minute before the day boundary, with a real grant that outlives it.
    assert me.run("""const now = lettersProbe.midnight - 60000;
        Date.now = () => now;
        const k="project-snow-public:proactive-consent:v1";
        const auth=JSON.parse(host.localPreferences.getItem(k)), nextAt=lettersProbe.midnight + 60000;
        if (!host.phoneLetters.current() || host.state.credentialExpiresAt<=nextAt ||
            Date.parse(auth.consent.expires_at)<=nextAt) return false;
        await host.saveFeatureState("letters_visit_v1",{nextAt});
        dispatchEvent(new Event("snow:phone-sync"));
        return true""")
    plan = me.until("""const next=lettersProbe.plans.at(-1);
        return next?.at===lettersProbe.midnight+60000 && next""")
    plan = request_for(plan)
    if cold:
        calls = cold_start(me, plan, due=True, expected=False)
        assert not me.run("return lettersProbe.ask(value)", plan)
        assert set(calls) <= {"/public/v1/config", "/public/v1/characters", "/public/v2/account"}
    else:
        assert check(me, plan) == "unavailable"
    assert me.run("""const old=await host.storeGet("app_state","letters_visit_v1");
        return !host.phoneLetters.current() && !host.state.staleProactiveWorld && !!host.state.worldPackage &&
            old.phone.planId===value.planId && !lettersProbe.messages.length &&
            !await host.storeGet("app_state","letter_request_v1:"+value.planId)""", plan)
    assert not site.count("letter")
    me.page.unroute_all(behavior="wait")


@pytest.mark.parametrize("path,origin", [
    ("/official/", APP), ("/", "https://example.invalid"), ("/", "https://snow.xiaob.dev:9443"),
])
def test_an_untrusted_document_never_installs_a_paid_phone_listener(visitor, site, path, origin):
    me = app(visitor, path=path, origin=origin, bridge=BRIDGE, letters=True)
    me.scene_settled()
    # Exercise the deferred installer before checking absence. Keep the
    # loopback routes installed until its imports and first reads finish.
    me.run("""await host.features(); await (await import('/ui/news.js')).startNews(host);
        dispatchEvent(new Event('snow:phone-sync'))""")
    me.page.wait_for_load_state("networkidle")
    assert me.run("""return host.phoneLetters===null && !lettersProbe.events.includes('ready') &&
        !lettersProbe.ask({v:1,planId:crypto.randomUUID(),at:Date.now()})""")
    assert not site.count("letter")
    # Retire this document while its imports are still routed. A locally
    # fulfilled blank page keeps storage available without starting another app.
    blank = site.origin + "/__phone_done__"
    me.page.route(blank, lambda route: route.fulfill(content_type="text/html", body="<!doctype html>"))
    me.page.goto(blank, wait_until="load")
    assert me.page.url == blank
    me.page.unroute_all(behavior="wait")


@pytest.mark.parametrize("cold", [False, True], ids=["warm", "cold"])
@pytest.mark.parametrize("wait", [False, True], ids=["delivered", "cooldown"])
def test_two_due_checks_without_resuming_publish_the_successor_before_result(visitor, site, monkeypatch, cold, wait):
    from datetime import UTC, datetime

    from backend.snow_app import proactive_store

    me, plan = prepared(visitor)
    if not cold:
        asleep(me, "lock")
    for turn in range(2):
        if cold:
            cold_start(me, plan)
        delayed = wait and not turn
        if delayed:
            me.page.route(APP + "/public/v2/proactive/schedule", lambda route: route.fulfill(json={
                "wait_seconds": 300, "remaining": 2, "recent": []}), times=1)
        # Move the synthetic server's cooldown clock with the alarm. All access checks still run.
        clock = datetime.fromtimestamp((plan["at"] + 1) / 1000, UTC)
        monkeypatch.setattr(proactive_store, "_now", lambda: clock)
        me.run("lettersProbe.events.length=0")
        status = check(me, plan)
        assert status == ("skipped" if delayed else "delivered")
        assert site.count("letter") == max(0, turn + 1 - int(wait))
        assert me.run("""const seq=lettersProbe.events.filter(e=>['plan','message','result'].includes(e));
            return seq.join()===value && document.hidden && !host.state.changingAccount""",
                      "plan,result" if delayed else "message,plan,result")
        successor = request_for(me.run("return lettersProbe.plans.at(-1)"))
        assert successor["planId"] != plan["planId"] and successor["at"] > plan["at"]
        assert me.run("""const last=lettersProbe.results.at(-1);
            dispatchEvent(new CustomEvent("snow:phone-letter-result",{detail:last}));
            if (lettersProbe.ask(value.old)) return false;
            const v=await host.storeGet('app_state','letters_visit_v1');
            return v.phone.planId===value.next.planId && v.nextAt===value.next.at &&
                lettersProbe.plans.at(-1).planId===value.next.planId""", {"old": plan, "next": successor})
        plan = successor
    me.page.unroute_all(behavior="wait")


@pytest.mark.parametrize("case", ["initial", "existing", "quiet", "disabled", "declined", "temporary"])
def test_quick_line_setup_only_plans_a_future_check_with_a_durable_grant(visitor, site, case):
    me = app(visitor, bridge=BRIDGE, letters=True)
    me.scene_settled()
    fill_in(me, "quickline" + str(next(NAMES)), new=True, sync=False)
    me.until("return host.state.account?.signed_in && !host.state.changingAccount && !host.state.staleProactiveWorld")
    me.scene_settled()
    me.until("return lettersProbe.events.includes('ready')")
    calls = []
    me.page.on("request", lambda r: calls.append(1) if r.url.endswith("/rendezvous/consent") else None)
    if case == "declined":
        me.page.route(APP + "/public/v2/rendezvous/consent", lambda route: route.fulfill(json={}))
    assert me.run("""const p=lettersProbe;
        const quietHours={enabled:value==='quiet',timeZone:'Asia/Hong_Kong'};
        const hour=offset=>('0'+((Math.floor(Date.now()/3600000)+8+offset)%24)).slice(-2)+':00';
        quietHours.start=hour(23);quietHours.end=hour(2);
        await host.saveUiPreferences({viewPreferences:{quietHours},
            ...(value==='disabled'?{proactivePreferences:{enabled:false}}:{})},true);
        p.invites=[];
        addEventListener("snow:phone-invitation",e=>{if(e.detail.at)p.invites.push(e.detail.at)});
        p.due=value==='existing'?Date.now()+1200000:0;
        if(p.due) await host.saveFeatureState("letters_visit_v1",{nextAt:p.due});
        p.plans.length=0;
        const settings=document.createElement("dialog");
        document.body.append(settings);settings.showModal();
        void host.openConnect();
        return host.state.config.proactive_messages.default_enabled===true""", case)
    box = me.page.locator("dialog[open]").filter(has=me.page.locator("input[type=password]"))
    box.locator("input[type=password]").fill(KEY)
    box.get_by_label("加密存到我的账号").uncheck()
    if case == "temporary":
        box.get_by_label("记住 30 天").uncheck()
    box.get_by_role("button", name="接通", exact=True).click()
    box.wait_for(state="detached")
    me.until("return host.configured() && host.phoneLetters.current()")
    if case in ("initial", "existing"):
        plan = request_for(me.until("""const p=lettersProbe, next=p.plans.at(-1);
            return next?.recoverable && next.at>Date.now() && p.invites.includes(next.at) && next"""))
        assert me.run("""const v=await host.storeGet("app_state","letters_visit_v1");
            return v?.phone?.planId===value.planId && v.nextAt===value.at &&
                (!lettersProbe.due || lettersProbe.due===v.nextAt)""", plan)
    else:
        assert me.run("""return !lettersProbe.plans.some(p=>p.at) &&
            !(await host.storeGet("app_state","letters_visit_v1"))?.phone""")
    assert len(calls) == (0 if case == "disabled" else 1)
    assert me.run("return !!document.querySelector('dialog[open]') && !lettersProbe.messages.length")
    assert site.count("letter") == 0
    me.page.unroute_all(behavior="wait")


def test_sign_in_after_guest_ready_reannounces_the_account_scope(visitor):
    me = app(visitor, bridge=BRIDGE, letters=True)
    me.scene_settled()
    me.until("return lettersProbe.events.includes('ready')")
    me.run("lettersProbe.events.length=0")
    fill_in(me, "alarmjoin" + str(next(NAMES)), new=True, sync=False)
    me.until("""const events=lettersProbe.events;
        return host.state.account?.signed_in && events.indexOf("scope") >= 0 &&
            events.lastIndexOf("ready") > events.indexOf("scope")""")
    assert me.run("return !lettersProbe.plans.some(plan=>plan.at>0)")
    me.page.unroute_all(behavior="wait")


def test_failed_preflight_never_reports_an_unknown_paid_outcome(visitor, site):
    me, plan = prepared(visitor)
    asleep(me, "lock")
    me.expected.append("503 /public/v2/proactive/schedule")
    me.page.route(APP + "/public/v2/proactive/schedule", lambda route: route.fulfill(status=503, json={}))
    assert check(me, plan) == "unavailable"
    assert me.errors.count("503 /public/v2/proactive/schedule") == 1
    assert not site.count("letter")
    assert me.run("""return !lettersProbe.messages.length &&
        !await host.storeGet("app_state","letter_request_v1:" + value.planId)""", plan)
    me.page.unroute_all(behavior="wait")


@pytest.mark.parametrize("breakage", ["storage", "revoked", "session"])
def test_interrupted_handoff_never_transfers_an_unconfirmed_or_foreign_plan(visitor, site, breakage):
    me, plan = prepared(visitor)
    asleep(me, "lock")
    me.run("""const save=host.saveFeatureState;
        lettersProbe.plans.length=0;
        host.saveFeatureState=async (key,row)=>{
            if(key!=="letters_visit_v1") return save(key,row);
            await new Promise(resolve=>lettersProbe.release=resolve);
            if(value==="storage") throw Error("history_storage_required");
            await save(key,row);
        }""", breakage)
    assert me.run("return lettersProbe.ask(value)", plan)
    me.until("return !!lettersProbe.release && lettersProbe.messages.length===1")
    assert site.count("letter") == 1
    assert me.run("""return !lettersProbe.results.length && !lettersProbe.plans.length &&
        (await host.storeGet("app_state","letter_request_v1:"+value.planId))?.status==="completed" """, plan)
    if breakage == "revoked":
        me.run("host.localPreferences.removeItem('project-snow-public:proactive-consent:v1')")
    if breakage == "session":
        me.run("""lettersProbe.events.length=0;
            host.state.account={...host.state.account,session_id:crypto.randomUUID(),history_scope:'f'.repeat(64)};
            host.emit("account-changed",{})""")
    me.run("lettersProbe.release()")
    if breakage == "session":
        me.until("return lettersProbe.events.includes('ready')")
        assert not me.run("return !!lettersProbe.results.length")
    else:
        assert me.until("return lettersProbe.results[0]?.status") == "delivered"
    assert not me.run("return lettersProbe.plans.some(p=>p.at>0)")
    assert not me.run("return lettersProbe.ask(value)", plan)
    assert site.count("letter") == 1
    me.page.unroute_all(behavior="wait")
