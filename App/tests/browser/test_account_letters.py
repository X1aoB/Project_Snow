"""Account delivery, including a phone without a cloud-history subscription."""
import time
from itertools import count
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from tests.browser.site import KEY, LIFU, MIYA
from tests.browser.test_account import fill_in
from tests.browser.test_phone_letter_access import settings
from tests.browser.test_phone_letter_worker import BRIDGE
from tests.browser.test_phone_lifecycle import app
from tests.browser.test_phone_lifecycle import phone_visitor as phone_visitor

NAMES = count(1)


def recipient(visitor):
    me = visitor(phone=True)
    me.scene_settled()

    def offer(route):
        response = route.fetch()
        data = response.json()
        data["proactive_messages"]["letters"]["background"] = {
            "enabled": True, "notice_version": "background-letter-cost-1", "inbox": True,
        }
        route.fulfill(response=response, json=data)

    me.page.route("**/public/v1/config", offer)
    me.page.reload()
    me.scene_settled()
    fill_in(me, "letterdevice" + str(next(NAMES)), new=True, sync=False)
    me.until("""return host.state.account?.signed_in && !host.state.changingAccount &&
        !host.state.staleProactiveWorld && !host.state.account.records.enabled && !!host.background""")
    me.scene_settled()
    return me


def item(seq, person=LIFU):
    request = str(uuid4())
    return {"seq": seq, "request_id": request, "message_id": "proactive:" + request,
            "created_ms": int(time.time() * 1000) - 1000 + seq, "character_id": person,
            "status": "completed", "model_called": True, "source": "letter",
            "event_id": str(uuid4()), "usage": {"provider_calls": 1, "total_tokens": 4},
            "content_blocks": [{"type": "message", "text": "来信" + str(seq)}]}


def test_no_cloud_sync_restarts_at_durable_cursor_deduplicates_and_keeps_clear_local(visitor, site):
    me = recipient(visitor)
    first, second, third = item(2), item(4, MIYA), item(6)
    attempts, deleted = [], []
    watermark = 5
    items = [first, second]

    def inbox(route):
        assert route.request.headers.get("x-snow-record-session")
        if route.request.method != "GET":
            deleted.append(True)
            route.fulfill(json={"removed": 1, "through": 5})
            return
        after = int(parse_qs(urlsplit(route.request.url).query)["after"][0])
        attempts.append(after)
        newer = [entry for entry in items if entry["seq"] > after]
        route.fulfill(json={"items": newer[:1], "more": len(newer) > 1, "high_watermark": watermark})

    me.page.route("**/public/v2/letters/inbox**", inbox)
    assert me.run("return await host.background.pull(true)")
    assert attempts[-2:] == [0, 2]
    assert [entry["text"] for entry in me.messages(LIFU)] == ["来信2"]
    assert [entry["text"] for entry in me.messages(MIYA)] == ["来信4"]
    assert me.run("return host.unread(value)", LIFU) == 1
    me.run("""await host.saveFeatureState('account_letter_cursor_v1', {after:0});
        await Promise.all([host.background.pull(true),host.background.pull(true)]);""")
    assert len(me.messages(LIFU)) == 1 and me.run("return host.unread(value)", LIFU) == 1
    me.run("await host.clearAllHistory()")
    me.page.reload()
    me.scene_settled()
    assert me.run("return await host.background.pull(true)")
    assert attempts[-1] == 5 and not deleted and not me.messages(LIFU)
    watermark = 6
    items.append(third)
    assert me.run("return await host.background.pull(true)")
    assert [entry["text"] for entry in me.messages(LIFU)] == ["来信6"]
    assert not me.messages(MIYA)
    assert not site.spent


def test_delivery_fails_closed_on_bad_page_or_account_handover(visitor, site):
    me = recipient(visitor)
    receipt = item(3)
    assert me.run("""const {background:mail}=host, old=host.v2;
        const original=host.state.account;
        host.v2=async()=>({items:[{...value,message_id:'wrong'}],more:false,high_watermark:3});
        if(await mail.pull(true))return false;
        host.v2=async()=>{ host.state.account={...original,session_id:'another-test-session'};
          return {items:[value],more:false,high_watermark:3}; };
        try { return !(await mail.pull(true)) &&
              !(await host.storeGet('app_state','account_letter_cursor_v1')); }
        finally {host.state.account=original;host.v2=old;}""", receipt)
    assert not me.messages(LIFU) and not site.spent


