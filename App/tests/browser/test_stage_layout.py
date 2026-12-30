"""Face to face, her words and the message bar are one block that grows with the line and hides as little of her as it can."""
import pytest

from tests.browser.site import FENNI
from tests.browser.test_preview_feedback import preview, running_site  # noqa: F401
from tests.browser.test_groups import settled
from tests.browser.test_gathering_dialogue import invite

MEASURE = """
const box = q => document.querySelector(q).getBoundingClientRect(), form = [...document.querySelectorAll('.composer')].find(node => node.getClientRects().length);
const words = box('#stage-dialogue'), bar = form.getBoundingClientRect(), stage = box('.scene-stage');
return { height: Math.round(words.height), gap: Math.abs(words.bottom - bar.top), left: Math.abs(words.left - bar.left), right: Math.abs(words.right - bar.right),
  below: Math.round((value ?? innerHeight) - bar.bottom), free: Math.round((words.top - stage.top) / (value ?? innerHeight) * 100) };
"""


def speak(me, words, lead=""):
    me.run("""const {reading} = await host.logic(), key = host.newId();
        document.getElementById('stage-narration').textContent = value.lead;
        reading.present({message: {id: key, characterId: host.state.selected, contentBlocks: [
            ...(value.lead ? [{type: 'action', text: value.lead}] : []), {type: 'speech', text: value.words}]}, lead: value.lead, key, animate: false});
        await wait(160)""", {"words": words, "lead": lead})


def whole(shape):
    assert shape["gap"] <= 1.5 and shape["left"] <= 1 and shape["right"] <= 1, shape
    assert 0 <= shape["below"] <= 40, shape


@pytest.mark.parametrize("phone", [True, False])
def test_the_words_grow_with_the_line_and_stay_on_the_message_bar(visitor, phone):
    me = visitor(phone=phone)
    page = preview(me)
    assert me.run("return host.visitCharacter(value)", FENNI)
    page.locator("#arrival-curtain").wait_for(state="hidden")
    me.until("return (await host.logic()).reading.enabled()")
    for width, height, least in [(320, 640, 62), (390, 844, 70), (740, 360, 0)] if phone else [(1280, 800, 66)]:
        page.set_viewport_size({"width": width, "height": height})
        speak(me, "嗯。")
        short = me.run(MEASURE)
        speak(me, "今天的风筝差点飞到窗前。她们说，雨停了还想再去一次。" * 6, "她掀起窗帘，笑着转过头来。")
        page.locator(".snow-page-next").wait_for()
        long = me.run(MEASURE)
        whole(short), whole(long)
        assert short["height"] + 60 <= long["height"], (width, short, long)
        assert short["free"] >= least, (width, short)
        # Every page is as tall as the first, so the arrows stay under the thumb.
        arrows = set()
        for _ in range(3):
            arrows.add(me.run("const r = document.querySelector('.snow-page-next').getBoundingClientRect(); return `${Math.round(r.x)},${Math.round(r.y)}`"))
            if page.locator(".snow-page-next").is_enabled():
                page.locator(".snow-page-next").click()
        assert len(arrows) == 1, (width, arrows)
        if phone:
            page.locator("#message-input").focus()
            seen = int(height * .56)
            me.run("""Object.defineProperty(visualViewport, 'height', {value, configurable: true});
                visualViewport.dispatchEvent(new Event('resize')); await wait(150)""", seen)
            whole(me.run(MEASURE, seen))
            me.run("delete visualViewport.height; visualViewport.dispatchEvent(new Event('resize')); document.activeElement.blur(); await wait(480)")


