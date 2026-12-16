"""The administrator's collection is private even on a shared browser."""
import pytest
from playwright.sync_api import expect

from tests.browser.site import FENNI, LIFU
from tests.browser.test_account import SYNC, fill_in, register, talk
from tests.browser.test_groups import say, settled, start_group
from tests.test_private_voices import B, SECRET_PREFIX
from tests.test_private_voices import put_shelf
from tests.test_voice_draw import FakeBailian


@pytest.mark.parametrize("phone", [False, True])
def test_owner_collection_does_not_start_paid_work(visitor, site, monkeypatch, phone):
    me = visitor(phone=phone)
    vendor = FakeBailian()
    monkeypatch.setattr(site.app.state, "voice_sockets", vendor.socket)
    name = register(me) + "@example.test"
    me.run(SYNC)
    store = site.app.state.account_gate.accounts
    store.appoint(name)
    with store._begin() as db:
        uid = store._identity(db, "email", name)["account_id"]
    put_shelf(store, uid, LIFU, FENNI)
    page = me.page
    me.run("await host.loadAccount(); host.go('home')")
    me.until("return !!host.state.account?.private_voice && !!window.projectSnowVoice")
    link = page.locator(".terminal-links").get_by_text("角色声音", exact=True)
    link.tap() if phone else link.click()
    page.get_by_text("百炼已导入 2 位角色的 3 个音色", exact=False).wait_for()
    cast = page.get_by_role("group", name="管理员已导入音色")
    cast.get_by_text("芬妮", exact=True).click()
    assert page.locator(".voice-work").get_by_role("button", name="使用中").count() == 1
    cast.get_by_text("里芙", exact=True).click()
    auto = page.get_by_role("switch", name="自动合成语音")
    expect(auto).to_have_attribute("aria-checked", "true")
    audition = page.get_by_role("button", name="试听另一声线")
    audition.click()
    page.get_by_role("button", name="确认合成").wait_for()
    page.keyboard.press("Escape")
    expect(audition).to_be_visible()
    expect(audition).to_have_attribute("title", "试听（百炼计费）")
    work = page.locator(".voice-work")
    work.get_by_role("button", name="保留", exact=True).click()
    work.get_by_text("已保留", exact=True).wait_for()
    expect(work.get_by_role("button", name="删除", exact=True)).to_have_count(0)
    work.get_by_role("button", name="取消保留").click()
    work.get_by_role("button", name="删除", exact=True).click()
    page.get_by_role("button", name="删除备选").click()
    page.locator(".voice-removed summary").click()
    work.get_by_role("button", name="恢复").click()
    work.get_by_role("button", name="选用").click()
    me.until("return host.state.account.private_voice.voices[value.id].kept === value.alias", {"id": LIFU, "alias": B})
    assert not vendor.calls
    assert not me.run("return JSON.stringify(host.state.account).includes(value)", SECRET_PREFIX)
    with page.expect_response("**/public/v2/account/voice-auto") as change:
        auto.click()
    assert change.value.status == 200
    me.until("return !window.projectSnowVoice.automatic()")
    assert not page.locator("dialog[open]").count()
    assert not vendor.calls
    page.reload()
    me.until("return host.state.account?.private_voice?.voices[value.id].kept === value.alias", {"id": LIFU, "alias": B})
    me.until("return window.__projectSnowTest.firstScreenSettled() && !!window.projectSnowVoice && !host.busy()")
    expect(auto).to_be_enabled()
    expect(auto).to_have_attribute("aria-checked", "false")
    with page.expect_response("**/public/v2/account/voice-auto"):
        auto.click()
    me.until("return window.projectSnowVoice.automatic()")
    assert not vendor.calls
    audition.click()
    with page.expect_response("**/public/v2/voices/private/preview") as sent:
        page.get_by_role("button", name="确认合成").click()
    assert sent.value.status == 200
    assert len(vendor.calls) == 1 and vendor.calls[0][1] == SECRET_PREFIX + B
    expect(audition).to_be_visible()
    audition.locator("..").get_by_role("button", name="换句合成").click()
    with page.expect_response("**/public/v2/voices/private/preview") as second:
        page.get_by_role("button", name="确认合成").click()
    assert second.value.status == 200 and len(vendor.calls) == 2
    assert vendor.calls[0] != vendor.calls[1]
    me.run("host.go('page','usage')")
    page.get_by_role("radio", name="语音用量").click()
    page.get_by_text("台词 0 · 试听 2", exact=True).wait_for()
    assert me.run("return document.body.scrollWidth<=innerWidth+1")
    # A fresh ordinary account never sees the shelf. Transfer the admin seat
    # in this temporary database to ensure the original tab loses it, too.
    other = visitor()
    new_owner = register(other) + "@example.test"
    other.run(SYNC)
    assert not other.run("return !!host.state.account.private_voice")
    store.appoint(new_owner)
    me.run("await host.loadAccount(); host.go('home')")
    me.until("return !host.state.account.private_voice && document.querySelector('.terminal-links')?.offsetWidth > 0")
    expect(link).to_have_count(0)
    assert len(vendor.calls) == 2


