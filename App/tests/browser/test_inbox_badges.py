"""Synthetic results, real page events, local account service and IndexedDB."""
from tests.browser.site import LIFU, MIYA
from tests.browser.test_account import SYNC, fill_in, register, talk
from tests.browser.test_cloud_resume import HIDE, SHOW
from tests.browser.test_device_navigation import shell
from tests.browser.test_groups import say, settled, start_group
from tests.browser.test_phone_lifecycle import PHONE, app


def enable_letters(me):
    me.connect()
    me.until("return host.configured() && !host.busy()")
    me.run("""await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false}}}, true);
        const {proactive} = await host.features();
        await proactive.enable({acceptedCostNotice:true, duration:'tab'})""")

    def letter(route):
        info = route.request.post_data_json
        route.fulfill(json={"request_id": info["request_id"], "character_id": info["character_id"],
                            "status": "completed", "source": "letter", "message_id": "letter:" + info["request_id"],
                            "content_blocks": [{"type": "message", "text": part}
                                               for part in ("合成信件甲", "合成信件乙", "合成信件丙")]})
    me.page.route("**/public/v2/letters", letter)


def arrive(me, person):
    assert me.run("return (await (await host.features()).proactive.letter(value)).ok", person)


def count(me, person):
    return me.run("""const badge = document.querySelector('#character-list [data-character="'+value+'"] .badge');
        return [host.unread(value), Number(badge?.textContent || 0),
            Number(document.querySelector('.tab-dot:not([hidden])')?.textContent || 0)]""", person)


def test_split_letters_accumulate_atomically_and_read_by_room(visitor):
    me = shell(visitor)
    enable_letters(me)
    arrive(me, LIFU)
    assert count(me, LIFU) == [3, 3, 3]
    arrive(me, LIFU)
    arrive(me, MIYA)
    assert count(me, LIFU) == [6, 6, 9]
    assert count(me, MIYA) == [3, 3, 9]
    assert me.run("return deviceEvents.map(e=>[e.type,e.reading,e.bubbles])") == [["message", False, 3]] * 3
    assert me.run("return (await host.messagesOf(value)).map(m=>m.bubbles)", LIFU) == [3, 3]
    assert me.run("return !(await host.exportHistory()).appState.some(s=>'unread' in s)")
    me.page.reload()
    me.scene_settled()
    assert count(me, LIFU) == [6, 6, 9]
    assert me.run("return (await host.messagesOf(value)).map(m=>m.bubbles)", LIFU) == [3, 3]
    assert not me.run("return deviceEvents.length")
    me.run("await host.openCharacter(value)", LIFU)
    assert count(me, LIFU) == [0, 0, 3]
    assert me.page.locator("#timeline .assistant .content-message").count() == 6
    me.run("host.go('list');await host.openCharacter(value)", MIYA)
    assert count(me, MIYA) == [0, 0, 0]
    me.run("host.go('home'); await host.reloadHistory()")
    assert count(me, MIYA) == [0, 0, 0]


def test_regular_reply_when_hidden_counts_final_bubbles_then_clears(visitor, site):
    me = shell(visitor)
    me.run("await host.openCharacter(value)", LIFU)
    me.connect()
    original = site.reply
    site.reply = lambda _: "第一段\n\n第二段\n\n第三段"
    site.hold.clear()
    try:
        me.say("合成问题")
        me.until("return host.busy()")
        me.run(HIDE)
        site.hold.set()
        me.until("return !host.busy() && deviceEvents.length")
        assert count(me, LIFU) == [3, 3, 3]
        assert me.run("return deviceEvents.map(e=>[e.reading,e.bubbles])") == [[False, 3]]
        me.run(SHOW)
        me.until("return !host.unread(value)", LIFU)
        assert count(me, LIFU) == [0, 0, 0]
        assert me.page.locator("#timeline .assistant .content-message").count() == 3
        me.run("host.go('home'); await host.dbPutThread(await host.dbGetThread(value))", LIFU)
        assert count(me, LIFU) == [0, 0, 0]
        assert me.run("return deviceEvents.length") == 1
    finally:
        site.hold.set()
        site.reply = original


def test_cloud_backfill_is_quiet_and_new_messages_count_once(visitor):
    pc, phone = visitor(), shell(visitor)
    name = register(pc)
    talk(pc, LIFU, "旧合成记录")
    pc.run(SYNC)
    fill_in(phone, name)
    phone.until("return host.state.cloud?.at && !host.state.cloud.working")
    assert count(phone, LIFU) == [0, 0, 0]
    phone.run("host.go('home'); deviceEvents.length=0")
    talk(pc, LIFU, "新合成记录")
    pc.run(SYNC)
    phone.run(SYNC)
    assert count(phone, LIFU) == [1, 1, 1]
    phone.run(SYNC)
    assert count(phone, LIFU) == [1, 1, 1]
    assert phone.run("return deviceEvents.map(e=>[e.type,e.bubbles])") == [["message", 1]]
    assert phone.run("return (await host.messagesOf(value)).map(m=>m.bubbles??0)", LIFU) == [0, 1, 0, 1]
    phone.page.reload()
    phone.scene_settled()
    assert count(phone, LIFU) == [1, 1, 1]
    assert not phone.run("return deviceEvents.some(e=>e.type==='message')")
    pc.run("await host.clearAllHistory()")
    pc.run(SYNC)
    phone.run(SYNC)
    assert count(phone, LIFU) == [0, 0, 0]


