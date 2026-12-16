"""Per-room invitation, real visuals plus a counting provider stub in two browser profiles."""
from tests.browser.site import LIFU, MIYA
from tests.browser.test_account import SYNC, fill_in, register
from tests.browser.test_groups import settled, start_group


def show_settings(me):
    me.page.get_by_role("button", name="训练后小聚，打开群资料").click()
    switch = me.page.locator("#info-panel").get_by_role("switch", name="群里主动说话", exact=True)
    switch.wait_for()
    return switch, me.page.get_by_label("群聊主动发言间隔", exact=True)


def test_account_group_settings_follow_the_room_across_devices(visitor, site):
    first, second = visitor(), visitor(phone=True, viewport={"width": 320, "height": 670})
    name = register(first)
    first.run(SYNC)
    start_group(first, LIFU, MIYA)
    group = first.run("return host.groups().selectedId")
    on, interval = show_settings(first)
    assert on.is_checked() and interval.input_value() == "0"
    interval.select_option("120")
    first.until("return host.state.account.group_speech?.[value]?.minutes === 120", group)
    on.click()
    first.until("return host.state.account.group_speech?.[value]?.enabled === false", group)
    first.run("host.closeDrawers()")
    first.run(SYNC)
    fill_in(second, name)
    second.until("return !!host.groups()?.group(value) && !host.state.cloud?.working", group)
    second.run("await host.openGroup(value)", group)
    on, interval = show_settings(second)
    assert not on.is_checked() and interval.is_disabled() and interval.input_value() == "120"
    assert interval.evaluate("node => node.getBoundingClientRect().right <= innerWidth")
    on.click()
    second.until("return host.state.account.group_speech?.[value]?.enabled === true", group)
    interval.select_option("360")
    second.until("return host.state.account.group_speech?.[value]?.minutes === 360", group)
    first.run("await host.loadAccount({verifyOnly:true})")
    assert first.run("return host.groups().speech(value).minutes === 360", group)
    assert site.count("group") == 0
    # A second window can have an old due timer. The server checks both
    # the account choice and its effective time, before asking any speaker.
    first.expected = [*first.expected, "409 /public/v2/group/chat/stream"]
    assert first.run("""const client=host.groups().client;
        const before=await client.store.state(value);
        const response=await client.send(value,{blocks:[],trigger:"proactive"});
        const after=await client.store.state(value);
        return !response && before.records.length===after.records.length &&
          before.messages.length===after.messages.length &&
          before.groups[0].nextRoundSeq===after.groups[0].nextRoundSeq;""", group)
    assert site.count("group") == 0


def test_random_group_conversation_has_no_user_input_no_extra_director_and_no_second_spend(visitor, site):
    me = visitor()
    start_group(me, LIFU, MIYA)
    me.run("""const {client,selectedId}=host.groups();
        await client.store.updateLocal(selectedId, group => {
          group.createdAt = new Date(Date.now() - 3600000 * 10).toISOString();
          group.lastMessageAt = group.createdAt;
          group.speechMinutes = 120;
        });
        await client.refresh();
        host.go('home');
        document.activeElement.blur();
        window.checkRoom = (await import('/ui/news.js')).groupInvitation;
        const fmt = n => String((n + 24) % 24).padStart(2,'0') + ':00';
        const h = new Date().getHours();
        await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:true,start:fmt(h-1),end:fmt(h+1),timeZone:"local"}}},true);
        await checkRoom(host)""")
    assert not site.count("group")
    me.run("""await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false}}},true);
        await checkRoom(host)""")
    messages = settled(me, 2)
    assert messages[0]["role"] == "user" and not messages[0]["text"]
    assert {line["who"] for line in messages[1:]} == {LIFU, MIYA}
    assert me.run("""const chat=host.groups().client.lastState.records[0].snapshot.envelope.chat;
        return chat.trigger==='proactive' && !!chat.topic && !chat.memories""")
    me.run("await checkRoom(host)")
    assert site.count("group") == 2 and not site.count("director")
