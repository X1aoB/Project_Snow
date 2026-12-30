"""2.1 device-only plans on the local site and a synthetic Android bridge."""

from datetime import datetime

import pytest

from tests.browser.test_phone_letter_worker import asleep, check, cold_start, prepared
from tests.browser.test_phone_lifecycle import phone_visitor  # noqa: F401


def cost_sheet(me):
    me.run("""lettersProbe.answer=null;
        void lettersProbe.decide(true).then(value=>lettersProbe.answer=value||{failed:true})""")
    box = me.page.get_by_role("dialog", name="开启本机后台来信？")
    box.wait_for(state="visible", timeout=5000)
    return box


@pytest.mark.parametrize("overlap", ["foreground", "sync"])
def test_local_confirmation_wins_over_non_billing_refreshes(visitor, site, overlap):
    me, _ = prepared(visitor, local=True)
    box = cost_sheet(me)
    calls = []
    me.page.on("request", lambda r: calls.append(True) if r.url.endswith("/rendezvous/consent") else None)
    if overlap == "foreground":
        # Simulate the regular foreground wake between clicking OK and
        # receiving the consent response. The only possible work is a read.
        pending = []
        me.page.route("**/public/v2/rendezvous/consent", lambda route: pending.append(route), times=1)
    else:
        # Android can refresh its projection while the new plan is being
        # written to IndexedDB. No second approval or second plan is allowed.
        me.run("""const save=host.saveFeatureState;
            host.saveFeatureState=async (name, row) => {
                if(name==='letters_visit_v1' && row.phone?.localGrant && !lettersProbe.raced) {
                    lettersProbe.raced=true;
                    dispatchEvent(new Event('snow:phone-sync'));
                }
                return save(name,row);
            }""")
    with me.page.expect_request("**/public/v2/rendezvous/consent"):
        box.get_by_role("button", name="确认开启", exact=True).click()
    if overlap == "foreground":
        me.until("return !document.querySelector('dialog[open]')")
        assert len(pending) == 1
        me.run("""const {letters}=await import('/ui/news.js');
            const started=async () => new Promise(resolve=>lettersProbe.resume=resolve);
            lettersProbe.wake = letters(host, {recoverLetters:started});""")
        pending[0].fallback()
    try:
        plan = me.until("return lettersProbe.answer")
    finally:
        if overlap == "foreground":
            me.run("lettersProbe.resume?.(); await lettersProbe.wake")
    if overlap == "sync":
        assert me.run("return lettersProbe.raced")
    assert plan.get("localGrant") and calls == [True]
    assert me.run(
        """const valid = lettersProbe.plans.filter(row=>row.localGrant);
        const stored=await host.storeGet('app_state','letters_visit_v1');
        return valid.length && valid.every(row=>
          row.planId===value.planId && row.localGrant===value.localGrant)
            && stored.phone.planId===value.planId && stored.phone.localGrant===value.localGrant""",
        plan,
    )
    assert not site.count("letter")