def test_app_blur_pause_and_cold_worker_never_read_the_room(visitor):
    bridge = PHONE + """
    window.notices = [];
    const commits = new WeakMap(), saved = new Set(), put = IDBObjectStore.prototype.put;
    IDBObjectStore.prototype.put = function(row,...rest) {
      const tx = this.transaction;
      if (this.name === 'app_state' && row.key === 'ui_preferences') commits.set(tx, row.unread);
      if (this.name === 'messages' && row.role === 'assistant' && row.status === 'sent')
        tx.addEventListener('complete', () => {if (commits.get(tx)?.[row.characterId]) saved.add(row.id);});
      return put.call(this,row,...rest);
    };
    addEventListener('snow:device-event', e => {
      const m = e.detail;
      if (m.type === 'message') notices.push([m.reading, m.bubbles, saved.has(m.id)]);
    });
    """
    me = app(visitor, bridge=bridge)
    try:
        me.scene_settled()
        enable_letters(me)
        me.run("await host.openCharacter(value)", LIFU)
        me.run("dispatchEvent(new Event('blur'))")
        arrive(me, LIFU)
        assert count(me, LIFU) == [3] * 3
        me.run("SnowPhone.pause(); dispatchEvent(new Event('focus'))")
        me.run(HIDE + SHOW)
        assert count(me, LIFU) == [3] * 3
        me.run("SnowPhone.resume()")
        me.until("return !host.unread(value)", LIFU)
        # Authorize in the foreground. Pause after dispatch, before the response is consumed.
        me.run("""const original=Response.prototype.json;
          Response.prototype.json=async function(...args){const result=await original.apply(this,args);
            if(this.url.endsWith('/letters')){Response.prototype.json=original; SnowPhone.pause();}
            return result;
          }""")
        arrive(me, LIFU)
        assert count(me, LIFU) == [3] * 3
        me.run("SnowPhone.letterWorker=true;SnowPhone.resume();dispatchEvent(new Event('focus'))")
        arrive(me, LIFU)
        assert count(me, LIFU) == [6] * 3
        assert me.run("return notices") == [[False, 3, True]] * 3
        me.run("delete SnowPhone.letterWorker;dispatchEvent(new Event('focus'))")
        me.until("return !host.unread(value)", LIFU)
        assert count(me, LIFU) == [0] * 3
    finally:
        me.page.unroute_all(behavior="wait")


def test_group_cloud_and_local_draft_do_not_replay_old_utterances(visitor):
    def sync_idle(device):
        # The last group transaction commits before its network writer is released.
        # The shared SYNC helper discards a refused sync. Require an actual acknowledgement here.
        device.until("return !host.busy() && !host.state.cloud?.working")
        assert device.run("const {syncNow} = await import('/ui/cloud.js'); return await syncNow(host)")

    pc, phone = visitor(), shell(visitor)
    name = register(pc)
    start_group(pc, LIFU, MIYA)
    say(pc, "较早的一轮")
    first = sum(m["role"] == "character" for m in settled(pc, 1))
    sync_idle(pc)
    fill_in(phone, name)
    phone.until("return host.state.cloud?.at && !host.state.cloud.working")
    room = phone.run("return host.groups().rows()[0].id")
    phone.run("""host.go('home');deviceEvents.length=0;
        await host.groups().client.store.saveDraft(value,'text',{text:'留在这台设备'})""", room)
    say(pc, "新的一轮")
    expected = sum(m["role"] == "character" for m in settled(pc, first + 1)) - first
    sync_idle(pc)
    sync_idle(phone)
    number = phone.run("return host.groups().rows()[0].unread")
    assert number == expected > 0, phone.run("""const s=await host.groups().client.store.state();
        return [s.messages.length,s.groups[0].lastReadSeq,s.groups[0].nextSeq,
          s.messages.map(m=>[m.role,m.channel,m.status]),deviceEvents.length]""")
    assert phone.run("return deviceEvents.map(e=>[e.kind,e.bubbles,e.reading])") == [["group", 1, False]] * number
    assert count(phone, LIFU) == [0, 0, number]
    sync_idle(phone)
    assert phone.run("return deviceEvents.length") == number
    assert phone.run("""const g=(await host.groups().client.store.state()).groups[0];
        return g.drafts.text.text === '留在这台设备' && host.groups().rows()[0].unread === value""", number)
    phone.run("await host.openGroup(value)", room)
    phone.until("return host.groups().rows()[0].unread===0")
    assert count(phone, LIFU) == [0, 0, 0]


