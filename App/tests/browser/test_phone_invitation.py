"""Synthetic top-level bridge, local-only consent and a disabled cloud account."""
from contextlib import contextmanager
from urllib.parse import urlsplit
from uuid import uuid4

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
    assert me.run("""return invitationEvents.every(e=>
        Object.keys(e).join()==="at" && Number.isSafeInteger(e.at))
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


@contextmanager
def check_session_summary(me, changing):
    if not changing:
        yield
        return
    # These two tests change the page's session while leaving its old cookie in
    # place. Check that exact rejection, even when the home summary runs at idle.
    old = me.run("return host.state.account.session_id")
    target = me.run("return location.origin") + "/public/v2/heim/feed"
    header = "x-snow-record-session"

    def changed(response):
        return response.url == target and response.request.headers.get(header) != old

    with me.page.expect_response(changed) as rejected:
        yield
    reply = rejected.value
    assert reply.request.method == "POST"
    assert reply.request.headers[header] == me.run("return host.state.account.session_id")
    assert reply.status == 409 and reply.json()["detail"]["code"] == "record_session_changed"
    me.until("""const home = host.circleHome?.querySelector('[data-circle=heim]');
        return home?.textContent.includes('摘要暂时不可用') && !home.querySelector('.circle-excerpt')""")
    me.errors.remove("409 /public/v2/heim/feed")


@contextmanager
def check_session_reads(me, session):
    if session is None:
        yield
        return
    # Only the page's identity changed. The original cookie must reject both
    # fresh GETs on each wake, without a fallback to the old session header.
    root = me.site.origin + "/public/v2/letters"
    status, inbox = root + "/background", root + "/inbox?after=0"
    requests = []

    def observe(request):
        if request.url.startswith(root):
            requests.append(request)

    me.page.on("request", observe)
    try:
        with me.page.expect_response(status) as settings, me.page.expect_response(inbox) as messages:
            yield
        for response in (settings.value, messages.value):
            assert response.request.headers.get("x-snow-record-session") == session
            assert response.status == 409
            detail = response.json()["detail"]
            assert detail["code"] == "record_session_changed" and detail["retryable"] is False
        assert me.run("""const status = host.background.view();
            return !status.known && !status.enabled && !status.canStart""")
        assert sorted((r.method, r.url) for r in requests) == [("GET", status), ("GET", inbox)]
        # Consume only these verified responses. Extra errors still fail teardown.
        for url in (status, inbox):
            me.errors.remove(f"409 {urlsplit(url).path}")
    finally:
        me.page.remove_listener("request", observe)


@pytest.mark.parametrize("change", ["signout", "session", "model", "expiry", "expired", "disconnect"])
def test_exact_line_refresh_only_and_cancellation_on_identity_change(visitor, site, change):
    me = visitor(phone=True)
    me.scene_settled()
    me.page.add_init_script(INIT)
    me.page.reload()
    me.until("return window.deviceReady")
    fill_in(me, "check" + change, new=True, sync=False)
    me.until("""return host.state.account?.signed_in && !host.state.changingAccount &&
        !host.state.staleProactiveWorld""")
    me.scene_settled()
    me.run("""await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false}}},true);
        window.due = Date.now() + 500000;
        await host.saveFeatureState("letters_visit_v1", {nextAt:due});""")
    me.connect()
    me.until("return invitationEvents.at(-1)?.at === due")
    assert me.run("""const {proactive} = await host.features();
        await host.loadAccount();
        return proactive.preferences().enabled && invitationEvents.at(-1)?.at === due""")
    session = str(uuid4()) if change == "session" else None
    if session:
        # Drain the exact-line refresh before observing a different identity.
        assert me.run("""const {background} = host;
            const [status, read] = await Promise.all([background.refresh(), background.pull()]);
            return status.known && !status.enabled && read && host.state.account.session_id !== value
            """, session)
    # Changing the account and the later native handshake wake the inbox independently.
    with check_session_summary(me, session is not None), check_session_reads(me, session):
        me.run("""const [change, session] = value, account = structuredClone(host.state.account);
            const line = edit => host.setAccount({...account,line:{...account.line,...edit}});
            if (change === "signout") host.setAccount({signed_in:false});
            if (change === "disconnect") host.clearCredential();
            if (change === "session") host.setAccount({...account,session_id:session});
            if (change === "model") line({model:"another-model"});
            if (change === "expiry") line({expires_ms:account.line.expires_ms-1000});
            if (change === "expired") line({expires_ms:Date.now()-1});""", [change, session])
        me.until("return !(await host.features()).proactive.preferences().enabled")
    with check_session_reads(me, session):
        assert me.run("""const {proactive} = await host.features();
            dispatchEvent(new Event("snow:phone-sync"));
            return !proactive.preferences().enabled && invitationEvents.at(-1)?.at === 0;""")
    assert not site.spent