def test_new_phone_requires_one_explicit_letter_permission_and_keeps_it_after_day_seven(visitor, site, monkeypatch):
    from backend.snow_app import proactive_message, public_service
    me, _ = prepared(visitor, local=True)
    assert not me.run("return lettersProbe.plans.some(p=>p.localGrant)")
    box = cost_sheet(me)
    assert me.run("""const box=document.querySelector("dialog[open]").textContent;
        const {providerName}=await import("/ui/line.js");
        return [box.includes(host.state.model),box.includes(providerName(host,host.state.provider)),box.includes("收费"),
          box.includes("手机通知与来信"),host.state.credentialRetention==="30d",
          box.includes("6 条"),box.includes("200 字"),box.includes("也占用次数")] """) == [True] * 8
    box.get_by_role("button", name="取消", exact=True).click()
    me.until("return lettersProbe.answer?.cancelled")
    assert not me.run("return !!host.localPreferences.getItem('project-snow-public:phone-local-consent:v1')")
    cost_sheet(me).get_by_role("button", name="确认开启", exact=True).click()
    plan = me.until("return lettersProbe.answer")
    assert set(plan) == {"v", "planId", "at", "localGrant"}
    assert me.run("""const event=lettersProbe.plans.at(-1);
        const saved=JSON.parse(host.localPreferences.getItem('project-snow-public:phone-local-consent:v1'));
        return event.planId===value.planId && event.localGrant===value.localGrant &&
          event.expiresAt>Date.now()+8*86400000 && saved.expires===event.expiresAt &&
          !JSON.stringify(lettersProbe.plans).includes(host.state.model) &&
          !JSON.stringify(lettersProbe.plans).includes(saved.token)""", plan)
    assert not site.count("letter")
    asleep(me, "lock")
    # A later local alarm after a week of visits. Preserve the original
    # consent and device alias, without skipping the cold day refresh.
    plan["at"] = me.run("""const at=lettersProbe.midnight+7*86400000+10*3600000;
        const visit=await host.storeGet("app_state","letters_visit_v1");
        await host.saveFeatureState("letters_visit_v1",{...visit,nextAt:at,phone:{...visit.phone,at}});
        return at""")
    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(plan["at"] / 1000, tz)
    monkeypatch.setattr(public_service, "datetime", Later)
    day = Later.now(proactive_message.SITE_TIME).date().isoformat()
    monkeypatch.setattr(proactive_message, "_day", lambda: day)
    calls = cold_start(me, plan, local=True, due=True)
    assert not any(path.endswith("/consent") for path in calls)
    assert me.run("return lettersProbe.plans.at(-1)?.localGrant===value", plan["localGrant"])
    assert check(me, {key:plan[key] for key in ("v","planId","at")}) == "delivered"
    assert site.count("letter") == 1


def test_phone_local_model_change_and_revert_never_restore_the_previous_permission(visitor, site):
    me, _ = prepared(visitor, local=True)
    cost_sheet(me).get_by_role("button", name="确认开启", exact=True).click()
    plan = me.until("return lettersProbe.answer")
    assert plan.get("localGrant")
    me.run("""const original=host.state.model;
        host.state.model="synthetic-other"; host.emit("line-changed");
        host.state.model=original; host.emit("line-changed");
        dispatchEvent(new Event("snow:phone-sync"))""")
    me.until("return lettersProbe.plans.at(-1)?.at===0")
    assert not me.run("""return host.localPreferences.getItem("project-snow-public:phone-local-consent:v1")!==null ||
        host.localPreferences.getItem("project-snow-public:phone-letter-device:v1")!==null""")
    cold_start(me, plan, local=True, expected=False)
    assert not me.run("return lettersProbe.plans.some(p=>p.localGrant)")
    assert not site.count("letter")


def assert_old_alarm_rejected(me, plan):
    # The bridge dispatches synchronously. Restore the virtual clock in the
    # same turn so an unrelated foreground wake cannot see a due visit.
    assert me.run("""const delta=lettersProbe.delta;
        let due=false, accepted;
        addEventListener("snow:phone-letter-request", ({detail, cancelable}) => {
            const age=Date.now()-detail.at;
            due=cancelable && detail.planId===value.planId && detail.at===value.at &&
                age>=0 && age<=15*60000;
        }, {once:true});
        try { accepted=lettersProbe.ask({v:1,planId:value.planId,at:value.at}); }
        finally { lettersProbe.delta=delta; }
        return due && !accepted && !await host.storeGet("app_state","letter_request_v1:"+value.planId)""", plan)


