"""Native shells only supply device labels. The account is still authenticated by the normal site flow."""

import pytest

from tests.browser.test_account import register


@pytest.mark.parametrize("platform, label", [("win32", "Windows"), ("darwin", "macOS")])
def test_desktop_session_is_not_labelled_as_a_browser_and_permissions_are_explicit(visitor, platform, label):
    me = visitor()
    me.run(
        """window.SnowDesktop = Object.freeze({platform:value,version:"2.1.0",v:1});
        Object.defineProperty(window,"Notification", { configurable:true, value: {
            permission:"default",requestPermission:async()=>"denied" } });""",
        platform,
    )
    observed = []

    def record(req):
        if req.url.endswith("/account/register"):
            data = req.post_data_json
            observed.append((data.get("platform"), data.get("device")))

    me.page.on("request", record)
    register(me)
    me.run("await host.state.accountReady;host.go('page','view')")
    assert observed == [("desktop", label + " · 小吉终端")]
    body = me.page.locator(".pbody")
    body.get_by_text("每次启动需重新允许", exact=False).wait_for()
    toggle = body.get_by_role("switch", name="系统通知")
    toggle.click()
    me.page.locator("#toast").get_by_text("请回到小吉终端窗口重试", exact=False).wait_for()
    assert toggle.get_attribute("aria-checked") == "false"


def test_ios_device_bell_is_authoritative_over_saved_web_preferences(visitor):
    me = visitor(phone=True)
    register(me)
    me.run("""await host.state.accountReady;
        window.deviceBell={enabled:false,changed:0};
        host.nativeNotifications=async next=>{deviceBell.changed++;deviceBell.enabled=next;return true};
        host.notificationState=async()=>deviceBell.enabled;
        await host.saveUiPreferences({viewPreferences:{...host.state.featurePreferences.viewPreferences,
            nativeNotify:true}});
        host.go('page','view');""")
    toggle = me.page.locator(".pbody").get_by_role("switch", name="系统通知")
    toggle.wait_for()
    me.page.locator(".pbody").get_by_text("Apple 推送令牌", exact=False).wait_for()
    assert toggle.get_attribute("aria-checked") == "false"
    toggle.click()
    me.until("return deviceBell.enabled && deviceBell.changed===1")
    me.run("deviceBell.enabled=false;host.emit('native-notifications-changed',{})")
    me.until("""const button=document.querySelector('.pbody [aria-label=系统通知]');
        return button?.getAttribute('aria-checked')==='false'""")
    assert me.run("return deviceBell.changed") == 1

    # The OS permission and APNs registration are not the user's choice of
    # reminders, and neither can silently enable provider access.
    me.run("""window.due=false;
        window.recordsBell={enabled:false,synced:false};
        host.noticeControls={
          records:{
            read:async()=>({...recordsBell,ready:recordsBell.enabled,available:true}),
            toggle:async next=>{recordsBell.enabled=next;return true},
          },
          state:async()=>({permission:'allowed',registration:'revoking',reminder:due}),
          toggle:async next=>{window.due=next;return true},
        };
        host.emit('native-notifications-changed',{});""")
    me.page.locator(".pbody").get_by_text("正在确认撤销登记", exact=False).wait_for()
    plan = me.page.locator(".pbody").get_by_role("switch", name="来信到时提醒")
    assert plan.get_attribute("aria-checked") == "false"
    plan.tap()
    me.until("return window.due && deviceBell.changed===1 && !deviceBell.enabled")
    me.until("""return document.querySelector('.pbody [aria-label=来信到时提醒]')
        ?.getAttribute('aria-checked')==='true'""")
    body = me.page.locator(".pbody")
    alerts = body.get_by_role("switch", name="跨设备消息提醒")
    body.get_by_text("完成一次同步后可用", exact=False).wait_for()
    assert alerts.count() == 0
    me.run("recordsBell.synced=true;host.emit('record-alerts-changed',{})")
    alerts.wait_for()
    alerts.tap()
    me.until("return recordsBell.enabled && due && !deviceBell.enabled")
    me.until("""return document.querySelector('.pbody [aria-label=跨设备消息提醒]')
        ?.getAttribute('aria-checked')==='true'""")
    alerts.tap()
    me.until("return !recordsBell.enabled && due && !deviceBell.enabled")
