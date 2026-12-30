"""Group chats and gatherings: several people answer, and every answer is a paid call."""
from tests.browser.site import FENNI, LIFU, MIYA
from tests.browser.test_conversation import interrupt_scene_after_claim, lose_answer

ROUNDS = "const state = await host.groups().client.store.state(); return state.messages.map(item => ({ role: item.role, who: item.characterId, text: item.contentBlocks.map(block => block.text).join(' '), proof: Boolean(item.voiceProof), request: item.requestId }));"


def start_group(me, *people):
    if not me.run("return host.configured()"):
        me.connect()
    me.run("void host.groups().composeGroup(value)", list(people))
    sheet = me.page.locator("dialog[open]")
    sheet.locator("input").first.fill("训练后小聚")
    sheet.locator("button[type=submit]").click()
    sheet.wait_for(state="detached")
    me.page.locator("#chat-app[data-surface='text:text']").wait_for()


def say(me, text):
    me.page.locator(".group-composer textarea[aria-label]").first.fill(text)
    me.page.locator(".group-composer").evaluate("form => form.requestSubmit()")


def settled(me, answers):
    return me.until(ROUNDS.replace("return state", "if (state.records.some(item => ['pending', 'recovering'].includes(item.phase)) || state.messages.filter(item => item.role === 'character').length < value) return null; return state"), answers)


def check_group_keyboard(me):
    """Check the current composer during a real group refresh. Also run by the offline fault drill."""
    start_group(me, LIFU, MIYA)
    page = me.page
    field = page.locator(".group-composer textarea[aria-label]")
    field.fill("今天一起去散步")
    field.evaluate("node => node.setSelectionRange(2, 4, 'backward')")
    me.run("await host.groups().client.refresh()")
    assert field.evaluate("node => document.activeElement === node"), "refresh_loses_focus"
    assert field.evaluate("n => [n.selectionStart,n.selectionEnd,n.selectionDirection]") == [2, 4, "backward"], "selection_lost"

    field.fill("@")
    popup = page.locator("#group-mentions")
    popup.wait_for()
    selected = popup.locator('[aria-selected="true"]')
    first = selected.get_attribute("id")
    field.press("ArrowDown")
    second = selected.get_attribute("id")
    assert first and second and first != second and field.get_attribute("aria-activedescendant") == second
    # Resolve the actual colour pair of the selected row, including both palettes.
    for tone in ("light", "dark"):
        me.run("document.documentElement.dataset.tone=value", tone)
        contrast = selected.evaluate("""async row => {
            // The focus and theme changes can each start a short colour transition,
            // including a fractional frame when reduced motion is enabled.
            await Promise.allSettled(row.getAnimations({subtree:true})
                .filter(a => a instanceof CSSTransition).map(a => a.finished));
            const luminance = css => {
                const channels = css.match(/[\\d.]+/g).map(Number);
                if (channels.length !== 3) throw Error("expected opaque RGB, got " + css);
                const [r,g,b] = channels.map(v => v / 255).map(x => x <= .04045 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4);
                return .2126*r + .7152*g + .0722*b;
            };
            const a = luminance(getComputedStyle(row.querySelector("small")).color);
            const b = luminance(getComputedStyle(row).backgroundColor);
            return (Math.max(a,b)+.05)/(Math.min(a,b)+.05);
        }""")
        assert contrast >= 4.5, "low_contrast_muted_text"
    field.press("Shift+Tab")
    assert field.input_value() == "@" and not popup.is_visible(), "reverse_tab_selects_member"
    assert field.evaluate("n => n !== document.activeElement && n.form.contains(document.activeElement)")
    assert not field.get_attribute("aria-activedescendant")
    assert not page.locator(".group-composer .draft-chips button").count()
    field.fill("换个时间 @")
    popup.wait_for()
    field.press("Escape")
    assert not popup.is_visible() and field.evaluate("n => n === document.activeElement")
    field.fill("一起去 @")
    popup.wait_for()
    field.press("Tab")
    assert field.input_value() == "一起去 " and not popup.is_visible()
    assert page.locator(".group-composer .draft-chips button").count() == 1
    assert not me.site.spent