def test_turning_off_phone_costs_never_reuses_the_previous_approval_or_its_alarm(visitor, site):
    me, _ = prepared(visitor, local=True)
    calls = []
    me.page.on("request", lambda r: calls.append(True) if r.url.endswith("/rendezvous/consent") else None)
    cost_sheet(me).get_by_role("button", name="确认开启", exact=True).click()
    original = me.until("return lettersProbe.answer")
    assert original.get("localGrant")
    assert me.run("""const closed=await lettersProbe.decide(false);
        dispatchEvent(new Event("snow:phone-sync"));
        return closed.state""") == "revoked"
    me.until("return lettersProbe.plans.at(-1)?.at===0")
    assert not me.run("return !!host.localPreferences.getItem('project-snow-public:phone-local-consent:v1')")
    assert_old_alarm_rejected(me, original)
    assert len(calls) == 1 and not site.count("letter")
    assert me.run("return host.configured() && host.state.featurePreferences.proactivePreferences.enabled")
    cost_sheet(me).get_by_role("button", name="确认开启", exact=True).click()
    replacement = me.until("return lettersProbe.answer")
    assert replacement.get("localGrant") and replacement["localGrant"] != original["localGrant"]
    assert replacement["planId"] != original["planId"]
    assert_old_alarm_rejected(me, original)
    assert len(calls) == 2 and not site.count("letter")


def test_relay_identity_stays_on_screen_and_a_changed_model_cannot_use_the_open_sheet(visitor, site):
    me, _ = prepared(visitor, local=True)
    # The synthetic provider is not called. Exercise just the same retained
    # relay projection as a successful foreground connection would supply.
    me.run("""const s=host.state;
        s.config.providers.push({provider_id:host.constants.RELAY_PROVIDER,display_name:"中转站"});
        host.setLine({credential:s.credential,provider:host.constants.RELAY_PROVIDER,
            relayBase:"https://relay.example.com/custom/v1",relayHost:"relay.example.com",
            model:"test-chat-model",expiresAt:s.credentialExpiresAt,retention:s.credentialRetention})""")
    # Keep this display-only relay fixture in process. No sealed credential
    # from another provider may ever be sent to an actual relay.
    me.page.route("**/public/v2/letters/device/android/challenge",
                  lambda route: route.fulfill(json={"nonce": "local-display-fixture"}))
    box = cost_sheet(me)
    assert "中转站 · relay.example.com" in box.inner_text()
    assert "test-chat-model" in box.inner_text()
    assert "/custom" not in box.inner_text()
    me.run("host.state.model='new-model';host.emit('line-changed')")
    box.get_by_role("button", name="确认开启", exact=True).click()
    me.until("return !!lettersProbe.answer")
    assert not me.run("""return !!lettersProbe.answer.localGrant ||
        !!host.localPreferences.getItem("project-snow-public:phone-local-consent:v1") ||
        JSON.stringify(lettersProbe.plans).includes("relay.example.com")""")
    assert not site.count("letter")


def test_offline_phone_close_requires_retirement_before_a_new_challenge(visitor, site):
    from tests.browser.test_phone_lifecycle import phone_loopback

    me, _ = prepared(visitor, local=True)
    cost_sheet(me).get_by_role("button", name="确认开启", exact=True).click()
    permission = me.until("return lettersProbe.answer")
    assert permission.get("localGrant")
    calls = []
    offline = True

    def revoke(route):
        calls.append("close")
        if offline:
            return route.abort("internetdisconnected")
        response = phone_loopback(route, site.origin, "/public/v2/letters/device/android/revoke", "")
        assert response.status == 200
        return route.fulfill(response=response)

    me.page.route("**/public/v2/letters/device/android/revoke", revoke)
    me.run("""await lettersProbe.decide(false);
        const key='project-snow-public:phone-local-consent:v1';
        lettersProbe.closeKey=key+':closing'""")
    me.until("return lettersProbe.plans.at(-1)?.at===0")
    assert me.run("""const pending=JSON.parse(host.localPreferences.getItem(lettersProbe.closeKey));
        return pending && Object.keys(pending).sort().join()==='expires,installation_id,owner' &&
          !host.localPreferences.getItem("project-snow-public:phone-local-consent:v1")""")
    assert_old_alarm_rejected(me, permission)
    assert not me.run("return !!await lettersProbe.decide(true) || !!document.querySelector('dialog[open]')")
    assert calls
    offline = False
    before = len(calls)
    me.run("""dispatchEvent(new Event("online")); dispatchEvent(new Event("snow:resume"));
        dispatchEvent(new Event("snow:phone-sync"))""")
    me.until("return !host.localPreferences.getItem(lettersProbe.closeKey)")
    assert len(calls) == before + 1
    cost_sheet(me).get_by_role("button", name="确认开启", exact=True).click()
    replacement = me.until("return lettersProbe.answer")
    assert replacement["localGrant"] != permission["localGrant"]
    assert not site.count("letter")


