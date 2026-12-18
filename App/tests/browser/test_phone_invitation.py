"""Synthetic top-level bridge, local-only consent and a disabled cloud account."""
import pytest

from tests.browser.test_account import fill_in
from tests.browser.test_device_navigation import SHELL


INIT = SHELL + """
window.invitationEvents = [];
window.bridgeOrder = [];
const post = SnowNative.postMessage;
SnowNative.postMessage = body => {
    if (JSON.parse(body).op === "phoneScope") bridgeOrder.push("scope");
    post(body);
};
addEventListener("snow:phone-invitation", ({detail}) => {
    bridgeOrder.push("invitation");
    invitationEvents.push(detail);
});
"""


@pytest.mark.parametrize("cloud", [False, True])
def test_authorized_schedule_only_and_no_native_generation(visitor, site, cloud):
    me = visitor(phone=True, letters=True)
    me.scene_settled()
    page = me.page
    page.add_init_script(INIT)
    page.reload()
    me.until("return window.deviceReady")
    me.run("""await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false}}},true);
        dispatchEvent(new CustomEvent("snow:phone-sync",{detail:{tracking:false}}))""")
    assert me.run("return invitationEvents.every(e=>!e.at)")
    fill_in(me, "wakefirst" if cloud else "wakesecond", new=True, sync=cloud)
    me.until("""return host.state.account?.signed_in && !host.state.changingAccount &&
        !host.state.staleProactiveWorld && !!host.state.account.records.enabled === value""", cloud)
    me.scene_settled()
    me.run("""await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false}}},true);
        window.due = Date.now() + 6 * 60000;
        await host.saveFeatureState("letters_visit_v1", {nextAt:due});""")
    assert me.run("return invitationEvents.every(e=>!e.at)")
    me.connect()
    me.until("return host.configured() && invitationEvents.some(e=>e.at===due)")
    assert me.run("""return invitationEvents.every(e=>Object.keys(e).join()==="at" && Number.isSafeInteger(e.at))
        && phonePosts.filter(post=>post.op==="phoneScope").at(-1).args.enabled===value""", cloud)
    assert me.run("""bridgeOrder.length = 0;
        dispatchEvent(new CustomEvent("snow:phone-sync",{detail:{tracking:false}}));
        return [bridgeOrder.join(), invitationEvents.at(-1).at === due]""") == ["scope,invitation", True]
    assert me.run("""invitationEvents.length=0;
        for (const hidden of [true,false]) {
          Object.defineProperty(document,"hidden",{value:hidden,configurable:true});
          document.dispatchEvent(new Event("visibilitychange"));
        }
        dispatchEvent(new Event("pageshow"));
        return invitationEvents.length>=3 && invitationEvents.every(e=>e.at===due) &&
          (await host.storeGet("app_state","letters_visit_v1")).nextAt === due""")
    me.run("""const {letters} = await import("/ui/news.js");
        const {proactive} = await host.features();
        window.next = due + 90000;
        await host.saveFeatureState("letters_visit_v1", {nextAt:next});
        await letters(host, proactive);""")
    me.until("return invitationEvents.at(-1)?.at === next")
    me.run("""const {setWriting}=await import("/ui/news.js");
        await setWriting(host,false);
        dispatchEvent(new CustomEvent("snow:phone-sync",{detail:{tracking:false}}));""")
    assert me.run("return invitationEvents.at(-1)?.at === 0")
    assert not site.spent


def test_browser_without_native_transport_never_receives_timing(visitor, site):
    me = visitor()
    me.scene_settled()
    me.run("""window.received = 0;
        addEventListener("snow:phone-invitation", () => ++received);
        window.SnowPhone = {};
        host.emit("letter-planned", {nextAt: Date.now() + 60000});
        dispatchEvent(new Event("snow:phone-sync"));
        document.dispatchEvent(new Event("visibilitychange"));""")
    assert me.run("return received") == 0
    assert not site.spent


@pytest.mark.parametrize("change", ["signout", "session", "model", "expiry", "expired", "disconnect"])
def test_exact_line_refresh_only_and_cancellation_on_identity_change(visitor, site, change):
    me = visitor(phone=True)
    me.scene_settled()
    me.page.add_init_script(INIT)
    me.page.reload()
    me.until("return window.deviceReady")
    fill_in(me, "check" + change, new=True, sync=False)
    me.until("return host.state.account?.signed_in && !host.state.changingAccount && !host.state.staleProactiveWorld")
    me.scene_settled()
    me.run("""await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false}}},true);
        window.due = Date.now() + 500000;
        await host.saveFeatureState("letters_visit_v1", {nextAt:due});""")
    me.connect()
    me.until("return invitationEvents.at(-1)?.at === due")
    assert me.run("""const {proactive} = await host.features();
        await host.loadAccount();
        return proactive.preferences().enabled && invitationEvents.at(-1)?.at === due""")
    assert me.run("""const {proactive} = await host.features(), account = structuredClone(host.state.account);
        if (value === "signout") host.setAccount({signed_in:false});
        if (value === "disconnect") host.clearCredential();
        if (value === "session") host.setAccount({...account,session_id:crypto.randomUUID()});
        if (value === "model") host.setAccount({...account,line:{...account.line,model:"another-model"}});
        if (value === "expiry") host.setAccount({...account,line:{...account.line,expires_ms:account.line.expires_ms-1000}});
        if (value === "expired") host.setAccount({...account,line:{...account.line,expires_ms:Date.now()-1}});
        await wait(180);
        dispatchEvent(new Event("snow:phone-sync"));
        return !proactive.preferences().enabled && invitationEvents.at(-1)?.at === 0;""", change)
    assert not site.spent
