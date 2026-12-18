"""Real local account, IndexedDB and records endpoints. Only time and shell signals are synthetic."""
import pytest

from tests.browser.site import LIFU
from tests.browser.test_account import SYNC, register, fill_in, talk
from tests.browser.test_device_navigation import shell

HIDE = """Object.defineProperty(document,'hidden',{configurable:true,value:true});
    document.dispatchEvent(new Event('visibilitychange'));"""
SHOW = """delete document.hidden; document.dispatchEvent(new Event('visibilitychange'));
    window.dispatchEvent(new Event('online')); window.dispatchEvent(new Event('focus'));"""
REQUEST = """return !dispatchEvent(new CustomEvent("snow:phone-sync-request",{cancelable:true,detail:{reason:value}}))"""
WATCH = """window.receipts=[];window.reads=0;
    const api=host.v2;
    host.v2=(path,...args)=>{if(path.startsWith('/records?')) reads++;return api(path,...args);};
    addEventListener('snow:phone-sync-status',event=>receipts.push(event.detail));"""
ADVANCE = """const now = Date.now; Date.now = () => now() + value;"""


def test_interrupted_first_open_resumes_once_without_disrupting_composition(visitor, site):
    me = visitor(phone=True)
    register(me)
    me.run(SYNC)
    me.page.add_init_script(HIDE)
    me.page.reload()
    me.started()
    me.until("return !!host?.state.account?.records.enabled")
    me.run(WATCH)
    me.page.wait_for_timeout(1250)
    me.run("host.editingComposer=()=>true;" + SHOW)
    me.page.wait_for_timeout(700)
    assert me.run("return !reads && !host.state.cloud.working")
    me.run("host.editingComposer=()=>false;")
    me.until("return reads === 1 && host.state.cloud.at && !host.state.cloud.working", seconds=5)
    assert not site.spent
    me.run("host.go('page','account')")
    me.page.get_by_text("上次成功", exact=False).first.wait_for(timeout=3500)


def test_coalesced_resume_gets_remote_data_and_short_focus_stays_quiet(visitor, site):
    pc, phone = visitor(), shell(visitor)
    name = register(pc)
    pc.run(SYNC)
    fill_in(phone, name)
    phone.until("return host.state.cloud?.at && !host.state.cloud.working")
    phone.run(WATCH)
    assert not phone.run(REQUEST, "unsupported")
    phone.run(HIDE)
    phone.run(SHOW)
    assert phone.run(REQUEST, "resume")
    phone.page.wait_for_timeout(700)
    assert phone.run("return reads===0")
    phone.run(HIDE)
    talk(pc, LIFU, "合成记录")
    pc.run(SYNC)
    phone.run(ADVANCE, 62000)
    assert phone.run(REQUEST, "resume")
    assert phone.run(REQUEST, "permission")
    phone.page.wait_for_timeout(450)
    assert phone.run("return !reads")
    phone.run(SHOW)
    for _ in range(3):
        assert phone.run(REQUEST, "resume")
    phone.until("return (await host.messagesOf(value)).length===2 && !host.state.cloud.working", LIFU)
    assert phone.run("return reads===1 && receipts.at(-1).phase==='synced'")
    assert phone.run(REQUEST, "manual")
    phone.until("return reads===2 && receipts.at(-1).phase==='synced'")
    assert phone.run("""return receipts.every(x=>Object.keys(x).sort().join()==='at,phase' &&
        Number.isSafeInteger(x.at) && ['pending','syncing','synced','paused','failed','unavailable'].includes(x.phase))""")
    assert site.count("chat") == 1


def test_no_records_or_cursor_without_opt_in(visitor):
    phone = shell(visitor)
    phone.run(WATCH)
    for reason in ("resume", "permission", "manual"):
        assert phone.run(REQUEST, reason)
    phone.page.wait_for_timeout(500)
    assert phone.run("""return !reads && receipts.at(-1).phase==='unavailable' && receipts.at(-1).at===0 &&
        !phonePosts.some(m=>m.op==='phoneCursor') && !document.querySelector("dialog[open]")""")


