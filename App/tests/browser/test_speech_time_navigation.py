"""The real dispatch paths recompute the current zone after wake and preference changes."""
from tests.browser.site import LIFU, MIYA
from tests.browser.test_account import talk
from tests.browser.test_groups import say, settled, start_group


def test_speech_uses_new_device_zone_on_wake_and_manual_zone_in_groups(visitor):
    me = visitor(phone=True)
    me.scene_settled()
    clock = me.page.context.new_cdp_session(me.page)
    clock.send("Emulation.setTimezoneOverride", {"timezoneId": "Asia/Shanghai"})
    stamps = []

    def collect(request):
        if request.method == "POST" and "x-snow-time-zone" in request.headers:
            stamps.append(tuple(request.headers.get(key) for key in
                                ("x-snow-time-zone", "x-snow-last-at", "x-snow-quiet")))

    me.page.on("request", collect)
    talk(me, LIFU, "在等雪停")
    assert stamps[-1] == ("Asia/Shanghai", None, "00:00-08:00")
    me.run("document.dispatchEvent(new Event('freeze'))")
    clock.send("Emulation.setTimezoneOverride", {"timezoneId": "America/New_York"})
    me.run("document.dispatchEvent(new Event('resume'));document.dispatchEvent(new Event('visibilitychange'))")
    talk(me, LIFU, "刚回来")
    assert stamps[-1][0] == "America/New_York" and stamps[-1][1].isdigit()
    me.run("""await host.saveUiPreferences(current => ({viewPreferences:{...current.viewPreferences,
        quietHours:{enabled:true,start:"23:00",end:"08:30",timeZone:"Asia/Tokyo"}}}),true)""")
    start_group(me, LIFU, MIYA)
    say(me, "里芙，你先说。")
    settled(me, 1)
    assert stamps[-1] == ("Asia/Tokyo", None, "23:00-08:30")
    me.until("return !host.busy()")
    say(me, "米娅，你也说说。")
    settled(me, 2)
    assert stamps[-1][0] == "Asia/Tokyo" and stamps[-1][1].isdigit()
