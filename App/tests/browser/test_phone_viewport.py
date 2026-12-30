"""Both browser keyboard models keep the same actor framing above the editor."""
from pathlib import Path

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


def test_narrow_group_voice_while_picture_styles_are_pending(visitor):
    me = visitor(phone=True)
    p = prepare(me, 320, 700)
    choose(me)
    held = []
    p.route("**/ui/chat-image*.css*", lambda route: held.append(route))
    try:
        with p.expect_request("**/ui/chat-image*.css*"):
            start_group(me, LIFU, FENNI)
        p.locator(".group-voice").click()
        field = p.locator(".group-composer").get_by_role("textbox", name="输入消息")
        assert len(held) == 1
        assert_fits(field, 673)
        field.fill("草稿保留")
    finally:
        for route in held:
            route.continue_()
    p.locator(".group-composer .photo-input").wait_for()
    assert field.input_value() == "草稿保留"
    assert p.locator(".group-voice").get_attribute("aria-pressed") == "true"
    field.fill("")
    assert_fits(field, 673)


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
        visualViewport.dispatchEvent(new Event('resize'));
        if(document.querySelector('#chat-app').style.getPropertyValue('--visible-height')!=='335px')
            throw Error('editor still behind the keyboard until the next animation frame');""")
    assert_fits(field,356)
    field.fill("一行\n两行\n三行")
    assert field.evaluate("""el=>{
        const s=getComputedStyle(el),box=el.getBoundingClientRect(),
          use=el.clientHeight-parseFloat(s.paddingTop)-parseFloat(s.paddingBottom),
          button=el.form.querySelector('.csend'),b=button.getBoundingClientRect();
        return box.bottom<=357 && Math.abs(use-2*parseFloat(s.lineHeight))<=2 && b.bottom<=357
          && button.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2));
    }""")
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


@pytest.mark.parametrize("width,height,available", [(320, 700, 252), (390, 844, 397), (740, 360, 230)])
def test_gathering_keeps_both_drafts_and_page_controls_above_the_keyboard(visitor, width, height, available):
    me = visitor(phone=True)
    page = prepare(me, width, height)
    me.run("await (await host.logic()).reading.setPreferences({textSpeed:'instant', autoDelay:'short'})")
    invite(me)
    settled(me, 3)
    page.locator(".round-meter", has_text="本轮发言结束").wait_for(timeout=15000)
    form = page.locator(".group-composer")
    field = form.get_by_role("textbox", name="输入消息")
    text, action = "等一下，我去拿杯子", "回过头来，轻轻地点了点头"
    field.fill(text)
    form.locator(".audience-button").tap()
    picker = page.get_by_role("dialog", name="对她说")
    for name in ("里芙", "芬妮"):
        picker.get_by_role("button", name=name, exact=True).click()
    picker.get_by_role("button", name="选好了").click()
    me.run("""const {reading}=await host.logic(), key=host.newId();
        const lead="她掀起窗帘，笑着转过头来。".repeat(4), speech="今天的风筝差点飞到窗前。".repeat(14);
        document.getElementById("stage-narration").textContent=lead;
        if(!reading.present({key,lead,animate:false,message:{id:key,characterId:value,
            contentBlocks:[{type:"action",text:lead},{type:"speech",text:speech}]}}))
            throw Error("presentation")""", MIYA)
    field.focus()
    me.run("""Object.defineProperty(visualViewport,'height',{value,configurable:true});
        visualViewport.dispatchEvent(new Event('resize'));await wait(160)""", available)

    def check(extra):
        assert me.run("""const {toast}=await import('/ui/dom.js'); toast('短提示不应挡住动作');
            await wait(150);
            const get=k=>document.querySelector(k), rect=k=>get(k).getBoundingClientRect(),
                form='.group-composer ', say=form+'.composer-row textarea', hint=rect('#toast'),
                name=rect('#stage-speaker'), body=rect('.snow-page'), action=rect('#stage-narration'),
                meter=rect('.snow-page-meter'), editor=rect(say);
            return (hint.bottom<=name.top || hint.right<=name.left) && name.top>=36 &&
                action.width>=24 && action.bottom<=body.top+1 &&
                body.height>=parseFloat(getComputedStyle(get('.snow-page')).lineHeight)-.5 &&
                body.bottom<=meter.top+1 && meter.bottom<=editor.top &&
                get(form).scrollWidth<=get(form).clientWidth+1 &&
                [say,form+'.csend','#stage-action-more','.snow-page-prev','.snow-page-next',...value.extra]
                  .every(k=>{ const b=rect(k); return b.bottom<=value.bottom && b.top>=36 && b.width>=28 &&
                    get(k).contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)); })
        """, {"bottom": available, "extra": extra})

    check([".group-composer .audience-button", ".group-composer .photo-input"])
    form.get_by_role("button", name="动作或神态").tap()
    gesture = form.locator("#group-action")
    gesture.fill(action)
    check(["#group-action", ".group-composer .action-composer button"])
    count = page.locator(".snow-page-count")
    current, pages = map(int, count.inner_text().split("/"))
    assert 1 <= current <= pages and pages > 1
    step = -1 if current > 1 else 1
    page.locator(".snow-page-prev" if step < 0 else ".snow-page-next").tap()
    assert gesture.evaluate("el => el === document.activeElement")
    assert count.inner_text() == f"{current + step} / {pages}"
    assert field.input_value() == text and gesture.input_value() == action
    assert gesture.bounding_box()["x"] + gesture.bounding_box()["width"] < field.bounding_box()["x"]
    form.get_by_role("button", name="收起动作").tap()
    check([".group-composer .audience-button"])
    assert field.input_value() == text and gesture.input_value() == action
    me.run("delete visualViewport.height;visualViewport.dispatchEvent(new Event('resize'));await wait(160)")
    assert form.locator(".draft-chips .chip").count() == 2
    assert form.locator(".draft-chips").is_visible()


@pytest.mark.parametrize("mode", ["message", "group", "face", "gathering"])
def test_android_skin_preserves_one_full_ime_line_and_the_caret(visitor, site, mode):
    me = visitor(phone=True)
    page = prepare(me, 320, 640)
    if mode == "gathering":
        me.run("await (await host.logic()).reading.setPreferences({textSpeed:'instant',autoDelay:'short'})")
        invite(me)
        settled(me, 3)
        page.locator(".round-meter", has_text="本轮发言结束").wait_for(timeout=15000)
    elif mode == "face":
        assert me.run("return host.visitCharacter(value)", FENNI)
        page.locator("#arrival-curtain").wait_for(state="hidden")
    elif mode == "group":
        start_group(me, LIFU, FENNI)
    else:
        me.run("await host.openCharacter(value)", LIFU)

    # Android links its own stylesheet after the web bundle. Include both
    # rules that set vertical padding, plus the real native safe-area math.
    css = Path(__file__).resolve().parents[2] / "mobile/android/app/src/release/assets/phone.css"
    page.route("**/__snow_android/13/phone.css",
               lambda route: route.fulfill(content_type="text/css", path=css))
    me.run("""const root=document.documentElement; root.dataset.snowPhone='android';
        root.style.removeProperty('--safe-t');root.style.removeProperty('--safe-b');
        root.style.setProperty('--phone-top','36px');root.style.setProperty('--phone-bottom','18px')""")
    page.add_style_tag(url="/__snow_android/13/phone.css")
    grouped = mode in ("group", "gathering")
    field = page.locator(".group-composer .composer-row textarea" if grouped else "#message-input")
    field.fill("一起出发")
    before = len(site.spent)
    me.run("""const root=document.documentElement;root.dataset.phoneTyping='';
        root.style.setProperty('--phone-ime','243px');
        dispatchEvent(new Event('resize'));await wait(170)""")
    assert page.locator("#chat-app").get_attribute("data-keyboard") == "open"

    def measure(editor):
        return editor.evaluate("""el=>{
            const s=getComputedStyle(el),b=el.getBoundingClientRect(),btn=el.form.querySelector('.csend'),
                send=btn.getBoundingClientRect(),line=parseFloat(s.lineHeight),
                padding=parseFloat(s.paddingTop)+parseFloat(s.paddingBottom);
            return {height:el.clientHeight, padding, line, top:el.scrollTop,
                extra:el.scrollHeight-el.clientHeight,
                end:el===document.activeElement && el.selectionEnd===el.value.length,
                visible: b.bottom<=397 && send.bottom<=397 && b.top>=36 && send.top>=36 &&
                    btn.contains(document.elementFromPoint(send.x+send.width/2,send.y+send.height/2))};
        }""")

    short = measure(field)
    assert short["end"] and short["visible"], short
    assert short["height"] - short["padding"] >= short["line"] - 1, short
    assert short["extra"] <= 1 and short["top"] <= 1, short
    draft = "刚才我想说\n" * 8 + "最后一行"
    field.fill(draft)
    field.dispatch_event("compositionstart")
    me.run("dispatchEvent(new Event('resize'));await wait(120)")
    long = measure(field)
    assert long["end"] and long["visible"] and long["padding"] == 0, long
    assert long["extra"] > 0 and abs(long["top"] - long["extra"]) <= 2, long
    field.dispatch_event("compositionend")
    me.run("""const root=document.documentElement;delete root.dataset.phoneTyping;
        root.style.removeProperty('--phone-ime');dispatchEvent(new Event('resize'));await wait(150)""")
    assert not page.locator("#chat-app").get_attribute("data-keyboard")
    assert field.input_value() == draft and len(site.spent) == before


@pytest.mark.parametrize("group", [False, True])
def test_long_ime_draft_stays_editable_through_toolbar_and_keyboard_changes(visitor, site, group):
    me = visitor(phone=True)
    page = prepare(me, 360, 800)
    if group:
        start_group(me, LIFU, FENNI)
    else:
        me.run("await host.openCharacter(value)", LIFU)
    field = page.locator(".group-composer .composer-row textarea" if group else "#message-input")
    field.focus()
    draft = "刚才想说的事情\n" * 8 + "最后一行"
    field.fill(draft)
    field.dispatch_event("compositionstart")
    for height, offset in ((320, 15), (298, 39), (409, 7), (271, 5)):
        assert field.evaluate("""(el,[height,offsetTop])=>{
            Object.defineProperties(visualViewport, {
                height:{value:height,configurable:true},offsetTop:{value:offsetTop,configurable:true}});
            visualViewport.dispatchEvent(new Event('resize'));
            el.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',isComposing:true,bubbles:true}));
            el.dispatchEvent(new InputEvent('input',{isComposing:true,bubbles:true}));
            const s=getComputedStyle(el), box=el.getBoundingClientRect(),
              button=el.form.querySelector('.csend'), b=button.getBoundingClientRect();
            return el===document.activeElement && el.scrollHeight>el.clientHeight
              && parseFloat(s.borderTopWidth)>0 && parseFloat(s.borderBottomWidth)>0
              && box.height >= parseFloat(s.lineHeight)+16 && box.top>=offsetTop
              && box.bottom<=height+offsetTop && b.bottom<=height+offsetTop
              && button.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2));
        }""", [height, offset])
    field.dispatch_event("compositionend")
    # A webview can expose an overlay and a matching visual viewport at once.
    # Apply it once, and ignore the Android-only value on an ordinary page.
    assert me.run("""const root=document.documentElement,
        height=()=>document.querySelector('#chat-app').style.getPropertyValue('--visible-height');
        root.dataset.snowPhone='android';root.style.setProperty('--phone-ime','490px');
        Object.defineProperty(visualViewport,'height',{value:310,configurable:true});
        dispatchEvent(new Event('resize'));
        const sizes=[height()];
        delete visualViewport.height;dispatchEvent(new Event('resize'));sizes.push(height());
        delete root.dataset.snowPhone;dispatchEvent(new Event('resize'));
        sizes.push(document.querySelector('#chat-app').dataset.keyboard || '');
        return sizes""") == ["310px", "310px", ""]
    assert field.input_value() == draft
    assert not site.spent


def test_no_field_is_small_enough_for_safari_to_enlarge_the_page(visitor):
    """Safari enlarges the whole page when the text of a focused field is smaller than 16px."""
    me = visitor(phone=True)
    me.scene_settled()
    seen, small = me.run("""host.state.featurePreferences.viewPreferences = {textSize: 'normal'}; host.syncReadingSize();
        const seen = [], small = [];
        const look = where => { for (const field of document.querySelectorAll('input, textarea, select')) {
          if (['checkbox', 'radio', 'range', 'hidden', 'file'].includes(field.type) || !field.getClientRects().length) continue;
          const name = where + ' ' + (field.id || field.getAttribute('aria-label') || field.placeholder);
          seen.push(name);
          if (parseFloat(getComputedStyle(field).fontSize) < 16) small.push(name);
        } };
        host.go('list'); await wait(250); look('list');
        await host.openCharacter(value); await wait(250); look('chat');
        for (const page of ['favorites', 'account', 'line']) { host.go('page', page); await wait(450); look(page); }
        return [seen, small]""", LIFU)
    assert not small
    assert len(seen) >= 3, seen


@pytest.mark.parametrize("phone", [True, False])
def test_a_focused_control_never_stays_under_a_fixed_bar(visitor, phone):
    """The keyboard scrolls a page only as far as it must, so a bar that stays in place needs room of its own.

    WebKit does not scroll at all for a control inside the scroller, even one under a bar. There the room counts
    only when the control was outside. Safari's Tab key passes over buttons by default, so few people can meet it.
    """
    me = visitor(phone=phone)
    me.scene_settled()
    me.page.locator("#home-surface .circle-home").wait_for()  # It comes last and moves what stands below it.
    size = dict(width=390, height=700) if phone else dict(width=1024, height=600)
    me.page.set_viewport_size(size)
    me.until("return innerHeight === value", size["height"])  # The page hears of its new size a little later.
    seen, covered = me.run("""const seen = [], covered = [];
        await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));
        const under = el => {
          const r = el.getBoundingClientRect(), hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
          return hit && !hit.contains(el) && !el.contains(hit) && !el.closest('label')?.contains(hit);
        };
        const stays = el => navigator.vendor.startsWith('Apple') && el.getBoundingClientRect().top >= 0 && el.getBoundingClientRect().bottom <= innerHeight;
        const look = async where => {
          const all = [...document.querySelectorAll(where === 'home' ? '#home-surface button, #home-surface a[href]' : '.pbody :is(button, a[href], input, select)')];
          for (const el of [...all, ...all.reverse()]) {
            const left = stays(el);
            el.focus();
            await wait(0);
            for (let n = 0; !left && n < 12 && under(el); n++) await wait(25); // WebKit scrolls to a focused control a little later.
            if (document.activeElement !== el || !el.offsetWidth) continue;
            const name = where + ' ' + (el.getAttribute('aria-label') || el.innerText || el.type).trim();
            seen.push(name);
            if (!left && under(el)) covered.push(name);
          }
        };
        await look('home');
        for (const page of value) { host.go('page', page); await wait(450); await look(page); }
        return [seen, covered]""", ["account", "chat", "about"])
    assert len(seen) > 60, seen
    assert not covered
