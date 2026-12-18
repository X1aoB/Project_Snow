"""Both browser keyboard models keep the same actor framing above the editor."""
import pytest

from tests.browser.site import FENNI, LIFU, MIYA
from tests.browser.test_gathering_dialogue import invite
from tests.browser.test_groups import settled, start_group
from tests.browser.test_preview_feedback import preview
from tests.browser.test_preview_voices import choose, running_site  # noqa: F401


def prepare(me, width, height):
    page = preview(me)
    page.set_viewport_size(dict(width=width, height=height))
    me.run("""document.documentElement.style.setProperty('--safe-b','27px');
        document.documentElement.style.setProperty('--safe-t','36px');
        document.documentElement.style.setProperty('--safe-l','8px');
        document.documentElement.style.setProperty('--safe-r','8px');
        host.state.featurePreferences.viewPreferences={textSize:'larger'};
        host.syncReadingSize();
        await wait(100)""")
    return page


def assert_fits(field, visible_bottom):
    assert field.get_attribute("placeholder") == "发点什么"
    result = field.evaluate("""(el, bottom) => {
        const s=getComputedStyle(el),rect=el.getBoundingClientRect(),form=el.closest('form'),
          room=el.clientWidth-parseFloat(s.paddingLeft)-parseFloat(s.paddingRight),
          line=el.clientHeight-parseFloat(s.paddingTop)-parseFloat(s.paddingBottom),
          ctx=document.createElement('canvas').getContext('2d');
        ctx.font=s.fontSize+' '+s.fontFamily;
        return [rect.bottom <= bottom+1, rect.left >= 8, rect.right <= innerWidth-8,
          form.scrollWidth<=form.clientWidth+1, line>=parseFloat(s.lineHeight)-1,
          !el.value && ctx.measureText(el.placeholder).width<=room+1, el.scrollHeight<=el.clientHeight+2];
    }""",visible_bottom)
    assert all(result), (result,field.evaluate("""el => [el.clientWidth,el.scrollHeight,el.clientHeight,
        ...[...el.closest('.composer-row').children].map(b=>b.clientWidth)]"""))


@pytest.mark.parametrize("width,height",[(320,700),(360,800),(393,852),(430,932)])
def test_group_field_clears_keyboard_and_safe_area_with_voice_button(visitor,site,width,height):
    me = visitor(phone=True)
    p = prepare(me,width,height)
    choose(me)
    start_group(me,LIFU,FENNI)
    field = p.locator(".group-composer").get_by_role("textbox",name="输入消息")
    assert p.locator(".group-voice").is_visible()
    assert_fits(field,height-27)
    field.focus()
    # When the browser shrinks only visualViewport, the layout viewport
    # stays full size and offsetTop includes automatic focus scrolling.
    me.run("""Object.defineProperties(visualViewport,{
        height:{value:335, configurable:true},offsetTop:{value:21, configurable:true}});
        visualViewport.dispatchEvent(new Event('resize'));await wait(100)""")
    assert_fits(field,356)
    field.fill("一行\n两行\n三行")
    me.run("""delete visualViewport.height;delete visualViewport.offsetTop;
        visualViewport.dispatchEvent(new Event('resize'));document.activeElement.blur();await wait(120)""")
    assert field.input_value() == "一行\n两行\n三行"
    assert field.bounding_box()["y"] > height-230


@pytest.mark.parametrize("width,height",[(320,700),(390,844)])
def test_gathering_actor_stays_framed_through_repeated_keyboard_resizes(visitor,site,width,height):
    me = visitor(phone=True)
    p = prepare(me,width,height)
    me.run("""host.characterById(value).display_name='胧嫣';
        await (await host.logic()).reading.setPreferences({textSpeed:'instant',autoDelay:'short'})""", MIYA)
    invite(me)
    settled(me,3)
    p.locator(".round-meter",has_text="本轮发言结束").wait_for(timeout=15000)
    field = p.locator(".group-composer").get_by_role("textbox",name="输入消息")
    plate = p.locator("#stage-speaker")
    assert plate.text_content()=="胧嫣"
    assert plate.evaluate("""el=> {const r=el.getBoundingClientRect(),t=document.createRange();
      t.selectNodeContents(el);const m=t.getBoundingClientRect();
      return m.height<=r.height&&m.left>=r.left&&m.right<=r.right&&m.top>=r.top&&m.bottom<=r.bottom}""")
    assert_fits(field,height-27)
    actors = p.locator(".gathering-actors")
    before = actors.bounding_box()
    field.focus()
    for current in (height-155,390,360,height-155,height):
        p.set_viewport_size(dict(width=width,height=current))
        me.run("await wait(85)")
        assert abs(actors.bounding_box()["height"]-before["height"])<2
        assert abs(actors.bounding_box()["y"]-before["y"])<2
        assert_fits(field,current)
    field.blur()
    me.run("await wait(160)")
    assert abs(actors.bounding_box()["height"]-before["height"])<2
    assert not p.locator("#chat-app").get_attribute("data-keyboard")
