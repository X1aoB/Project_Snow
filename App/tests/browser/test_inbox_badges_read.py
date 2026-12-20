"""Only an acknowledged, current, foreground read may clear an Android room."""
from itertools import count

from tests.browser.site import LIFU, MIYA
from tests.browser.test_account import fill_in
from tests.browser.test_groups import say, settled, start_group
from tests.browser.test_inbox_badges import arrive, enable_letters
from tests.browser.test_phone_lifecycle import PHONE, app, phone_visitor as phone_visitor


NAMES = count(1)
BRIDGE = PHONE + """
window.reads=[];
addEventListener("snow:device-event", ({detail})=>{if(detail.type==="read") reads.push(detail)});
"""


def signed_in(visitor):
    me = app(visitor, bridge=BRIDGE, letters=True)
    me.scene_settled()
    fill_in(me, "markmessage" + str(next(NAMES)), new=True, sync=False)
    me.until("return host.state.account?.signed_in && !host.state.changingAccount && !host.state.account.records.enabled")
    me.scene_settled()
    enable_letters(me)
    return me


def manually_read(me, actor):
    me.run("host.go('list')")
    me.page.locator(f'#character-list [data-character="{actor}"]').dispatch_event("contextmenu")
    me.page.get_by_role("menuitem", name="标为已读").click()


def test_mark_read_and_enter_chat_clear_only_persisted_rooms(visitor):
    me = signed_in(visitor)
    arrive(me, LIFU)
    arrive(me, MIYA)
    me.run("""window.written=false;
        const put=IDBObjectStore.prototype.put;
        IDBObjectStore.prototype.put=function(row,...args){
          if(this.name==='app_state' && row.key==='ui_preferences' && !row.unread?.[value]){
            this.transaction.addEventListener('complete',()=>written=true);
          }
          return put.call(this,row,...args);
        };
        addEventListener('snow:device-event',({detail:d})=>{
          if(d.type==='read' && !written) window.tooEarly=true;
        });""", LIFU)
    manually_read(me, LIFU)
    me.until("return window.written")
    assert me.run("return reads") == [{"type": "read", "kind": "thread", "room": LIFU}]
    assert me.run("return !window.tooEarly && !host.unread(value[0]) && host.unread(value[1])===3", [LIFU, MIYA])
    me.run("await host.openCharacter(value)", MIYA)
    me.until("return reads.length===2")
    assert me.run("return reads.at(-1)") == {"type": "read", "kind": "thread", "room": MIYA}
    me.run("dispatchEvent(new Event('focus')); SnowPhone.resume(); await host.reloadHistory()")
    assert me.run("return reads.length===2 && !host.unread(value)", MIYA)


def test_uncommitted_read_and_message_queued_after_render_do_not_dismiss(visitor):
    me = signed_in(visitor)
    arrive(me, LIFU)
    me.run("""const put=IDBObjectStore.prototype.put;
        IDBObjectStore.prototype.put=function(row,...args){
          if(this.name==='app_state' && row.key==='ui_preferences' && !row.unread?.[value]){
            IDBObjectStore.prototype.put=put;
            this.transaction.abort();
            window.failedRead=true;
            return;
          }
          return put.call(this,row,...args);
        }""", LIFU)
    manually_read(me, LIFU)
    me.until("return window.failedRead && host.unread(value)===3", LIFU)
    assert me.run("return !reads.length && (await host.storeGet('app_state','ui_preferences')).unread[value]===3", LIFU)
    # A delta is queued first but not yet painted when the analyst marks the
    # three visible bubbles. Only that displayed count may be acknowledged.
    me.run("""const app=[], msg={id:crypto.randomUUID(),role:'assistant',source:'chat',communicationChannel:'text',
          status:'sent',characterId:value,contentBlocks:[{type:'message',text:'合成'}]};
        window.delta=host.persistUnread(value,()=>[msg],app,async()=>{
           await new Promise(resolve=>window.resumeDelta=resolve);
           await host.saveFeatureState('ui_preferences',app[0]);
        }).then(()=>host.notifyMessage(msg,false))""", LIFU)
    me.until("return !!window.resumeDelta")
    manually_read(me, LIFU)
    me.run("resumeDelta(); await delta")
    me.until("return (await host.storeGet('app_state','ui_preferences')).unread[value]===1", LIFU)
    assert me.run("return host.unread(value)===1 && !reads.length", LIFU)
    manually_read(me, LIFU)
    me.until("return reads.length===1")
    assert me.run("return !host.unread(value)", LIFU)