def test_same_owner_can_hear_each_group_reply_after_sync_without_another_confirm(visitor, site, monkeypatch):
    me = visitor()
    vendor = FakeBailian()
    monkeypatch.setattr(site.app.state, "voice_sockets", vendor.socket)
    from tests.browser.test_preview_feedback import preview
    preview(me)
    name = register(me)
    me.run(SYNC)
    store = site.app.state.account_gate.accounts
    store.appoint(name + "@example.test")
    with store._begin() as db:
        uid = store._identity(db, "email", name + "@example.test")["account_id"]
    put_shelf(store, uid, LIFU, FENNI)
    me.run("await host.loadAccount(); host.go('home')")
    me.until("return !!host.state.account?.private_voice && !!window.projectSnowVoice")
    site.group_line = lambda id: "好呀，下楼见。" if id == FENNI else "我去拿外套。"
    start_group(me, LIFU, FENNI)
    form = me.page.locator(".group-composer")
    ask = form.get_by_role("button", name="本轮用语音回复")
    ask.click()
    with me.page.expect_response("**/public/v2/account"):
        me.run("document.dispatchEvent(new Event('visibilitychange'))")
    expect(ask).to_have_attribute("aria-pressed", "true")
    say(me, "@所有人 等下一起去看雪吗？")
    rows = settled(me, 2)
    assert all(r["proof"] for r in rows if r["role"] == "character")
    group_id = me.run("return host.groups().selectedId")
    me.until("return !host.busy()")
    me.run(SYNC)
    me.until("return !document.querySelector('.voice-note.loading, .voice-note.recording')")
    assert len(vendor.calls) == 2  # Each new reply is made once before it can be heard.
    other = visitor(phone=True)
    preview(other)
    fill_in(other, name)
    other.until("return host.state.account?.private_voice && window.projectSnowVoice && (await host.groups()?.client.store.state())?.messages.length === 3")
    other.run("await host.openGroup(value)", group_id)
    for index, device in enumerate([me, other]):
        page = device.page
        notes = page.locator(".group-surface .voice-note")
        expect(notes).to_have_count(2)
        for line in range(2):
            if not index:
                notes.nth(line).click()  # Reuses the recording made here at receipt.
            else:
                with page.expect_response("**/public/v2/voices/private/speak", timeout=5200) as reply:
                    notes.nth(line).click()
                assert reply.value.status == 200
            assert not page.locator("dialog[open]").count()
            device.until("return !document.querySelector('.voice-note.loading,.voice-note.on')")
        assert len(vendor.calls) == (index + 1) * 2
        notes.nth(0).click()
        device.until("return !document.querySelector('.voice-note.loading,.voice-note.on')")
        assert len(vendor.calls) == (index + 1) * 2
        device.run("""window.replays=0; const start=AudioBufferSourceNode.prototype.start;
            AudioBufferSourceNode.prototype.start=function(...args){++window.replays;return start.apply(this,args)};
            host.openDrawer('transcript-panel')""")
        expect(page.locator("#transcript-content .replay-speech")).to_have_count(2)
        page.locator("#transcript-content .replay-speech").last.click()
        device.until("return window.replays === 1")
        device.run("host.closeDrawers()")
        assert len(vendor.calls) == (index + 1) * 2

    me.run("await host.openCharacter(value)", LIFU)
    toggle = me.page.locator("#toggle-voice-ask")
    toggle.click()
    with me.page.expect_response("**/public/v2/account"):
        me.run("document.dispatchEvent(new Event('visibilitychange'))")
    expect(toggle).to_have_attribute("aria-pressed", "true")
    me.page.locator("#message-input").fill("写到这里")
    me.run("""window.dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}));
      window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));""")
    me.until("return !document.body.inert")
    expect(toggle).to_have_attribute("aria-pressed", "true")
    expect(me.page.locator("#message-input")).to_have_value("写到这里")
    me.page.locator("#message-input").fill("")
    talk(other, FENNI, "明早再联系")
    other.run(SYNC)
    me.run(SYNC)
    me.until("return (await host.messagesOf(value)).length===2", FENNI)
    expect(toggle).to_have_attribute("aria-pressed", "true")
    me.run("await host.openCharacter(value)", FENNI)
    expect(toggle).to_have_attribute("aria-pressed", "false")
    assert len(vendor.calls) == 4


