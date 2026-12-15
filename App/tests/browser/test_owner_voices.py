"""The administrator's collection is private even on a shared browser."""
import pytest
from playwright.sync_api import expect

from tests.browser.site import FENNI, LIFU
from tests.browser.test_account import register
from tests.test_private_voices import B, SECRET_PREFIX
from tests.test_private_voices import put_shelf
from tests.test_voice_draw import FakeBailian


@pytest.mark.parametrize("phone", [False, True])
def test_owner_collection_does_not_start_paid_work(visitor, site, monkeypatch, phone):
    me = visitor(phone=phone)
    vendor = FakeBailian()
    monkeypatch.setattr(site.app.state, "voice_sockets", vendor.socket)
    name = register(me) + "@example.test"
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
    auto = page.get_by_role("switch", name="本页允许自动合成")
    expect(auto).to_have_attribute("aria-checked", "false")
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
    auto.click()
    page.get_by_role("button", name="同意并开启").click()
    me.until("const { autoAllowed } = await import('/ui/voices.js'); return autoAllowed(host)")
    assert not vendor.calls
    page.reload()
    me.until("return host.state.account?.private_voice?.voices[value.id].kept === value.alias", {"id": LIFU, "alias": B})
    me.until("return window.__projectSnowTest.firstScreenSettled() && !!window.projectSnowVoice && !host.busy()")
    expect(auto).to_be_enabled()
    expect(auto).to_have_attribute("aria-checked", "false")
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
    assert not other.run("return !!host.state.account.private_voice")
    store.appoint(new_owner)
    me.run("await host.loadAccount(); host.go('home')")
    me.until("return !host.state.account.private_voice && document.querySelector('.terminal-links')?.offsetWidth > 0")
    expect(link).to_have_count(0)
    assert len(vendor.calls) == 2
