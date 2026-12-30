"""Real connection and settings screens. The phone bridge, accounts and providers are fixtures."""

from itertools import count
from urllib.parse import urlsplit

import pytest

from tests.browser.site import KEY, Site
from tests.browser.test_account import fill_in
from tests.browser.test_phone_letter_worker import BRIDGE
from tests.browser.test_phone_lifecycle import app, phone_visitor as phone_visitor


NAMES = count(1)


@pytest.fixture(scope="module")
def running_site(tmp_path_factory):
    with Site(tmp_path_factory.mktemp("site"), enabled_providers=("deepseek", "openai", "relay")).running() as site:
        yield site


def signed_in(visitor, *, bridge=BRIDGE):
    me = app(visitor, bridge=bridge, letters=True)
    me.scene_settled()
    fill_in(me, "choicecheck" + str(next(NAMES)), new=True, sync=False)
    me.until("""return host.state.account?.signed_in && !host.state.changingAccount &&
        !host.state.staleProactiveWorld && !host.state.account.records.enabled""")
    me.scene_settled()
    return me


def connect(me):
    me.run("void host.openConnect()")
    box = me.page.locator("dialog.connect[open]")
    box.wait_for()
    return box


def submit(box):
    box.get_by_role("button", name="接通", exact=True).click()


def settings(me, name="line"):
    me.run("host.go('page', value)", name)
    body = me.page.locator("#page-surface .pbody")
    title = {"line": "通讯线路", "chat": "聊天", "view": "显示与通知"}[name]
    body.get_by_role("heading", name=title, exact=True).wait_for()
    return body


def test_changing_storage_after_cancel_never_silently_reuses_the_old_choice(visitor):
    me = signed_in(visitor)
    calls = []
    me.page.on("request", lambda request: calls.append(urlsplit(request.url).path))
    box = connect(me)
    hosted = box.get_by_label("加密存到我的账号")
    assert hosted.is_checked() and box.get_by_label("记住 30 天").is_checked()
    key = box.get_by_label("API Key", exact=True)
    key.fill(KEY)
    manual = box.get_by_label("接通时自己选择模型")
    manual.check()
    submit(box)
    picker = me.page.locator("dialog.model-picker[open]")
    picker.get_by_role("button", name="关闭").click()
    picker.wait_for(state="detached")
    assert not key.input_value()
    manual.uncheck()
    hosted.uncheck()
    submit(box)
    me.until("return !document.querySelector('#connect-form[aria-busy=true]')")
    assert not me.run("return host.configured()")
    assert "重新填写" in box.get_by_role("alert").inner_text()
    assert sum(path.endswith("/byok/session") for path in calls) == 1
    assert not any(path.endswith(("/account/line", "/rendezvous/consent")) for path in calls)
    hosted.check()
    submit(box)
    box.wait_for(state="detached")
    assert me.run("""return host.configured() && host.state.credential.startsWith(host.constants.ACCOUNT_LINE)
        && host.state.credentialRetention === 'tab'""")
    assert sum(path.endswith("/byok/session") for path in calls) == 1
    assert not me.site.spent


@pytest.mark.parametrize("finish", ["same", "changed", "closed"])
def test_quick_connection_waits_for_the_original_login_to_finish(visitor, finish):
    me = signed_in(visitor)
    calls = []
    me.page.on("request", lambda request: calls.append(urlsplit(request.url).path))
    # Login may already have published the account while its welcome work
    # still owns accountReady. Control only that final hand-off.
    me.run("""const s=host.state;
        s.changingAccount++;
        s.accountReady=new Promise(resolve=>window.finishLogin=changed=>{
          if(changed) s.account={...s.account,session_id:'other-session'};
          s.changingAccount--; s.accountReady=null;
          resolve();
        })""")
    box = connect(me)
    box.get_by_label("API Key", exact=True).fill(KEY)
    submit(box)
    assert box.locator("form").get_attribute("aria-busy") == "true"
    assert not any(p.endswith("/byok/session") for p in calls)
    if finish == "closed":
        box.get_by_role("button", name="关闭", exact=True).click()
        box.wait_for(state="detached")
    me.run("finishLogin(value)", finish == "changed")
    if finish == "same":
        box.wait_for(state="detached")
        assert me.run("return host.configured() && host.state.credential===host.state.account.line?.credential")
        assert sum(p.endswith("/byok/session") for p in calls) == 1
    else:
        me.until("return !document.querySelector('#connect-form[aria-busy=true]')")
        assert not me.run("return host.configured()")
        assert not any(p.endswith(("/byok/session", "/account/line", "/rendezvous/consent")) for p in calls)
    assert not me.site.spent