@pytest.mark.parametrize("face", [False, True])
def test_new_owner_line_uses_the_final_displayed_punctuation(visitor, site, monkeypatch, face):
    """Exercise the actual event stream and private speak route, without a real provider."""
    me = visitor(phone=face, reduced_motion="no-preference")
    vendor = FakeBailian()
    monkeypatch.setattr(site.app.state, "voice_sockets", vendor.socket)
    name = register(me) + "@example.test"
    me.run(SYNC)
    store = site.app.state.account_gate.accounts
    store.appoint(name)
    with store._begin() as db:
        uid = store._identity(db, "email", name)["account_id"]
    put_shelf(store, uid, LIFU, FENNI)
    me.run("await host.loadAccount(); await host.openCharacter(value)", FENNI)
    if not me.run("return host.configured()"):
        me.connect()
    me.until("return !!host.state.account?.private_voice && !!window.projectSnowVoice && !host.busy()")
    page = me.page
    if face:
        assert me.run("return host.visitCharacter(value)", FENNI)
        page.locator("#arrival-curtain").wait_for(state="hidden")
        me.until("return !host.busy()")
    me.run("host.go('page','voices')")
    auto = page.get_by_role("switch", name="自动合成语音")
    expect(auto).to_have_attribute("aria-checked", "true")
    assert not page.locator("dialog[open]").count()
    baseline = len(vendor.calls)
    me.run("host.go('chat');window.projectSnowVoice.prime()")
    if not face:
        page.locator("#toggle-voice-ask").click()
    else:
        page.locator("#toggle-action").click()
        page.locator("#action-input").fill("抬手")
        me.run("""window.dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}));
          window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));""")
        me.until("return !document.body.inert")
        expect(page.locator("#action-input")).to_be_visible()
        expect(page.locator("#action-input")).to_have_value("抬手")
        page.locator("#action-input").fill("")
        page.locator("#toggle-action").click()
        me.run("""await window.projectSnowVoice.finished();
          const make = AudioContext.prototype.createBufferSource;
          AudioContext.prototype.decodeAudioData = async function() {
            return this.createBuffer(1, this.sampleRate * 3, this.sampleRate);
          };
          window.times = [];
          AudioContext.prototype.createBufferSource = function(){
            const s = make.call(this), start = s.start, stop = s.stop;
            s.start = function(...args){times.push(performance.now());start.apply(this,args);};
            s.stop = function(...args){times.push(performance.now());stop.apply(this,args);};
            return s;
          };""")
    reply = "嗯……说好了，１８：００见（别迟到）！" + ("我从这边过去，你就在楼下等我。路口那家小店应该还开着。" * 6 if face else "")
    monkeypatch.setattr(site, "reply", lambda _: reply)
    with page.expect_response("**/public/v2/voices/private/speak", timeout=14000) as sent:
        me.say("几点见面")
    assert sent.value.status == 200
    if face:
        me.until("return times.length>0")
        forward = page.locator("#stage-dialogue .snow-page-next")
        count = page.locator("#stage-dialogue .snow-page-count")
        forward.tap()
        assert count.inner_text().startswith("2 / ")
        page.locator("#stage-dialogue .snow-page-prev").tap()
        assert count.inner_text().startswith("1 / ")
        page.locator("#stage-dialogue").press("PageDown")
        assert count.inner_text().startswith("2 / ")
        while forward.is_enabled():
            forward.tap()
        me.until("return times.length===2")
        assert me.run("return times[1]-times[0]") > 2650
    me.until("return !host.busy()")
    if face:
        me.run("host.openDrawer('transcript-panel')")
        last = page.locator("#transcript-content .replay-speech").last
        expect(last).to_be_enabled()
        last.tap()
        me.until("return times.length >= 3")
        me.run("host.closeDrawers()")
    assert len(vendor.calls) == baseline + 1
    assert vendor.calls[-1][2] == me.run("""return (await host.messagesOf(value)).filter(m=>m.role==='assistant').at(-1)
        .contentBlocks.filter(b=>['speech','message'].includes(b.type)).map(b=>b.text).join('\\n')""", FENNI)