def test_idle_edits_coalesce_and_long_background_refreshes_another_browser(visitor, site):
    a, b = visitor(phone=True), visitor()
    name = register(a)
    a.run(SYNC)
    fill_in(b, name)
    b.until("return host.state.cloud?.at && !host.state.cloud.working")
    b.run(WATCH + HIDE)
    a.run(WATCH)
    talk(a, LIFU, "合成记录")
    a.run("""for(let i=0;i<3;i++)host.emit('preferences-changed',{});
        Object.defineProperty(navigator,'onLine',{value:false, configurable:true});
        dispatchEvent(new Event('offline'));""")
    a.run(ADVANCE, 30001)
    a.run("dispatchEvent(new Event('focus'));")
    assert a.run("return reads===0 && host.state.cloud.waiting.includes('离线')")
    a.run("""delete navigator.onLine;for(let i=0;i<3;i++)dispatchEvent(new Event('online'));""")
    a.until("return reads===1 && !host.state.cloud.pending && !host.state.cloud.working")
    b.run(ADVANCE, 61000)
    b.run(SHOW)
    b.until("return (await host.messagesOf(value)).length===2 && !host.state.cloud.working", LIFU)
    assert b.run("return reads") == 1
    assert site.count("chat") == 1


def test_network_retries_are_bounded_and_manual_recovers(visitor, site):
    me = shell(visitor)
    register(me)
    me.run(SYNC)
    me.run(WATCH + """window.lastGood=host.state.cloud.at;
      window.normalApi=host.v2;window.attempts=0;
      host.v2=async(path,...args)=>{
        if(path.startsWith('/records?')) {attempts++;throw Error('network_error');}
        return normalApi(path,...args);
      }""")
    assert me.run(REQUEST, "manual")
    me.until("return attempts===1 && receipts.at(-1)?.phase==='failed'")
    for expected, elapsed in enumerate((5001, 20001, 60001), start=2):
        me.run(ADVANCE, elapsed)
        me.run("for(let i=0;i<3;i++)dispatchEvent(new Event('online'));")
        me.until("return attempts===value && receipts.at(-1)?.phase==='failed'", expected)
    me.run(ADVANCE, 600000)
    me.run(SHOW)
    assert me.run(REQUEST, "resume")
    me.page.wait_for_timeout(500)
    assert me.run("return attempts===4 && host.state.cloud.at===lastGood && host.state.cloud.pending")
    me.run("host.v2=normalApi;host.go('page','account')")
    me.page.get_by_role("button", name="现在同步", exact=True).click()
    me.until("return reads===1 && host.state.cloud.at>lastGood && receipts.at(-1).phase==='synced'")
    assert not site.spent


@pytest.mark.parametrize(("refusal", "description"), [("block_conflict", "冲突"), ("record_space_changed", "副本已更换")])
def test_version_conflict_keeps_unsent_local_rows_and_does_not_flush_on_exit(visitor, refusal, description):
    me = shell(visitor)
    register(me)
    me.run(SYNC)
    talk(me, LIFU, "合成记录")
    me.run("""window.good=host.state.cloud.at;const api=host.v2;
      window.pushes=0;host.v2=async(path,...args)=>{
        if(path==='/records/push'){pushes++;throw Error(value);}
        return api(path,...args);
      };
      const fetcher=window.fetch; window.fetch=(url,options)=>{
        if(options?.keepalive&&url.endsWith('/records/push')){pushes++;return Promise.resolve();}
        return fetcher(url,options);
      };""", refusal)
    assert me.run(REQUEST, "manual")
    me.until("return pushes===1 && host.state.cloud.problem.includes(value)", description)
    me.run(ADVANCE, 120000)
    me.run(SHOW)
    assert me.run(REQUEST, "resume")
    me.page.wait_for_timeout(650)
    assert me.run("""window.dispatchEvent(new PageTransitionEvent('pagehide'));
        return pushes===1 && host.state.cloud.pending && host.state.cloud.at===good &&
          (await host.messagesOf(value)).length===2;""", LIFU)