def test_chosen_device_term_is_real_and_shorter_than_a_month_for_letters(visitor):
    me = signed_in(visitor)
    box = connect(me)
    assert "账号托管" in box.inner_text()
    box.get_by_label("加密存到我的账号").uncheck()
    assert "本机保存 30 天，来信许可最长 7 天" in box.inner_text()
    box.get_by_role("button", name="高级", exact=False).click()
    box.get_by_role("radio", name="2 小时").click()
    assert "本机保存 2 小时，来信许可最长 2 小时" in box.inner_text()
    box.get_by_role("radio", name="30 天").click()
    box.get_by_label("API Key", exact=True).fill(KEY)
    submit(box)
    box.wait_for(state="detached")
    assert me.run("""const p=(await host.features()).proactive.preferences();
        return host.configured() && host.state.credentialRetention==='30d' &&
          !host.state.account.line && host.state.credentialExpiresAt > Date.now()+29*86400000 &&
          p.enabled && p.duration === '7d' && Date.parse(p.expiresAt) <= Date.now()+7*86400000""")
    body = settings(me)
    assert "本机线路 · 保存 30 天" in body.inner_text() and "本次来信许可最晚到" in body.inner_text()
    assert "关闭后台主动来信" in body.inner_text()
    body.get_by_role("button", name="她们主动发消息").click()
    control = body.get_by_role("switch", name="她们主动发消息")
    control.wait_for()
    assert "来信到时提醒" in body.inner_text()
    control.click()
    me.until("return host.state.featurePreferences.proactivePreferences.enabled === false")
    body.get_by_role("button", name="查看线路").click()
    body.get_by_text("「她们主动发消息」已关闭。", exact=True).wait_for()
    assert "本次来信许可最晚到" not in body.inner_text()
    assert not me.site.spent


@pytest.mark.parametrize("offered", [True, False])
def test_new_phone_explains_local_cost_and_actual_expiry_separately_from_notifications(visitor, offered):
    features = """
        SnowPhone.accountLetters = true;
        SnowPhone.localLetterConsent = true;
        SnowPhone.registerLocalLetter = fn => lettersProbe.decide = fn;
    """
    me = signed_in(visitor, bridge=BRIDGE + features)
    me.page.set_viewport_size({"width": 320, "height": 660})
    me.run("""host.state.config.proactive_messages.letters.local_notice_version =
        value ? "phone-local-cost-1" : "unknown-notice";""", offered)
    requests = []
    me.page.on("request", lambda request: requests.append(urlsplit(request.url).path))
    box = connect(me)
    box.get_by_label("加密存到我的账号").uncheck()
    text = box.inner_text()
    assert "最长 7 天" not in text and "允许 2 小时" not in text
    if offered:
        assert "本机保存 30 天" in text and "我的 → 手机通知与来信" in text and "单独确认费用" in text
    else:
        assert "未开放本机后台来信" in text
    box.get_by_label("API Key", exact=True).fill(KEY)
    submit(box)
    box.wait_for(state="detached")
    me.until("return host.configured() && host.phoneLetters?.current()")
    body = settings(me)
    body.get_by_text("我的 → 手机通知与来信", exact=True).wait_for()
    text = body.inner_text()
    assert "本机线路 · 保存 30 天" in text and "最长 7 天" not in text
    assert "允许 2 小时" not in text and "手机通知与应用更新" not in text
    if offered:
        assert "本机线路有效至" in text and "开启本机后台来信" in text
        assert me.run("""return !host.state.account.line &&
            host.state.credentialExpiresAt > Date.now() + 29*86400000""")
    else:
        assert "当前服务未开放本机后台来信" in text and "开启本机后台来信" not in text
    for page in ("chat", "view"):
        text = settings(me, page).inner_text()
        assert "手机通知与来信" in text and "手机通知与应用更新" not in text
        assert "允许 2 小时" not in text
        assert me.run("return document.body.scrollWidth<=innerWidth+1")
    assert not any("/letters/device/" in path or "/letters/hosted" in path for path in requests)
    assert not me.site.spent


