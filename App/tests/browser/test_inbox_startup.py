"""An optional inbox outage must not disable manual chat or create a second scheduler."""

import re

from tests.browser.site import LIFU
from tests.browser.test_account import talk
from tests.browser.test_account_letters import recipient


def test_inbox_failure_at_boot_keeps_manual_chat_but_never_assumes_permission(visitor, site):
    me = recipient(visitor)
    me.scene_settled()
    calls = []

    def interrupt(route):
        calls.append(True)
        if len(calls) == 1:
            route.abort("internetdisconnected")
        else:
            route.continue_()

    me.page.route(re.compile(r"/modules/background-letters\.mjs(?:\?retry=\d+)?$"), interrupt)
    me.page.reload()
    me.scene_settled()
    me.page.get_by_text("收件箱未能加载", exact=False).wait_for()
    assert me.run("""return !!host.background && await host.background.reserve() &&
        !host.background.view().enabled && !await host.background.pull(true);""")
    assert me.run("""try { await host.background.set(true);return false; }
        catch (error) { return error.message==="worker_unavailable"; }""")
    assert not site.spent
    talk(me, LIFU, "合成手动对话")
    assert site.count("chat") == 1
    assert len(calls) == 1
    me.run("await host.background.refresh(true)")
    me.until("return !!host.background.view().known")
    assert me.run("return !host.background.view().enabled")
    assert len(calls) == 2 and site.count("chat") == 1
