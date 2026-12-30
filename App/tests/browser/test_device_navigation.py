"""The mobile shell only needs a destination and a name. No account or chat payloads."""
from tests.browser.site import LIFU, MIYA
from tests.browser.test_account import SYNC, fill_in, register, talk
from tests.browser.test_groups import say, settled, start_group

SHELL = """
window.deviceEvents = [];
window.SnowPhone = {};
window.phonePosts = [];
window.SnowNative = {postMessage(payload) {phonePosts.push(JSON.parse(payload))}};
window.addEventListener('snow:device-ready', () => {window.deviceReady = true;});
window.addEventListener('snow:device-event', event => deviceEvents.push(event.detail));
"""
BACK = "return !dispatchEvent(new Event('snow:back', {cancelable: true}))"
OPEN = "dispatchEvent(new CustomEvent('snow:open-room', {detail:value}))"


def shell(visitor):
    me = visitor(phone=True)
    me.scene_settled()
    me.page.add_init_script(SHELL)
    me.page.reload()
    me.until("return window.deviceReady")
    me.scene_settled()
    return me


def test_phone_keeps_the_api_release_check_without_polling_the_web_worker(visitor):
    me = visitor(phone=True)
    me.scene_settled()
    me.page.add_init_script(SHELL + """
        const fetchAPI = window.fetch;
        window.versionReads = {app: 0, pwa: 0};
        window.fetch = function (input, options) {
          const path = new URL(input.url || input, location.href).pathname;
          if (path === '/pwa/version.json') versionReads.pwa++;
          if (path === '/public/v1/build-info') versionReads.app++;
          return fetchAPI.call(this, input, options);
        };
    """)
    me.page.reload()
    me.until("return window.deviceReady && document.getElementById('network-banner') && versionReads.app > 0")
    assert me.page.evaluate("versionReads.pwa") == 0


def test_back_closes_top_surface_once_and_never_walks_tabs(visitor):
    me = shell(visitor)
    me.run("host.go('page', 'me'); host.go('home'); host.go('list')")
    assert me.run(BACK)
    assert me.run("return location.hash") == "#home"
    assert not me.run(BACK)
    for detail in ("view", "me"):
        me.run("host.go('page', value)", detail)
        me.page.locator("#page-surface h1").wait_for()
        assert me.run(BACK)
        assert me.run("return location.hash") == "#home"
        assert not me.run(BACK)
    me.run("await host.openCharacter(value); host.openDrawer('info-panel')", LIFU)
    me.run("const { sheet } = await import('/ui/dom.js'); sheet({title:'详情'});")
    assert me.run(BACK)
    me.page.locator("dialog[open]").wait_for(state="detached")
    assert me.run("return !document.getElementById('info-panel').hidden")
    assert me.run(BACK)
    assert me.run("return location.hash") == "#chat"
    assert me.run(BACK)
    assert me.run("return location.hash") == "#home"
    assert not me.run(BACK)


def test_device_notices_only_for_fresh_commits_and_existing_destinations(visitor):
    me = shell(visitor)
    talk(me, LIFU, "去散步好吗")
    single, = me.run("return deviceEvents")
    assert set(single) == {"kind", "type", "id", "room", "sender", "name", "at", "reading", "bubbles"}
    assert type(single["bubbles"]) is int and single["bubbles"] == 1
    assert single["reading"] is True
    assert single["id"] == me.run("return (await host.messagesOf(value)).at(-1).id", LIFU)
    assert single["room"] == single["sender"] == LIFU and single["kind"] == "thread"
    me.run("await host.reloadHistory()")
    assert me.run("return deviceEvents") == [single]
    me.run(OPEN, {"kind": "thread", "room": MIYA})
    me.until("return location.hash === '#list'")
    me.run(OPEN, single)
    me.until("return location.hash === '#chat' && host.state.selected === value", LIFU)
    start_group(me, LIFU, MIYA)
    say(me, "散步去哪里")
    saved = settled(me, 1)
    notices = me.until("return deviceEvents.length > 1 && deviceEvents.slice(1)")
    assert len(notices) == len([row for row in saved if row["role"] == "character"])
    assert all(set(event) == set(single) and event["kind"] == "group" for event in notices)
    assert all(type(event["bubbles"]) is int and event["bubbles"] == 1 for event in notices)
    ids = me.run("return (await host.groups().client.store.state()).messages.map(m => m.id)")
    assert all(event["id"] in ids for event in notices)
    assert me.run(BACK)
    assert me.run("return location.hash") == "#home"
    assert not me.run(BACK)
    me.run(OPEN, notices[-1])
    me.until("return location.hash === '#chat' && host.groups().selectedId === value", notices[-1]["room"])
    me.page.reload()
    me.until("return window.deviceReady")
    assert me.run("return deviceEvents") == []