def test_phone_help_requires_a_new_shell_and_offered_letters(visitor):
    old = app(visitor)
    web = visitor(phone=True)
    for me in (old, web):
        me.scene_settled()
        box = connect(me)
        assert "后台主动来信" not in box.inner_text()
        box.get_by_role("button", name="关闭", exact=True).click()
        assert "后台主动来信" not in settings(me).inner_text()
        assert "手机通知与应用更新" not in settings(me, "chat").inner_text()
    guest = app(visitor, bridge=BRIDGE)
    guest.scene_settled()
    assert "无需开启云记录" in settings(guest).inner_text()
    box = connect(guest)
    assert box.get_by_label("加密存到我的账号").is_disabled()
    assert box.get_by_label("记住 7 天").is_checked()
    assert "先登录" in box.inner_text()
    box.get_by_role("button", name="关闭", exact=True).click()
    guest.run("host.state.config.proactive_messages.letters.enabled=false")
    assert "后台主动来信" not in settings(guest, "chat").inner_text()


def test_cancelled_relay_selection_can_disconnect_without_sending_again(visitor):
    me = signed_in(visitor)
    box = connect(me)
    box.get_by_role("button", name="高级", exact=False).click()
    box.get_by_role("button", name="中转站", exact=True).click()
    address = box.get_by_label("中转站地址", exact=True)
    address.fill("https://relay.example.com/v1")
    box.get_by_label("API Key", exact=True).fill(KEY)
    box.get_by_label("接通时自己选择模型").check()
    submit(box)
    picker = me.page.locator("dialog.model-picker[open]")
    picker.get_by_role("button", name="关闭").click()
    picker.wait_for(state="detached")
    address.fill("https://other.example.com/v1")
    submit(box)
    assert "重新填写" in box.get_by_role("alert").inner_text()
    box.get_by_role("button", name="关闭", exact=True).click()
    body = settings(me)
    assert "还没有选择型号" in body.inner_text() and "加密存在你的账号里" in body.inner_text()
    body.get_by_role("button", name="断开", exact=True).click()
    me.page.locator("dialog[open]").get_by_role("button", name="断开", exact=True).click()
    me.until("return !host.state.credential")
    assert me.run("await host.loadAccount(); return !host.state.account.line && !host.configured()")
    assert not me.site.spent


def hosted_line(visitor):
    me = signed_in(visitor)
    # Keep the original account, credential, preferences, provider and page.
    # Replace only the optional API so this also runs against a pre-feature server.
    me.run("""const {state}=host, original=host.v2;
        state.config.proactive_messages.letters.hosted={enabled:true, notice_version:'phone-letter-cost-1', duration:'2h'};
        const p=window.accessProbe={reads:0, issued:0, stopped:0, active:false, valid:true, events:[]};
        host.on('hosted-phone-changed', detail=>p.events.push(detail));
        const check=b=>{p.valid &&= !!b};
        host.v2=async (path, options={})=>{
          if (!path.startsWith('/letters/hosted')) return original(path, options);
          const h=options.headers, f=JSON.parse(options.body||'{}');
          check(h['X-Snow-Record-Session']===state.account.session_id && h['X-Snow-Phone-Letters']==='1' &&
            h['X-Snow-Time-Zone'] && options.cache==='no-store' && options.redirect==='error');
          if(path.endsWith('/revoke')) {
            check(options.method==='POST' && Object.keys(f).length===0);
            p.stopped++; p.active=false;
            return {enabled:false};
          }
          if (options.method==='POST') {
            check(!p.active && f.credential===state.account.line.credential && f.provider===state.provider &&
              f.model===state.model && f.duration==='2h' && f.accepted_cost_notice===true &&
              f.reasoning_effort===null && f.notice_version==='phone-letter-cost-1' && f.nonce==='choice-fixture-'+p.reads);
            p.issued++; p.active=true; p.expires=Date.now()+7200000;
            if(p.interrupted) throw Error('request_timeout');
          } else {
            check(options.method==='GET');
            p.reads++;
          }
          if(!p.active) return {enabled:false,nonce:'choice-fixture-'+p.reads};
          return {enabled:true,binding:'a'.repeat(64),expires_ms:p.expires,provider:state.provider,model:state.model,
            reasoning_effort:null,model_session_id:'00000000-0000-4000-8000-000000000001',consent_token:'permit-fixture-'+p.reads};
        }""")
    box = connect(me)
    assert "后台使用默认关闭" in box.inner_text()
    box.get_by_label("API Key", exact=True).fill(KEY)
    submit(box)
    box.wait_for(state="detached")
    me.until("""return host.state.account?.line?.credential===host.state.credential &&
        host.configured() && host.state.featurePreferences?.proactivePreferences?.enabled""")
    body = settings(me)
    body.get_by_role("button", name="允许 2 小时", exact=True).wait_for()
    return me, body


