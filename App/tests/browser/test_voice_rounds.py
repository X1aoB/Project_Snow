"""Batch voice choices are independent of automatic speech. Synthetic waveforms only."""
import pytest

from tests.browser.site import FENNI, LIFU, VOICE_KEY
from tests.browser.test_account import register
from tests.browser.test_preview_feedback import click, preview
from tests.browser.test_preview_voices import choose, running_site, synthetic_key, voices  # noqa: F401


def draw(me, panel, all_characters=False):
    click(panel, "全部抽取" if all_characters else "抽取所选 · 3")
    dialog = me.page.locator("dialog[open]")
    assert "百炼" in dialog.inner_text() and "芬妮" in dialog.inner_text()
    click(dialog, "开始抽取")
    panel.get_by_text("本轮完成", exact=True).wait_for()
    click(panel, "采用本轮可用声音")
    return me.page.locator(".voice-round[open]")


def chosen(me):
    return me.run("""const voices=await import('/ui/voices.js');
      return value.map(id=>Boolean(voices.keptVoice(host,id)))""", [FENNI, LIFU])


@pytest.mark.parametrize("hosted", [False, True])
def test_confirm_one_round_after_review_and_restore_without_another_draw(visitor, site, hosted):
    me = visitor(phone=True)
    made = site.vendor.made
    page = me.page
    if hosted:
        register(me)
        me.until("return !!window.projectSnowVoice && !host.state.changingAccount")
        panel = voices(me)
        click(panel, "填写")
        box = page.locator("dialog[open]")
        box.get_by_label("百炼 API Key").fill(VOICE_KEY)
        click(box, "保存")
        panel.get_by_text("已经填好", exact=True).wait_for()
        me.until("return !!(await import('/ui/voices.js')).voiceLine(host)?.hosted")
    else:
        preview(me)
        panel = synthetic_key(me)
    page.set_viewport_size({"width": 320, "height": 675})
    old_auto = me.run("return window.projectSnowVoice.automatic()")
    round_ids, requests = [], []

    def capture(route):
        data = route.request.post_data_json
        round_ids.append(data["round_id"])
        assert bool(route.request.headers.get("x-snow-record-session")) == hosted
        route.continue_()

    def lost(route):
        if route.request.method == "POST" and route.request.post_data_json.get("action") == "adopt":
            requests.append(1)
            assert route.request.headers.get("x-snow-record-session")
            response = route.fetch()
            assert response.status == 200
            route.abort("connectionreset")
        else:
            route.continue_()

    page.route("**/public/v2/voices/draw", capture)
    if hosted:
        page.route("**/public/v2/voices/collection", lost)
    sheet = draw(me, panel)
    assert ("自动合成已开启" if old_auto else "自动合成已关闭") in sheet.inner_text()
    assert len(round_ids) == 3 and len(set(round_ids)) == 1
    assert sheet.locator("input:checked").count() == 3 and chosen(me) == [False, False]
    assert sheet.evaluate("(el)=>el.scrollWidth<=el.clientWidth+1")
    click(sheet, "取消")
    assert chosen(me) == [False, False]
    click(panel, "采用本轮可用声音")
    click(sheet, "确认采用 · 3")
    me.until("""const voices=await import('/ui/voices.js');
        return value.every(id=>voices.keptVoice(host,id))""", [FENNI, LIFU])
    assert len(requests) == int(hosted) and site.vendor.made - made == 3
    assert me.run("return window.projectSnowVoice.automatic()") == old_auto
    assert not site.spent
    page.reload()
    me.started()
    me.until("return !!window.projectSnowVoice")
    me.until("""const v=await import('/ui/voices.js');
        return value.every(id=>v.keptVoice(host,id))""", [FENNI, LIFU])
    assert site.vendor.made - made == 3 and not site.spent


def test_existing_selection_needs_explicit_replacement_and_stays_in_hand(visitor, site):
    me = visitor(phone=True)
    page = preview(me)
    choose(me)
    panel = voices(me)
    old = me.run("""const e=host.state.featurePreferences.voices[value];
        window.voiceBefore=e.kept; return !!e.kept""", FENNI)
    assert old
    sheet = draw(me, panel, all_characters=True)
    old_voice = sheet.locator(".round-choice").filter(has_text="芬妮").get_by_role("checkbox")
    assert not old_voice.is_checked()
    assert sheet.get_by_role("button", name="确认采用 · 2").is_visible()
    old_voice.check()
    click(sheet, "确认采用 · 3")
    me.until("""const e=host.state.featurePreferences.voices[value];
        return e.kept!==voiceBefore && e.hand.some(c=>c.voice===voiceBefore && c.saved)""", FENNI)
    panel.get_by_label("选择复刻角色").select_option(FENNI)
    click(panel, "就是她了")
    me.until("return host.state.featurePreferences.voices[value].kept===voiceBefore", FENNI)
    assert not page.locator(".voice-round[open]").count() and not site.spent


def test_partial_uncertain_draw_is_not_repeated_by_a_second_batch(visitor, site):
    me = visitor(phone=True)
    page = preview(me)
    panel = synthetic_key(me)
    created = []
    pending = []

    def interrupt(route):
        cid = route.request.post_data_json["character_id"]
        created.append(cid)
        if cid == LIFU:
            assert route.fetch().status == 200
            route.abort("connectionreset")
        elif cid == FENNI:
            response = route.fetch()
            route.fulfill(response=response, json={**response.json(), "state": "unknown"})
        else:
            route.continue_()

    def reviewing(route):
        pending.append(route.request.post_data_json.get("round_id"))
        route.fulfill(json={"state": "unknown"})

    page.route("**/public/v2/voices/draw", interrupt)
    page.route("**/public/v2/voices/state", reviewing)
    with page.expect_response("**/public/v2/voices/state"):
        sheet = draw(me, panel, all_characters=True)
    assert sheet.locator(".round-choice").count() == 1
    click(sheet, "取消")
    for cid in [FENNI, LIFU]:
        assert "待核对" in panel.locator(f'[data-cast="{cid}"]').inner_text()
    assert len(created) == len(set(created)) == 3
    eligible, = set(created) - {LIFU, FENNI}
    click(panel, "全部抽取")
    # The first batch's completion label can remain while the confirmation
    # dialog is closing. Observe the new response before checking completion.
    with page.expect_response("**/public/v2/voices/draw") as again:
        click(page.locator("dialog[open]"), "开始抽取")
    assert again.value.ok and again.value.request.post_data_json["character_id"] == eligible
    panel.get_by_text("本轮完成", exact=True).wait_for()
    assert created.count(LIFU) == created.count(FENNI) == 1
    assert len(created) == 4 and created[-1] == eligible
    assert not site.spent and pending and all(pending)