def test_phone_scope_cursor_are_private_and_observe_only_explicit_sync(visitor):
    me = shell(visitor)
    register(me)
    me.until("return host.state.account?.records?.enabled && host.state.cloud.at && !host.state.cloud.working")
    assert me.run("return !phonePosts.find(m => m.op === 'phoneCursor')")
    start_group(me, LIFU, MIYA)
    me.run("""const {client, selectedId} = host.groups();
        await client.store.updateLocal(selectedId, group => {group.muted = true});
        await client.refresh();
        await host.saveUiPreferences(current => ({viewPreferences: {...current.viewPreferences,
            quietHours: {enabled:true,start:'23:11',end:'07:05',timeZone:'Asia/Shanghai'}}}), true);
    """)
    pulls = []
    me.page.on("request", lambda req: pulls.append(1) if "/records?" in req.url else None)
    me.run("""window.phonePosts = [];
        dispatchEvent(new CustomEvent('snow:phone-sync',{detail:{tracking:true}}));""")
    assert me.run("""const s = phonePosts[0], p = s.args;
        return phonePosts.length === 2 && phonePosts[1].op === 'phoneCursor' && phonePosts[1].args.owner === p.owner && !!phonePosts[1].args.cursor && s.op === 'phoneScope' && s.id > 0 && s.v === 1 &&
        Object.keys(p).sort().join() === 'actors,enabled,muted,owner,quiet' &&
        p.actors.some(([id,name]) => id === value && name === '里芙') && p.muted.includes(host.groups().selectedId) &&
        p.quiet.start === '23:11' && p.quiet.timeZone === 'Asia/Shanghai' && p.enabled &&
        p.owner === host.state.account.history_scope && !JSON.stringify(deviceEvents).includes(p.owner) &&
        !JSON.stringify(s).includes(host.state.account.session_id);""", LIFU)
    assert not pulls
    assert me.run("""return !dispatchEvent(new CustomEvent('snow:phone-sync-request',
        {cancelable:true,detail:{reason:'manual'}}))""")
    me.until("return phonePosts.filter(m => m.op === 'phoneCursor').length === 2 && !host.state.cloud.working")
    assert len(pulls) == 1
    assert me.run("""const sent = phonePosts.filter(m => m.op === 'phoneCursor');
        return sent.length === 2 && sent[1].args.owner === host.state.account.history_scope && sent[0].args.owner === host.state.account.history_scope &&
            !!sent[0].args.cursor && Object.keys(sent[0].args).length === 2;""")
    me.run("""dispatchEvent(new CustomEvent('snow:phone-sync',{detail:{tracking:false}}))""")
    me.run(SYNC)
    assert me.run("return phonePosts.filter(m => m.op === 'phoneCursor').length") == 2
    me.run("host.state.cloud.paused=true;host.emit('cloud-changed',{})")
    assert me.run("return phonePosts.at(-1).args.enabled === false")
    me.run("""host.state.cloud.paused=false; phonePosts.length=0;
      dispatchEvent(new CustomEvent('snow:phone-sync',{detail:{tracking:true}}))""")
    assert me.run("return phonePosts.every(m=>m.op!=='phoneCursor')")
    me.run("delete window.SnowPhone; phonePosts.length=0;dispatchEvent(new Event('snow:phone-sync'))")
    assert me.run("return !phonePosts.length")


def test_notification_is_bound_to_original_owner_and_waits_for_dialog(visitor):
    me = shell(visitor)
    talk(me, LIFU, "稍后回你")
    me.run("""host.go("list"); window.SnowPhone.acceptsRoom = () => false;""")
    me.run(OPEN, {"kind": "thread", "room": LIFU, "remote": True})
    me.page.wait_for_timeout(320)
    assert me.run("return location.hash === '#list'")
    me.run("""window.SnowPhone.acceptsRoom = () => true;
        const { sheet } = await import('/ui/dom.js'); sheet({title:'不被打断'});""")
    me.run(OPEN, {"kind": "thread", "room": LIFU})
    me.page.wait_for_timeout(320)
    assert me.run("return location.hash === '#list' && !!document.querySelector('dialog[open]')")
    assert me.run(BACK)
    me.until("return location.hash === '#chat' && host.state.selected === value", LIFU)


def test_remote_notification_joins_existing_pull_then_opens_new_history(visitor, site):
    desktop, me = visitor(), shell(visitor)
    name = register(desktop)
    desktop.run(SYNC)
    fill_in(me, name)
    me.until("return window.deviceReady && host.state.account?.records?.enabled && !host.state.cloud.working")
    me.run(SYNC)
    talk(desktop, MIYA, "回来啦")
    desktop.run(SYNC)
    assert not me.run("return (await host.messagesOf(value)).length", MIYA)
    me.run("""host.go("list");
        window.SnowPhone.acceptsRoom = (detail, owner) => detail.remote && owner === host.state.account.history_scope;
        const native = host.v2;
        window.pulls = 0;
        host.v2 = async (path, ...rest) => {
          if (path.startsWith('/records?')) {
            ++pulls;
            await new Promise(done => {window.resumeRead = done});
          }
          return native(path, ...rest);
        };
        const cloud = await import('/ui/cloud.js');
        void cloud.syncNow(host);""")
    me.until("return !!window.resumeRead")
    me.run(OPEN, {"kind": "thread", "room": MIYA, "remote": True})
    me.page.wait_for_timeout(200)
    assert me.run("return pulls === 1 && location.hash === '#list'")
    me.run("window.resumeRead()")
    me.until("return location.hash === '#chat' && host.state.selected === value", MIYA)
    assert me.run("return (await host.messagesOf(value)).length === 2 && pulls === 1", MIYA)
    assert site.count("chat") == 1