def test_group_only_marks_visible_ids_even_if_sync_appends_earlier_messages(visitor):
    me = signed_in(visitor)
    start_group(me, LIFU, MIYA)
    say(me, "合成轮次甲")
    first = sum(m["role"] == "character" for m in settled(me, 1))
    if first < 2:
        say(me, "合成轮次乙")
        settled(me, 2)
    me.until("""const s=await host.groups().client.store.state();
        return s.groups[0].lastReadSeq===s.groups[0].nextSeq-1""")
    room = me.run("""const client=host.groups().client, store=client.store;
        const {groups,messages}=await store.state();
        const [a,b]=messages.filter(m=>m.role==='character').map(m=>m.id);
        const id=groups[0].groupId;
        host.go('home'); reads.length=0;
        window.pair=[a,b];
        const carry=ids=>store.updateLocal(id,g=>{g.drafts={...g.drafts,unreadCarry:ids}});
        await carry([a]); await client.refresh();
        const mark=store.markRead.bind(store);
        store.markRead=async (room,seq,seen)=>{
          store.markRead=mark;
          await carry([a,b]);
          return mark(room,seq,seen);
        };
        return id""")
    me.run("await host.openGroup(value)", room)
    me.until("""const g=(await host.groups().client.store.state()).groups[0];
        return g.drafts.unreadCarry?.length===1 && g.drafts.unreadCarry[0]===pair[1]""")
    assert me.run("return !reads.length && host.groups().rows()[0].unread===1")
    me.run("host.go('home'); await host.groups().client.refresh()")
    assert me.run("return host.groups().rows()[0].unread===1")
    me.run("""const {store}=host.groups().client;
        const write=store.markRead;
        store.markRead=async()=>{throw Error('history_busy')};
        await host.openGroup(value);
        host.go('home'); store.markRead=write""", room)
    assert me.run("return !reads.length && host.groups().rows()[0].unread===1")
    me.run("await host.openGroup(value)", room)
    me.until("return reads.length===1")
    assert me.run("return reads") == [{"type": "read", "kind": "group", "room": room}]
    assert me.run("""const {store}=host.groups().client, g=(await store.state()).groups[0];
        if(g.drafts?.unreadCarry) return false;
        await store.updateLocal(g.groupId,x=>{x.drafts={...x.drafts,unreadCarry:pair}});
        const seen=await store.markRead(g.groupId,g.lastReadSeq);
        return !seen.drafts?.unreadCarry && reads.length===1""")


def test_only_confirmed_thread_group_and_full_clears_dismiss_their_own_scope(visitor):
    me = signed_in(visitor)
    arrive(me, LIFU)
    arrive(me, MIYA)
    me.run("void host.deleteCharacterHistory(value)", LIFU)
    confirm = me.page.locator("dialog[open]")
    confirm.get_by_role("button", name="取消", exact=True).click()
    assert me.run("return !reads.length && host.unread(value)===3", LIFU)
    me.run("void host.deleteCharacterHistory(value)", LIFU)
    confirm.get_by_role("button", name="清空", exact=True).click()
    me.until("return reads.length===1")
    assert me.run("return reads") == [{"type": "read", "kind": "thread", "room": LIFU}]
    assert me.run("return host.unread(value)===3", MIYA)
    start_group(me, LIFU, MIYA)
    room = me.run("host.go('list'); return host.groups().rows()[0].id")
    me.page.locator(f'#character-list [data-group="{room}"]').dispatch_event("contextmenu")
    me.page.get_by_role("menuitem", name="解散这个群").click()
    confirm.get_by_role("button", name="解散", exact=True).click()
    me.until("return reads.length===2 && !host.groups().rows().length")
    assert me.run("return reads.at(-1)") == {"type": "read", "kind": "group", "room": room}
    me.run("await host.clearAllHistory()")
    assert me.run("return reads.slice(2)") == [{"type": "read", "kind": "all"}]