def test_hosted_background_needs_its_own_confirmation_and_can_be_stopped(visitor):
    me, body = hosted_line(visitor)
    start = body.get_by_role("button", name="允许 2 小时", exact=True)
    dialog = me.page.locator("dialog[open]")
    assert me.run("return !accessProbe.issued && !accessProbe.events.length")
    start.click()
    assert "每封来信调用一次模型" in dialog.inner_text() and "不自动续期" in dialog.inner_text()
    dialog.get_by_role("button", name="先不开").click()
    assert me.run("return !accessProbe.issued && !accessProbe.events.length")
    start.click()
    dialog.get_by_role("button", name="确认费用并允许").click()
    stop = body.get_by_role("button", name="停止授权")
    stop.wait_for()
    assert all(part in body.inner_text() for part in (
        "最晚到", "可能产生费用", "我的 → 手机通知与应用更新", "「常驻后台提醒」", "「后台主动来信」"))
    body.get_by_role("button", name="去我的", exact=True).click()
    body.get_by_role("heading", name="我的", exact=True).wait_for()
    body.get_by_role("button", name="通讯线路").click()
    stop.wait_for()
    assert me.run("""const p=accessProbe;
        const rendered=document.body.innerText+JSON.stringify([localStorage,sessionStorage,p.events]);
        return p.valid && p.active && p.issued===1 && p.events.length===1 &&
          Object.keys(p.events[0]).length===1 && p.events[0].enabled && host.state.credentialRetention==='tab' &&
          !['choice-fixture-','permit-fixture-',host.state.credential,host.state.account.session_id].some(v=>rendered.includes(v))""")
    stop.click()
    start.wait_for()
    assert me.run("""const p=accessProbe; return p.valid && !p.active && p.issued===1 && p.stopped===1 &&
        p.events.length===2 && p.events[1].enabled===false && host.configured() && !host.state.account.records.enabled""")
    assert not me.site.spent


def test_lost_approval_response_is_checked_only_and_changed_context_cannot_confirm(visitor):
    me, body = hosted_line(visitor)
    me.run("accessProbe.interrupted=true")
    start = body.get_by_role("button", name="允许 2 小时", exact=True)
    yes = me.page.locator("dialog[open]").get_by_role("button", name="确认费用并允许")
    start.click()
    yes.click()
    body.get_by_role("button", name="重新检查").click()
    body.get_by_role("button", name="停止授权").click()
    # Loading the revoke adapter is asynchronous. The control only returns
    # to its original state after the server confirms the stop.
    start.wait_for()
    assert me.run("return accessProbe.valid && accessProbe.issued===1 && accessProbe.stopped===1")
    start.click()
    yes.wait_for()
    me.run("host.state.featurePreferences.viewPreferences={quietHours:{enabled:true,start:'01:00',end:'02:00',timeZone:'UTC'}}")
    yes.click()
    body.get_by_role("button", name="重新检查").wait_for()
    assert me.run("return accessProbe.valid && accessProbe.issued===1 && !accessProbe.active")
    assert not me.site.spent