@pytest.mark.parametrize("fault", ["lost", "cancel"])
def test_lost_confirmation_or_concurrent_close_retires_exactly_that_permission(visitor, site, fault):
    from tests.browser.test_phone_lifecycle import phone_loopback

    me, _ = prepared(visitor, local=True)
    consent_path = "/public/v2/rendezvous/consent"
    close_path = "/public/v2/letters/device/android/revoke"
    issued, revoked, held = [], [], []

    def consent(route):
        response = phone_loopback(route, site.origin, consent_path, "")
        assert response.status == 200
        issued.append(route.request.post_data_json["model_session_id"])
        if fault == "lost":
            route.abort("internetdisconnected")
        else:
            held.append((route, response))

    def close(route):
        response = phone_loopback(route, site.origin, close_path, "")
        assert response.status == 200
        revoked.append(route.request.post_data_json["installation_id"])
        route.fulfill(response=response)

    me.page.route("**" + consent_path, consent)
    me.page.route("**" + close_path, close)
    cost_sheet(me).get_by_role("button", name="确认开启", exact=True).click()
    if fault == "cancel":
        me.until("""return !!host.localPreferences.getItem("project-snow-public:phone-local-consent:v1:closing")""")
        me.run("await lettersProbe.decide(false)")
        me.until("""return !host.localPreferences.getItem("project-snow-public:phone-local-consent:v1:closing")""")
        route, response = held.pop()
        route.fulfill(response=response)
    me.until("return lettersProbe.answer?.failed")
    me.until("""return !host.localPreferences.getItem("project-snow-public:phone-local-consent:v1:closing")""")
    assert len(issued) == 1 and issued == revoked
    assert not me.run("""dispatchEvent(new Event("snow:phone-sync"));
        return !!host.localPreferences.getItem("project-snow-public:phone-local-consent:v1") ||
            !!host.localPreferences.getItem("project-snow-public:phone-letter-device:v1") ||
            lettersProbe.plans.some(p=>p.localGrant)""")
    assert not site.count("letter")


def device(visitor):
    me, _ = prepared(visitor, duration="3d", modern=True)
    plan = me.until("const p=lettersProbe.plans.at(-1); return p?.localGrant && p")
    assert set(plan) == {"v", "at", "planId", "localGrant", "reason", "recoverable", "expiresAt"}
    assert plan["planId"] != plan["localGrant"] and len(plan["localGrant"]) == 36
    assert me.run("""const p=(await host.storeGet("app_state","letters_visit_v1")).phone;
        return p.localGrant===value && p.binding!==value &&
            !JSON.stringify(lettersProbe.plans).includes(p.binding)""",
                  plan["localGrant"])
    return me, plan


