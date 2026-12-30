"""Real device-letter controls against a synthetic native port and a loopback account."""
from itertools import count
from pathlib import Path

import pytest

from tests.browser.site import KEY, LIFU
from tests.browser.test_account import fill_in
from tests.browser.test_account_letters import item
from tests.browser.test_phone_letter_access import connect, settings, submit
from tests.browser.test_phone_lifecycle import app, phone_loopback, phone_visitor  # noqa: F401

NAMES = count(1)
PORT = """
window.device = { available:true, active:false, waiting:false, consent:0, stops:0, quiet:null,
    notices:0, confirmation:false, reason:"off", bad:0 };
window.webkit = {messageHandlers:{projectSnowIOS:{async postMessage({action,args}){
    if (action === "session" || action === "ready") return true;
    if (action === "vault") {
        if (args.operation === "load") return device.line || null;
        if (args.operation === "clear" || args.line?.model !== device.line?.model) device.active = false;
        device.line = args.line || null;
        return true;
    }
    if (action === "notifications" || action === "reminder") {
        if (args.enabled === true || args.at > 0) device.notices++;
        return false;
    }
    if (action !== "localLetters") return null;
    if (!Object.keys(args).length) return {
      available: !!device.line && device.available, enabled:device.active, pending:device.waiting,
      expiresAt: device.active ? device.line.expiresAt : 0, reason:device.reason
    };
    if (args.enabled === true) {
        if (Object.keys(args).sort().join() !== "enabled,quiet") device.bad++;
        device.consent++;
        if (!device.line || !device.confirmation) return false;
        device.active=true;device.waiting=false;device.reason="ready";device.quiet=JSON.stringify(args.quiet);
        return true;
    }
    if (args.enabled === false) {
        device.stops++;
        device.active=false; device.waiting=!!device.offline;
        device.reason=device.waiting ? "pending" : "off";
        return !device.waiting;
    }
    if (args.quiet && device.active && JSON.stringify(args.quiet)!==device.quiet) {
        device.waiting=true;
        device.reason="clock";
    }
    return true;
}}}};
""" + (Path(__file__).resolve().parents[2] / "ios/Resources/WebBridge.js").read_text("utf8")


def recipient(visitor):
    me = app(visitor, bridge=PORT)
    me.scene_settled()
    page = me.page

    def offer(route):
        response = phone_loopback(route, me.site.origin, "/public/v1/config", "")
        data = response.json()
        letters = data["proactive_messages"]["letters"]
        letters["device"] = {"enabled": True, "notice_version": "device-letter-cost-1", "inbox_days": 30}
        letters["background"] = {"enabled": True, "notice_version": "background-letter-cost-1", "inbox": True}
        route.fulfill(response=response, json=data)

    page.route("**/public/v1/config", offer)
    page.route("**/public/v2/letters/background", lambda route: route.fulfill(
        json={"enabled": False, "worker_available": False}))
    page.reload()
    me.scene_settled()
    fill_in(me, "iosdevice" + str(next(NAMES)), new=True, sync=False)
    me.until("""return host.state.account?.signed_in && !host.state.changingAccount &&
        !host.state.staleProactiveWorld && !host.state.account.records.enabled && host.deviceLetters""")
    me.scene_settled()
    box = connect(me)
    box.get_by_label("加密存到我的账号").uncheck()
    assert "钥匙串" in box.inner_text()
    box.get_by_label("API Key", exact=True).fill(KEY)
    submit(box)
    box.wait_for(state="detached")
    me.until("return host.configured() && !!device.line?.model && host.deviceLetters.view().canStart")
    page.set_viewport_size({"width": 320, "height": 662})
    return me


@pytest.mark.parametrize("stop", ["direct", "master"])
def test_local_consent_cancel_pause_clock_restore_delivery_and_explicit_stop(visitor, site, stop):
    me = recipient(visitor)
    page = me.page
    events = []
    page.on("request", lambda request: events.append(1) if "/letters/device/" in request.url else None)
    body = settings(me)
    switch = body.get_by_role("switch", name="本机后台来信", exact=True)
    me.until("return !!document.querySelector('.device-letter-status')")
    assert me.run("""return !device.active && !device.consent && !host.state.account.line &&
        !host.state.account.records.enabled && document.body.scrollWidth<=innerWidth+1""")
    assert not switch.is_disabled()
    assert not body.get_by_role("switch", name="后台主动来信", exact=True).count()
    assert not body.get_by_text("允许 2 小时", exact=True).count()
    switch.tap()
    me.until("return device.consent===1 && !host.deviceLetters.view().changing")
    assert switch.get_attribute("aria-checked") == "false"
    me.run("device.confirmation=true")
    switch.tap()
    me.until("return device.consent===2 && host.deviceLetters.view().enabled")
    assert switch.get_attribute("aria-checked") == "true"
    assert me.run("return [device.notices, device.bad]") == [0, 0]
    body = settings(me, "chat")
    body.get_by_role("button", name="调整时段").tap()
    modal = page.get_by_role("dialog", name="主动消息免打扰")
    modal.get_by_label("结束时间").fill("09:35")
    modal.get_by_role("button", name="保存").tap()
    me.until("return host.deviceLetters.view().reason==='clock'")
    assert me.run("return device.consent===2 && device.waiting")
    body = settings(me)
    body.get_by_role("button", name="确认时段").tap()
    me.until("return device.consent===3 && host.deviceLetters.view().reason==='ready'")
    assert me.run("return JSON.parse(device.quiet).end==='09:35' && !device.waiting")
    incoming = item(9, LIFU)
    assert me.run("""const read = host.v2;
      host.v2 = async (path, args) => path.startsWith('/letters/inbox?') ?
        {items:path.endsWith('=0')?[value]:[], more:false, high_watermark:9} : read(path, args);
      const resume = () => dispatchEvent(new CustomEvent('projectsnow:ios', {detail:{type:'resume'}}));
      resume(); await host.background.pull(true);
      resume(); await host.background.pull(true);
      host.v2 = read;
      return host.unread(value.character_id)===1 && !host.state.account.records.enabled;""", incoming)
    assert len(me.messages(LIFU)) == 1
    if stop == "direct":
        me.run("device.offline=true")
        switch.tap()
        me.until("return host.deviceLetters.view().pending && !device.active")
        assert switch.is_disabled() and switch.get_attribute("aria-checked") == "false"
        me.run("device.offline=false; device.waiting=false; device.reason='off'")
        body.get_by_role("button", name="重新检查", exact=True).tap()
        me.until("return host.deviceLetters.view().canStart")
    else:
        settings(me, "chat").get_by_role("switch", name="她们主动发消息").tap()
        me.until("""return !device.active &&
            host.state.featurePreferences.proactivePreferences.enabled===false""")
    assert me.run("return device.stops===1 && device.consent===3 && !device.bad && !host.state.account.line")
    assert not events and not site.spent