def test_one_explicit_consent_after_a_lost_response_and_real_revocation(visitor, site):
    me = recipient(visitor)
    me.run("void host.openConnect()")
    box = me.page.locator("dialog.connect[open]")
    assert box.get_by_label("加密存到我的账号").is_checked()
    box.get_by_label("API Key", exact=True).fill(KEY)
    box.get_by_role("button", name="接通", exact=True).click()
    box.wait_for(state="detached")
    me.until("""return host.state.account.line?.credential===host.state.credential && host.configured()""")
    me.run("""const original=host.v2;const {state}=host;
      const test=window.mail={active:false,up:false,lost:false,approved:0,stopped:0,checks:0};
      host.v2=async (path, options={})=>{
        if (!path.startsWith('/letters/background'))return original(path,options);
        const h=options.headers;
        if (h['X-Snow-Phone-Letters']!=='1'||h['X-Snow-Record-Session']!==state.account.session_id)
          throw Error('no session');
        if (test.lost) throw Error('offline');
        if(path.endsWith('/revoke')){
          test.active=false;test.stopped++;return {enabled:false,worker_available:test.up};
        }
        if(!h['X-Snow-Time-Zone'])throw Error('no clock');
        if(options.method==='POST'){
          const data=JSON.parse(options.body);
          if(!data.accepted_cost_notice||data.notice_version!=='background-letter-cost-1'||
            data.nonce!=='check'+test.checks||data.provider!==state.provider||
            data.model!==state.model||data.credential!==state.credential||'duration' in data)
            throw Error('incomplete confirmation');
          test.approved++;test.active=true;throw Error('disconnected');
        }
        test.checks++;
        return {worker_available:test.up,...(test.active ?
          {enabled:true,expires_ms:Date.now()+86400000,model:state.model,provider:state.provider} :
          {enabled:false,nonce:'check'+test.checks})};
      };""")
    body = settings(me)
    switch = body.get_by_role("switch", name="后台主动来信", exact=True)
    body.get_by_text("后台来信服务暂不可用。", exact=False).wait_for()
    assert switch.is_disabled()
    me.run("mail.up=true")
    body.get_by_role("button", name="重新检查", exact=True).click()
    switch.click()
    dialog = me.page.locator("dialog[open]")
    dialog.get_by_text("确认一次后持续", exact=False).wait_for()
    assert "允许 2 小时" not in body.inner_text()
    dialog.get_by_role("button", name="先不开").click()
    assert not me.run("return mail.approved")
    switch.click()
    dialog.get_by_role("button", name="确认费用并开启").click()
    me.until("return mail.active && host.background.view().enabled && !host.background.view().changing")
    assert me.run("await host.background.refresh(true);return mail.approved") == 1
    assert me.run("return await host.background.reserve()")
    me.run("mail.up=false;await host.background.refresh(true);host.emit('background-clock-changed',{})")
    body.get_by_text("授权仍有效，仍可能产生费用", exact=False).wait_for()
    assert switch.is_enabled()
    # Switching off without an answer: it says so, stays on, and can be pressed again.
    flag = body.locator(".sr .flag")
    assert not flag.is_visible()
    me.run("mail.lost=true")
    switch.click()
    me.until("return host.background.view().pendingStop && !host.background.view().changing")
    assert flag.inner_text() == "关闭待同步"
    body.get_by_text("上次关闭尚未确认，线路仍可能产生费用。", exact=False).wait_for()
    assert switch.is_enabled() and switch.get_attribute("aria-checked") == "true"
    # The switch keeps its place at the right edge whether or not the check button shows.
    assert me.run("""const row=document.querySelector('.account-letter-status').closest('.sr').getBoundingClientRect();
        const box=value.getBoundingClientRect();return row.right-box.right<2 && box.top<row.bottom-row.height/3""", switch.element_handle())
    me.run("mail.lost=false")
    switch.click()
    me.until("return !mail.active && !host.background.view().enabled")
    assert me.run("return [mail.approved,mail.stopped]") == [1, 1]
    assert not me.run("return await host.background.reserve()")
    assert not flag.is_visible()
    # A revoked grant cannot be re-enabled before the worker is healthy.
    assert switch.is_disabled()
    me.run("mail.up=true")
    body.get_by_role("button", name="重新检查", exact=True).click()
    # Re-enabling in the same panel must refresh the nonce and confirm once.
    switch.click()
    dialog.get_by_role("button", name="先不开").click()
    assert me.run("return [mail.approved,mail.stopped]") == [1, 1]
    assert not site.count("chat")