def test_focused_editor_resizes_again_after_a_width_change(visitor):
    me = visitor(phone=True)
    page = preview(me)
    assert me.run("return host.visitCharacter(value)", FENNI)
    page.locator("#arrival-curtain").wait_for(state="hidden")
    me.until("return (await host.logic()).reading.enabled()")
    page.set_viewport_size({"width": 320, "height": 640})
    speak(me, "下雪了。\\n一起走吧。\\n走过小桥。\\n看那边。\\n去公园吧。", "她笑着挥手。")
    field = page.locator("#message-input")
    field.fill("一起出发")
    # Android can preserve focus after paging, rotating or changing split-screen width.
    # Closing the keyboard need not send a second focusin when it opens again.
    for width, height, visible in [(320, 640, 395), (390, 844, 523), (320, 640, 384)]:
        page.set_viewport_size({"width": width, "height": height})
        me.run("""Object.defineProperty(visualViewport, 'height', {value, configurable: true});
            visualViewport.dispatchEvent(new Event('resize')); await wait(100)""", visible)
        assert field.evaluate("n => n === document.activeElement && n.value === '一起出发'")
        assert page.locator("#chat-app").get_attribute("data-keyboard") == "open"
        whole(me.run(MEASURE, visible))
        assert page.locator("#stage-narration").inner_text() == "她笑着挥手。"
        me.run("""delete visualViewport.height;
            visualViewport.dispatchEvent(new Event('resize')); await wait(80)""")


def test_evening_scenes_use_dark_glass_even_in_the_light_theme(visitor):
    me = visitor()
    page = preview(me)
    assert me.run("return host.visitCharacter(value)", FENNI)
    page.locator("#arrival-curtain").wait_for(state="hidden")
    shades = me.run("""host.localPreferences.setItem(host.TONE_KEY, 'light'); host.syncInterfaceTone();
        const out = {}, light = color => { const c = document.createElement('canvas').getContext('2d'); c.fillStyle = color; c.fillRect(0, 0, 1, 1);
          const [r, g, b] = c.getImageData(0, 0, 1, 1).data; return (r * .3 + g * .59 + b * .11) / 255; };
        for (const time of ['day', 'night']) { document.documentElement.dataset.time = time; await wait(40);
          out[time] = ['#stage-speech', '.composer textarea'].map(q => light(getComputedStyle(document.querySelector(q)).color)); }
        return out""")
    assert max(shades["day"]) < .35 and min(shades["night"]) > .75, shades


def test_a_draft_is_measured_again_when_the_phone_turns(visitor, site):
    """The box kept the height of the old width and showed only the last words."""
    me = visitor(phone=True)
    page = preview(me)
    page.set_viewport_size({"width": 430, "height": 860})
    invite(me)
    settled(me, 3)
    field = page.locator(".group-composer .composer-row textarea")
    field.fill("那我们一起去看落日吧，我带相机和毯子")
    heights = []
    for width in (430, 320, 430):
        page.set_viewport_size({"width": width, "height": width * 2})
        me.run("await wait(160)")
        assert field.evaluate("el => el.scrollHeight <= el.clientHeight + 2"), width
        heights.append(field.evaluate("el => el.clientHeight"))
    assert heights[0] == heights[2] < heights[1]


@pytest.mark.parametrize("phone", [True, False])
def test_a_side_panel_reaches_the_edges_and_a_press_beside_it_closes_it(visitor, phone):
    """On a phone it rises over the whole width, with her as well as in a chat. A window that gets narrow gets the shade."""
    me = visitor(phone=phone)
    page = preview(me)
    place = """host.openDrawer(value); await wait(420);
        const r = document.getElementById(value).getBoundingClientRect(), shade = document.elementFromPoint(20, 40);
        return { left: Math.round(r.left), right: Math.round(innerWidth - r.right), bottom: Math.round(innerHeight - r.bottom), shade: shade?.id === 'drawer-scrim' }"""
    for where in ("chat", "face to face"):
        assert me.run(f"return host.{'openCharacter' if where == 'chat' else 'visitCharacter'}(value)", FENNI)
        page.locator("#arrival-curtain").wait_for(state="hidden")
        for panel in ("info-panel", "transcript-panel"):
            page.set_viewport_size({"width": 390, "height": 844} if phone else {"width": 1280, "height": 800})
            seen = me.run(place, panel)
            if phone:
                assert seen == {"left": 0, "right": 0, "bottom": 0, "shade": True}, (where, panel)
            else:
                assert (seen["right"], seen["bottom"], seen["shade"]) == (12, 12, where != "chat"), (where, panel, seen)
                page.set_viewport_size({"width": 1000, "height": 700})
            page.mouse.click(20, 40)
            assert page.locator(f"#{panel}").is_hidden(), (where, panel)
