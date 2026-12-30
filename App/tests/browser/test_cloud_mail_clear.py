"""Persist the inbox cutoff independently of a later cloud push, local arrivals and reloads."""

import pytest

from tests.browser.site import LIFU
from tests.browser.test_account import SYNC
from tests.browser.test_account_letters import item, recipient


@pytest.mark.parametrize("whole", [False, True])
def test_clear_snapshot_survives_new_mail_disk_retry_and_navigation(visitor, site, whole):
    me = recipient(visitor)
    first = item(5)
    me.page.route(
        "**/public/v2/letters/inbox?*",
        lambda r: r.fulfill(
            json={
                "items": [first] if r.request.url.endswith("after=0") else [],
                "more": False,
                "high_watermark": 8 if r.request.url.endswith("after=8") else 5,
            }
        ),
    )
    assert me.run("return await host.background.pull(true)")
    assert len(me.messages(LIFU)) == 1
    me.run("await (await import('/ui/cloud.js')).turnOn(host)")
    me.run(SYNC)
    assert me.run("return host.state.account.records.letter_clear_through")
    original, retried = [], []

    def clear_mail(route):
        original.append(route.request.post_data_json)
        route.fulfill(json={"removed": 1, "through": 5})

    def submit(route):
        body = route.request.post_data_json
        if not body["stream_id"].startswith("thread:"):
            route.continue_()
            return
        assert route.request.headers.get("x-snow-record-session")
        retried.append(body)
        route.fulfill(json={"stream_id": body["stream_id"], "epoch": body["expected_epoch"] + 1})

    me.page.route("**/public/v2/letters/inbox/clear", clear_mail)
    me.page.route("**/public/v2/records/clear", submit)
    me.run("""window.flushed = [];
        const old=window.fetch;
        window.fetch=(url,options)=>{
            if(options?.keepalive && String(url).endsWith('/records/clear')){
                window.flushed.push(JSON.parse(options.body));return Promise.resolve();
            }
            return old(url,options);
        };
        await host.saveFeatureState("account_letter_cursor_v1",{after:5});""")
    if whole:
        me.run("await host.clearAllHistory()")
    else:
        me.run("void host.deleteCharacterHistory(value)", LIFU)
        sheet = me.page.get_by_role("dialog")
        sheet.get_by_role("button", name="清空", exact=True).click()
        me.page.locator("#toast").get_by_text("记录已清空", exact=False).wait_for()
    assert original == [
        {"scope": "all", "through": 5} if whole else {"scope": "thread", "through": 5, "character_id": LIFU}
    ]
    # A different device may deliver a newer entry before sync, even while this tab is idle.
    me.run('await host.saveFeatureState("account_letter_cursor_v1",{after:8})')
    me.until(
        """const {CloudBook}=await import('/ui/cloud.js');
        const book=await CloudBook.open(indexedDB,host.storageName('project-snow-public-cloud'));
        try {return book.meta.letterClears?.['thread:'+value]?.through===5;}
        finally {book.db.close()}""",
        LIFU,
    )
    # Wait until the idle preparation timer has run. Capture only keepalive payloads.
    me.page.wait_for_timeout(450)
    me.run("window.dispatchEvent(new PageTransitionEvent('pagehide'))")
    attempts = me.run("return window.flushed.filter(v=>v.stream_id.startsWith('thread:'))")
    assert attempts and all(item["letter_through"] == 5 for item in attempts)
    me.page.reload()
    me.scene_settled()
    me.until("return host.state.account?.records?.enabled && host.state.writerOwned")
    me.run(SYNC)
    assert retried and all(item["letter_through"] == 5 for item in retried)
    assert any(item["stream_id"] == "thread:" + LIFU for item in retried)
    assert all(item["cursor"] and item["expected_epoch"] >= 0 for item in retried)
    assert me.run("return (await host.storeGet('app_state','account_letter_cursor_v1')).after") == 8
    assert not site.spent