def test_notification_opens_account_mail_without_cloud_and_sends_no_secrets(visitor, site):
    bridge = BRIDGE + """
    SnowPhone.accountLetters=true;
    window.accountMail=[];
    window.postedRead=[];
    SnowPhone.acknowledgeAccountLetter=(...fields)=>{postedRead.push(fields);return true};
    const postEvent=SnowNative.postMessage;
    SnowNative.postMessage=body=>{
      const {op,args}=JSON.parse(body);
      if(op==='phoneAccountLetters')accountMail.push(args);
      postEvent(body);
    };
    """
    me = app(visitor, bridge=bridge, letters=True)
    me.scene_settled()
    fill_in(me, "letterdevice" + str(next(NAMES)), new=True, sync=False)
    me.until("""return host.state.account?.signed_in && !host.state.changingAccount &&
      !host.state.account.records.enabled && host.background && !host.busy()""")
    # Restarting offline must not silently revoke the device wake-up plan.
    assert me.run("""const original=host.v2;
      await host.background.refresh(true);
      accountMail.length=0;
      try {
        host.v2=async()=>{throw Error('offline');};
        const next=await host.background.refresh(true);
        host.background.publish();
        return !next.known && !accountMail.length;
      } finally { host.v2=original; }""")
    letter = item(9)
    letter["created_ms"] = me.run("return Date.now()-50")
    assert me.run("""const original=host.v2;
      host.v2=async (path,options) => {
        if(path==='/letters/background')return {enabled:true,provider:'fixture',model:'example',
          expires_ms:Date.now()+86400000,worker_available:true};
        if(path.startsWith('/letters/inbox')) return {items:path.endsWith('=0')?[value]:[],
          more:false, high_watermark:9};
        return original(path,options);
      };
      await host.background.refresh(true);
      dispatchEvent(new CustomEvent('snow:phone-sync',{detail:{tracking:false}}));
      return accountMail.some(args=>args.enabled && args.owner===host.state.account.history_scope &&
        args.expiresAt>Date.now() && Object.keys(args).sort().join() === 'enabled,expiresAt,owner,v')
        && accountMail.every(args=>Object.keys(args).sort().join()==='enabled,expiresAt,owner,v');
      """, letter)
    # The native account inbox owns event-bound alerts. Neither catching up
    # here nor observing the same record through cloud sync is a local plan.
    assert me.run("""await host.background.pull(true);
        const row = await host.storeGet('messages', value.message_id);
        if (row?.source !== 'letter' || !host.unread(row.characterId)) return false;
        host.notifyMessage(row, false, row.createdAt);
        return !lettersProbe.messages.length && !postedRead.length;""", letter)
    me.run("""dispatchEvent(new CustomEvent('snow:open-room',
        {detail:{kind:'thread',room:value,remote:true}}))""", LIFU)
    me.page.locator("#timeline").get_by_text("来信9").wait_for()
    assert len(me.messages(LIFU)) == 1 and not site.spent
    me.until("""return postedRead.length && postedRead.every(fields=>fields.length===4 &&
        fields[0]===host.state.account.history_scope && fields[1]===host.state.account.session_id &&
        fields[2]===value.character_id && fields[3]===value.message_id && !host.unread(fields[2]))""", letter)

    # A signed native tap can open only the exact delivered receipt. There
    # is already a different message in this same room throughout the test.
    me.run("""const read=host.v2;
      window.eventsSeen=[];
      SnowPhone.acceptsRoom=(detail,owner)=>detail===window.notice &&
        owner===host.state.account.history_scope;
      host.v2=async(path,opts)=>{
        if(!path.startsWith('/notifications/events/'))return read(path,opts);
        eventsSeen.push(path);
        if(opts.method!=='GET' || opts.headers['X-Snow-Record-Session']!==host.state.account.session_id)
          throw Error('unexpected lookup');
        return {event_id:notice.eventId,kind:'thread',room:notice.room,message_id:window.target};
      };
      host.go('home');""")
    me.until("return location.hash==='#home' && !host.busy()")

    def tap(target):
        me.run("""window.notice={kind:'thread',room:value[0],remote:true,eventId:value[1]};
          window.target=value[2];
          dispatchEvent(new CustomEvent('snow:open-room',{detail:window.notice}));""",
               [LIFU, letter["event_id"], target])

    tap("proactive:" + str(uuid4()))
    me.until("return eventsSeen.length===1 && location.hash==='#list'")
    tap(letter["message_id"])
    me.page.locator("#timeline").get_by_text("来信9").wait_for()
    assert me.run("return eventsSeen") == ["/notifications/events/" + letter["event_id"] + "?message=1"] * 2
    assert len(me.messages(LIFU)) == 1 and not site.spent