def test_switch_to_device_stops_only_the_background_grant_and_keeps_the_account_key(visitor):
    me, body = hosted_line(visitor)
    body.get_by_role("button", name="允许 2 小时", exact=True).click()
    me.page.locator("dialog[open]").get_by_role("button", name="确认费用并允许").click()
    body.get_by_role("button", name="停止授权").wait_for()
    box = connect(me)
    box.get_by_label("加密存到我的账号").uncheck()
    assert "改选不会删除已托管的 Key" in box.inner_text() and "先停止托管线路" in box.inner_text()
    box.get_by_label("API Key", exact=True).fill(KEY)
    submit(box)
    box.wait_for(state="detached")
    assert me.run("""return accessProbe.issued===1 && accessProbe.stopped===1 && !accessProbe.active &&
        host.state.account.line && host.state.credentialRetention==='30d' &&
        host.state.account.line.credential!==host.state.credential && host.configured()""")
    assert not me.site.spent


def test_cold_client_rechecks_the_grant_without_migrating_the_tab_or_persisting_the_permit(visitor):
    me, _ = hosted_line(visitor)
    assert me.run("""const {createProactiveClient}=await import('/modules/snow-proactive-client.js');
        const {state:s}=host, p=accessProbe;
        SnowPhone.letterWorker=true;
        history.replaceState(null,'','/');
        const account=s.account, model=s.model, id=crypto.randomUUID();
        const line=()=>({...s.config.proactive_messages,ready:true,session:account.session_id,
          provider:s.provider,credential:s.credential,expires:s.credentialExpiresAt,retention:'tab',
          model,reasoning_effort:null,state_package:'fixture'});
        let binding='', issued=0, valid=true, records=new Map(), revokeBetweenChecks=false;
        const client=createProactiveClient({
          phoneLetter:{cold:true,managed:()=>true,account:()=>account,v2:host.v2,line,allowed:()=>true,
            binding:()=>binding,requestId:()=>id},
          letterScope:()=>account.history_scope, contextCurrent:()=>true, snapshot:()=>({writerOwned:true,historyEpoch:1}),
          storageForRetention:()=>{throw Error('unexpected tab permission read')},
          preferences:()=>s.featurePreferences, loadState:async key=>records.get(key),
          async saveState(key,record) {
            valid &&= ![s.credential,'choice-fixture-','permit-fixture-',account.session_id].some(v=>JSON.stringify(record).includes(v));
            records.set(key,record);
            if (revokeBetweenChecks) p.active=false;
          },
          conversationHeaders:()=>host.conversationHeaders(),
          async request(path,opts) {
            const f=JSON.parse(opts.body), h=opts.headers;
            valid &&= path==='/letters' && opts.method==='POST' && h['X-Snow-Phone-Letters']==='1' &&
              h['X-Snow-Record-Session']===account.session_id && !!h['X-Snow-Time-Zone'] &&
              f.credential==='' && f.consent_token==='permit-fixture-'+p.reads && f.notice_version==='proactive-cost-3' &&
              f.model_session_id==='00000000-0000-4000-8000-000000000001';
            issued++;
            throw Error('invalid_proactive_authorization');
          }
        });
        if(await client.inspectLetter()) return false;
        p.active=true;
        p.expires=Date.now()-1000;
        if(await client.inspectLetter() || client.letterReason()!=='expired') return false;
        p.expires=Date.now()+3600000;
        const grant=await client.inspectLetter();
        if(!grant?.managed || !grant.persistent || Object.keys(grant).length!==4 || grant.expires!==p.expires) return false;
        binding=grant.binding;
        account.line.model='different';
        if(await client.inspectLetter()) return false;
        account.line.model=model;
        revokeBetweenChecks=true;
        await client.letter(s.characters[0].character_id);
        if(issued || !records.size) return false;
        revokeBetweenChecks=false;
        records.clear(); p.active=true;
        await client.letter(s.characters[0].character_id);
        await client.letter(s.characters[0].character_id);
        return valid && issued===1 && p.valid && !p.issued && !p.stopped;""")
    assert not me.site.spent