def test_browser_opt_in_generic_notification_once_per_confirmed_arrival(visitor):
    me = visitor(phone=True)
    me.scene_settled()
    enable_letters(me)
    me.run("""window.notes=[]; window.Notification=class {
        static permission='default';
        constructor(title,opts){notes.push([title,opts.body,opts.tag]);}
    };
    await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false},notify:true}},true);
    window.hideOnDelivery=()=>{
        const original=Response.prototype.json;
        Response.prototype.json=async function(...args){
          const result=await original.apply(this,args);
          if(this.url.endsWith('/letters')){Response.prototype.json=original;""" + HIDE + """}
          return result;
        };
    };
    hideOnDelivery()""")
    arrive(me, LIFU)
    assert me.run("return notes.length") == 0
    me.run(SHOW + "Notification.permission='granted'")
    for who in (LIFU, LIFU, MIYA):
        me.run("hideOnDelivery()")
        arrive(me, who)
        me.run("await host.dbPutThread(await host.dbGetThread(value))", who)
        me.run(SHOW)
    assert me.run("""return notes.length===3 && notes[0][2]===notes[1][2] && notes[0][2]!==notes[2][2]
        && notes.every(([title,body,tag])=>title==='小吉终端' && body==='你有新消息，点击查看。'
          && !tag.includes(value) && /^[0-9a-f-]{36}$/.test(tag))""", LIFU)
    assert count(me, LIFU) == [9, 9, 12]


def test_recent_backup_never_becomes_a_new_message_on_either_device(visitor):
    pc, phone = visitor(), shell(visitor)
    name = register(pc)
    pc.run(SYNC)
    fill_in(phone, name)
    phone.until("return host.state.cloud?.at && !host.state.cloud.working")
    phone.run("host.go('home');deviceEvents.length=0")
    # A backup can be newer than the other device's latest sync. Older files may also carry badges.
    pc.run("""const r=crypto.randomUUID(), id=value;
        await host.importHistory({schema:'project-snow-history-1',databaseVersion:4,
            threads:[{characterId:id,messageCount:1}],appState:[{key:'ui_preferences',unread:{[id]:9}}],
            messages:[{id:'reply:'+r,characterId:id,role:'assistant',source:'chat',requestId:r,status:'sent',
                createdAt:Date.now(),contentBlocks:[{type:'message',text:'合成导入'}]}]})""", LIFU)
    assert count(pc, LIFU) == [0, 0, 0]
    pc.run(SYNC)
    phone.run(SYNC)
    assert phone.run("""const rows=await host.messagesOf(value);
        return rows.length===1 && rows[0].imported===true && rows[0].source==='chat'""", LIFU)
    assert count(phone, LIFU) == [0, 0, 0]
    assert not phone.run("return deviceEvents.some(e=>e.type==='message')")


def test_legacy_counts_and_untrusted_counts_do_not_invent_new_activity(visitor):
    me = shell(visitor)
    me.run("""await host.saveUiPreferences({unread:{[value]:101}}, true); await host.reloadHistory()""", LIFU)
    assert me.run("return host.unread(value)", LIFU) == 101
    assert me.page.locator(".tab-dot").inner_text() == "99+"
    assert me.page.locator(".tab-dot").evaluate("n=>n.parentElement.getAttribute('aria-description')") == "101 条未读"
    result = me.run("""const one={role:'assistant',status:'sent',source:'chat',communicationChannel:'text',
            bubbles:8,contentBlocks:[{type:'message',text:'合成'}]};
        const invalid = [{role:'user'},{source:'activity'},{source:'presence_arrival'},{source:'imported'},
            {status:'pending'},{partial:true},{status:'failed'},{communicationChannel:'in_person'},
            {contentBlocks:[]},{contentBlocks:[{type:'action',text:'合成动作'}]}];
        const long={...one,contentBlocks:Array(9).fill(one.contentBlocks[0])};
        host.notifyMessage({...long,id:'synthetic-reply',characterId:value},false);
        return [host.inboxBubbles(one),host.inboxBubbles(long),...invalid.map(m=>host.inboxBubbles({...one,...m})),
            ...[0,-1,1.2,9,'2',undefined].map(bubbles=>Number('bubbles' in host.normalizeMessage({...one,bubbles})))];""", LIFU)
    assert result == [1, 9] + [0] * 16
    assert me.run("return deviceEvents.length===1 && !('bubbles' in deviceEvents[0])")
    me.run("await host.openCharacter(value)", LIFU)
    assert count(me, LIFU) == [0, 0, 0]