def test_long_quiet_interval_moves_the_plan_without_renewing_or_charging(visitor, site):
    me, first = device(visitor)
    # The account bridge re-announces the same disabled status inside
    # phoneScope(true), including when nothing about the permit changed.
    me.run("""const publish=host.phoneLetters.scope;
        host.phoneLetters.scope=force=>{
          publish(force); host.emit("account-letters-changed",{enabled:false});
        }""")
    me.run("""const clock=shift=>new Date(Date.now()+shift*60000).toISOString().slice(11,16);
        const quietHours={enabled:true,timeZone:"UTC",start:clock(-5),end:clock(7*60)};
        await host.saveUiPreferences({viewPreferences:{quietHours}},true);
        host.emit("quiet-hours-changed",{}); dispatchEvent(new Event("snow:phone-sync"))""")
    next_plan = me.until("const p=lettersProbe.plans.at(-1);return p?.at>Date.now()+6*3600000 && p")
    assert next_plan["planId"] != first["planId"]
    assert next_plan["localGrant"] == first["localGrant"]
    assert next_plan["expiresAt"] == first["expiresAt"]
    assert not site.count("letter")
    me.run("host.emit('account-letters-changed',{enabled:true})")
    me.until("return lettersProbe.plans.at(-1)?.at===0")
    assert not me.run("""return !!host.localPreferences.getItem('project-snow-public:phone-letter-device:v1')
        || lettersProbe.ask({v:1,planId:value.planId,at:value.at})""", next_plan)
    assert not site.count("letter")


def test_late_alarm_only_replaces_the_deadline_without_sending_a_request(visitor, site):
    me, plan = device(visitor)
    asleep(me, "lock")
    assert me.run("""SnowPhone.letterAllowed=()=>false;
        SnowPhone.rescheduleLetter=(id,at)=>id===value.planId && at===value.at;
        return lettersProbe.ask({v:1,planId:value.planId,at:value.at},16*60000)""", plan)
    result = me.until("return lettersProbe.results.at(-1)")
    assert result["status"] == "skipped"
    assert me.run("""const p=lettersProbe.plans.at(-1);
        return p.localGrant===value.localGrant && p.at>Date.now() && p.planId!==value.planId &&
          !await host.storeGet("app_state","letter_request_v1:"+value.planId)""", plan)
    assert not site.count("letter")


@pytest.mark.parametrize("fresh", [False, True])
def test_cold_device_requires_a_fresh_signed_day_before_any_charge(visitor, site, monkeypatch, fresh):
    from backend.snow_app import proactive_message, public_service

    me, original = device(visitor)
    asleep(me, "lock")
    me.run("""const before=lettersProbe.midnight-60000;
        Date.now=()=>before;
        await host.saveFeatureState("letters_visit_v1",{nextAt:lettersProbe.midnight+60000});
        dispatchEvent(new Event("snow:phone-sync"))""")
    next_plan = me.until("""const next=lettersProbe.plans.at(-1);
        return next?.at===lettersProbe.midnight+60000 && next""")
    assert next_plan["localGrant"] == original["localGrant"]
    plan = {key: next_plan[key] for key in ("v", "planId", "at")}
    if fresh:
        # Advance only the synthetic server's schedule day. Its signed
        # package, site requests and permission checks still run end to end.
        class Tomorrow(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.fromtimestamp(plan["at"] / 1000, tz)

        monkeypatch.setattr(public_service, "datetime", Tomorrow)
        day = Tomorrow.now(proactive_message.SITE_TIME).date().isoformat()
        monkeypatch.setattr(proactive_message, "_day", lambda: day)
    calls = cold_start(me, plan, due=True, modern=True)
    assert "/public/v1/presence/resolve" not in calls
    assert not me.run("return host.phoneLetters.current() || host.state.writerOwned")
    assert check(me, plan) == ("delivered" if fresh else "unavailable")
    assert calls.count("/public/v1/presence/resolve") == 1
    assert calls.count("/public/v2/letters") == site.count("letter") == int(fresh)
    if fresh:
        assert me.run("""const p=lettersProbe.plans.at(-1);
            return host.phoneLetters.current() && p.at>value.at &&
                p.localGrant===value.localGrant && p.expiresAt===value.expiresAt""", next_plan)
    me.page.unroute_all(behavior="wait")
