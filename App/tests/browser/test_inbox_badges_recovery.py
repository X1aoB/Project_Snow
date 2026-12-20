"""Recovery is free to deliver a first reply, but never to replay an existing notification or voice."""
import pytest

from tests.browser.site import FENNI, LIFU, MIYA
from tests.browser.test_account import SYNC, fill_in, register
from tests.browser.test_cloud_resume import HIDE, SHOW
from tests.browser.test_device_navigation import shell
from tests.browser.test_groups import say, settled, start_group
from tests.browser.test_inbox_badges import arrive, count, enable_letters
from tests.test_private_voices import put_shelf


@pytest.mark.parametrize("mode", ["automatic", "manual", "cloud-first"])
def test_first_terminal_after_disconnection(visitor, site, mode):
    """The server commits once. The page loses only the response, not the request."""
    phone = shell(visitor)
    if mode == "cloud-first":
        pc = visitor()
        name = register(pc)
        pc.run(SYNC)
        fill_in(phone, name)
        phone.until("return host.state.cloud?.at && !host.state.cloud.working")
    phone.run("await host.openCharacter(value);deviceEvents.length=0", LIFU)
    phone.connect()
    attempts, held = [], []

    def interrupt(route):
        attempts.append(route.request.post_data_json["chat"]["request_id"])
        if len(attempts) <= (1 if mode == "automatic" else 4):
            route.fetch()
            route.abort()
        else:
            held.append(route)

    phone.page.route("**/public/v2/chat/stream", interrupt)
    phone.say("复核")
    if mode != "automatic":
        retry = phone.page.locator("[data-retry-message]").first
        retry.wait_for(timeout=23000)
        assert not phone.run("return deviceEvents.some(e=>e.type==='message')")
        if mode == "cloud-first":
            # The peer already has a confirmed row with this exact request and reply ID.
            phone.run("host.go('home')")
            pc.run("""const [id,requestId]=value, thread=await host.dbGetThread(id);
              thread.messages.push(host.normalizeMessage({characterId:id,role:'assistant',requestId,
                id:'reply:'+requestId,conversationSegmentId:thread.conversationSegmentId,
                createdAt:Date.now(),status:'sent',contentBlocks:[{type:'message',text:'我听见了：复核'}]}));
              thread.messageCount++;await host.dbPutThread(thread)""", [LIFU, attempts[0]])
            pc.run(SYNC)
            phone.run(SYNC)
            assert count(phone, LIFU) == [1, 1, 1]
            phone.run("await host.openCharacter(value)", LIFU)
            assert count(phone, LIFU) == [0, 0, 0]
        retry.click()
    for _ in range(180):
        if held:
            break
        phone.page.wait_for_timeout(50)
    assert len(held) == 1 and held[0].request.headers.get("x-snow-recovery-only") == "1"
    phone.run("host.go('home')")
    held[0].continue_()
    phone.until("""return !host.busy() && (await host.messagesOf(value))
        .some(m=>m.role==='assistant' && m.status==='sent')""", LIFU)
    assert len(set(attempts)) == site.count("chat") == 1
    assert phone.run("return host.state.threads.get(value).messages.filter(m=>m.role==='assistant').length", LIFU) == 1
    assert phone.run("return (await host.messagesOf(value)).filter(m=>m.role==='assistant').length", LIFU) == 1
    expected = [0, 0, 0] if mode == "cloud-first" else [1, 1, 1]
    assert count(phone, LIFU) == expected
    phone.run("await host.dbPutThread(await host.dbGetThread(value));await host.reloadHistory()", LIFU)
    if mode == "cloud-first":
        phone.run(SYNC)
    assert count(phone, LIFU) == expected
    assert phone.run("return deviceEvents.filter(e=>e.type==='message').map(e=>[e.reading,e.bubbles])") == [[False, 1]]


def test_group_recovery_notifies_only_appended_utterances(visitor, site):
    me = shell(visitor)
    start_group(me, LIFU, MIYA)
    held = []

    def interrupt(route):
        if not held:
            held.append(None)
            route.fetch()
            route.abort()
        else:
            held.append(route)

    me.page.route("**/public/v2/group/chat/stream", interrupt)
    say(me, "合成群核账")
    recover = me.page.get_by_role("button", name="看看结果").first
    for _ in range(160):
        if len(held) > 1:
            break
        if recover.is_visible():
            recover.click()
        me.page.wait_for_timeout(60)
    assert len(held) == 2
    me.run("host.go('home')")
    held[-1].continue_()
    n = sum(m["role"] == "character" for m in settled(me, 1))
    assert site.count("group") == n
    me.until("return host.groups().rows()[0].unread===value", n)
    assert me.run("return deviceEvents.map(e=>[e.reading,e.bubbles])") == [[False, 1]] * n


def test_voice_note_counts_do_not_depend_on_renderer_startup(visitor, site):
    me = visitor()
    name = register(me) + "@example.test"
    me.run(SYNC)
    store = site.app.state.account_gate.accounts
    store.appoint(name)
    with store._begin() as db:
        uid = store._identity(db, "email", name)["account_id"]
    put_shelf(store, uid, LIFU, FENNI)
    me.run("await host.loadAccount()")
    me.until("return !!window.projectSnowVoice")
    result = me.run("""const blocks=[{type:'message',text:'甲'},{type:'message',text:'乙'}];
        const a=host.normalizeMessage({characterId:value,role:'assistant',replyAs:'voice',contentBlocks:blocks});
        const b={role:'character',characterId:value,channel:'text',replyAs:'voice',
            contentBlocks:[blocks[0],{type:'sticker',asset_id:'example_01'}]};
        const voice=window.projectSnowVoice;
        const warm=[a,b].map(row=>[host.inboxBubbles(row),voice.note(row).includes('voice-note-wrap')]);
        delete window.projectSnowVoice;
        try {return [warm,[a,b].map(host.inboxBubbles)]} finally {window.projectSnowVoice=voice;}""", LIFU)
    assert result == [[[1, True], [1, True]], [1, 1]]
    assert not site.spent


def test_notification_click_is_bound_to_original_session(visitor):
    me = visitor()
    register(me)
    me.run(SYNC)
    enable_letters(me)
    me.run("""window.notices=[];window.Notification=class {
        static permission='granted';
        constructor(){notices.push(this)}
        close(){this.closed=true}
    };
    await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false},notify:true}},true);
    const read=Response.prototype.json;
    Response.prototype.json=async function(...args){
        const result=await read.apply(this,args);
        if(this.url.endsWith('/letters')){Response.prototype.json=read;""" + HIDE + """}
        return result;
    };""")
    arrive(me, LIFU)
    me.run(SHOW)
    assert me.run("""const actual=host.state.account, open=host.openCharacter;
      let clicks=0;
      try {
        host.openCharacter=()=>clicks++;
        host.state.account={...actual,session_id:'synthetic-other'};
        notices[0].onclick();
        return notices.length===1 && notices[0].closed && !clicks && location.hash!=='#chat';
      } finally {host.state.account=actual;host.openCharacter=open;}""")