def test_guest_worker_and_switched_session_cannot_clear_a_login_notification(visitor):
    me = app(visitor, bridge=BRIDGE, letters=True)
    me.scene_settled()
    enable_letters(me)
    arrive(me, LIFU)
    manually_read(me, LIFU)
    me.until("return !(await host.storeGet('app_state','ui_preferences')).unread[value]", LIFU)
    assert me.run("return !reads.length")
    signed = signed_in(visitor)
    assert signed.run("""const s=host.state, account=s.account;
        const stale=host.readReceipt('thread',value);
        if (!stale) return false;
        s.account={...account,session_id:'other-session'};
        stale(); s.account=account;
        SnowPhone.letterWorker=true;
        const worker=host.readReceipt('thread',value);
        delete SnowPhone.letterWorker;
        SnowPhone.pause();
        const paused=host.readReceipt('thread',value);
        SnowPhone.resume();
        dispatchEvent(new Event('blur'));
        const background=host.readReceipt('thread',value);
        dispatchEvent(new Event('focus'));
        return !worker && !paused && !background && !reads.length""", LIFU)


def test_colliding_cloud_sequence_before_and_after_the_group_write_stays_unread(visitor):
    me = signed_in(visitor)
    start_group(me, LIFU, MIYA)
    say(me, "合成接收")
    settled(me, 1)
    me.until("""const s=await host.groups().client.store.state();
        return s.groups[0].lastReadSeq===s.groups[0].nextSeq-1""")
    # Two other devices each used the same original sequence numbers. Their
    # older rounds sort before the local one and need independent read receipts.
    me.run("""host.go('home'); reads.length=0;
        const client=host.groups().client, store=client.store, initial=await store.state();
        const id=initial.groups[0].groupId, local=initial.messages.find(m=>m.role==='character');
        const original=store.markRead.bind(store);
        const inject=async n=>{
          const requestId=crypto.randomUUID(), createdAt=new Date(Date.now()-n*60000).toISOString();
          const remote=initial.messages.map(m=>({...m,id:crypto.randomUUID(),requestId,createdAt}));
          const result=await store.applyCloud(id,{messages:remote,incoming:new Set(remote.map(m=>m.id))});
          if(!result.arrivals.length || !remote.some(m=>m.seq===local.seq)) throw Error('missing collision');
          return result.arrivals;
        };
        const first=await inject(1);
        await client.refresh();
        window.collision=async n=>{
          let arrived;
          store.markRead=async (room,seq,seen)=>{
            store.markRead=original;
            if(n===2) arrived=await inject(n);
            const saved=await original(room,seq,seen);
            host.go('home');
            if(n===3) {
              arrived=await inject(n);
              for(const m of arrived)host.notifyMessage({groupId:id,characterId:m.characterId,messageId:m.id,bubbles:1},true);
            }
            return saved;
          };
          await host.openGroup(id);
          await client.refresh();
          const row=(await store.state()).groups[0];
          const carry=new Set(row.drafts?.unreadCarry);
          return !reads.length && carry.size===arrived.length && arrived.every(m=>carry.has(m.id)) &&
            host.groups().rows()[0].unread>0;
        }""")
    assert me.run("return await collision(2)")
    assert me.run("return await collision(3)")
    me.run("await host.openGroup(host.groups().rows()[0].id)")
    me.until("return reads.length===1 && !host.groups().rows()[0].unread")
