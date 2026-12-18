"""Synthetic model, real scheduler and IndexedDB, no network outside the test site."""
import pytest

from tests.browser.site import LIFU, MIYA
from tests.browser.test_groups import start_group


def connected(me):
    me.scene_settled()
    me.run("""await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false}}},true);
        window.scheduleReads = 0;
        const real = host.v2;
        host.v2 = (path, ...args) => {
          if (path === "/proactive/schedule") ++scheduleReads;
          return real(path, ...args);
        };
        Object.defineProperty(document, "hidden", {configurable:true, value:false, writable:true});
        window.switchTo = hidden => {
          document.hidden = hidden;
          document.dispatchEvent(new Event("visibilitychange"));
          if (!hidden) {
            dispatchEvent(new Event("pageshow"));
            dispatchEvent(new Event("focus"));
          }
        };""")
    me.connect()
    me.until("""return host.configured() && !host.busy() &&
        (await host.storeGet('app_state','letters_visit_v1'))?.nextAt > Date.now()""")


@pytest.mark.parametrize("phone", [False, True])
def test_sleep_through_a_window_and_wake_once_without_redrawing(visitor, site, phone):
    me = visitor(letters=True, phone=phone)
    connected(me)
    me.run("""switchTo(true);
        window.due = Date.now() - 8 * 3600000;
        await host.saveFeatureState("letters_visit_v1", {nextAt:due});
        dispatchEvent(new Event("online"));
        await wait(1700);""")
    assert not site.spent
    assert me.run("""return !scheduleReads && (await host.storeGet("app_state", "letters_visit_v1")).nextAt === due""")
    me.run("for(let i=0; i<8; ++i) { switchTo(true); switchTo(false); }")
    me.until("return (await host.storeAll('messages')).filter(m => m.source === 'letter').length === 1")
    me.run("switchTo(true); switchTo(false); await wait(1800)")
    assert me.run("""return scheduleReads === 1 &&
        (await host.storeGet("app_state", "letters_visit_v1")).nextAt > Date.now() + 29 * 60000""")
    # Let the browser report its real hidden transition while unloading.
    assert me.run("return delete document.hidden && !document.hidden")
    me.page.reload()
    me.scene_settled()
    me.page.wait_for_timeout(1800)
    assert site.count("letter") == 1


def test_group_wakes_once_while_letters_are_off_then_respects_disabled_groups(visitor, site):
    me = visitor(letters=True, phone=True)
    connected(me)
    start_group(me, LIFU, MIYA)
    me.run("""const {setWriting}=await import("/ui/news.js");
        await setWriting(host,false);
        switchTo(true);
        const {client, selectedId}=host.groups();
        await client.store.updateLocal(selectedId, g => {
          g.createdAt = g.lastMessageAt = new Date(Date.now()-5*3600000).toISOString();
        });
        await client.refresh();
        host.go("home");
        document.activeElement.blur();
        await host.saveFeatureState("letters_visit_v1", {nextAt:Date.now()-3600000});
        dispatchEvent(new Event("online"));
        await wait(1600);""")
    assert not site.spent
    me.run("""const {setGroupWriting}=await import("/ui/news.js");
        await setGroupWriting(host,false);
        switchTo(false); await wait(1800);""")
    assert not site.spent
    me.run("""const {setGroupWriting}=await import("/ui/news.js");
        await setGroupWriting(host,true);
        for (let i=0;i<5;i++) { switchTo(true); switchTo(false); }""")
    me.until("""return (await host.groups().client.store.state()).messages.filter(m => m.role === "character").length === 2""")
    assert site.count("group") == 2
    assert me.run("""const {setGroupWriting}=await import("/ui/news.js");
        await setGroupWriting(host,false);
        switchTo(true); switchTo(false);
        await wait(1800);
        return !scheduleReads && (await host.storeGet("app_state","group_proactive_daily_v1")).rounds.length === 1""")
    assert site.count("group") == 2 and not site.count("letter")