def test_group_refresh_and_keyboard_mentions_keep_the_draft(visitor):
    check_group_keyboard(visitor())


def test_a_round_is_kept_and_a_reload_of_records_does_not_leave_the_group(visitor, site):
    me = visitor()
    me.scene_settled()
    start_group(me, LIFU, MIYA)
    say(me, "大家好")
    said = settled(me, 1)
    # This fixture has neither personal voices nor an administrator collection.
    # The enabled path is covered by test_owner_voices on two account sessions.
    assert said[0]["text"] == "大家好" and len(said) >= 2
    assert all(item["text"] and not item["proof"] for item in said[1:])
    me.nothing_shines_through()
    assert site.count("group") == len(said) - 1
    me.run("await host.reloadHistory()")
    assert me.page.locator("#chat-app").get_attribute("data-surface") == "text:text"
    me.scene_settled()  # The in-flight reload is exercised explicitly below.
    me.page.reload()
    me.until("return host?.groups()?.rows().length === 1")
    me.scene_settled()
    assert me.run(ROUNDS) == said
    assert site.count("group") == len(said) - 1


def test_group_recovers_an_interrupted_scene_and_accepts_the_next_round(visitor, site, monkeypatch):
    me = visitor(expected=("409 /public/v2/scene/action",))
    me.scene_settled()
    start_group(me, LIFU, MIYA)
    group = me.run("return host.groups().selectedId")
    say(me, "大家好")
    said = settled(me, 1)
    assert len(said) > 1 and site.count("group") == len(said) - 1
    me.scene_settled()
    interrupt_scene_after_claim(me, site, monkeypatch, me.page.reload)
    me.until("return host?.groups()?.rows().length === 1")
    assert me.run(ROUNDS) == said and site.count("group") == len(said) - 1
    assert me.run("return await host.groups().openGroup(value)", group)
    say(me, "明天也一起去吗")
    after = settled(me, len(said))
    assert after[:len(said)] == said and after[len(said)]["role"] == "user"
    assert len(after) > len(said) + 1 and len({item["request"] for item in after}) == 2
    assert site.count("group") == len(after) - 2
    assert me.errors == ["409 /public/v2/scene/action"]


def test_a_lost_round_is_fetched_again_and_paid_once(visitor, site):
    me = visitor()
    start_group(me, LIFU, MIYA)
    lose_answer(me.page, "**/public/v2/group/chat/stream")
    say(me, "听得到吗")
    recover = me.page.get_by_role("button", name="看看结果").first
    answered = "return (await host.groups().client.store.state()).messages.some(item => item.role === 'character')"
    for _ in range(100):
        if me.run(answered):
            break
        if recover.is_visible():
            recover.click()
        me.page.wait_for_timeout(80)
    said = settled(me, 1)
    assert site.count("group") == len(said) - 1 and len({item["request"] for item in said}) == 1


def test_a_gathering_happens_on_the_stage_and_ends_back_in_the_group(visitor, site):
    me = visitor()
    start_group(me, LIFU, MIYA, FENNI)
    me.page.locator(".start-gathering").click()
    me.page.locator("dialog[open] .sheet-foot .primary").click()
    me.page.locator("#chat-app[data-surface='in_person:gathering']").wait_for()
    say(me, "想吃点什么")
    said = settled(me, 1)
    assert said[0]["text"] == "想吃点什么" and site.count("group") == len(said) - 1
    me.page.locator("#stage-speech").get_by_text("大家好呀。").wait_for()
    me.nothing_shines_through()
    me.page.get_by_role("button", name="结束小聚").click()
    me.page.locator("#chat-app[data-surface='text:text']").wait_for()
