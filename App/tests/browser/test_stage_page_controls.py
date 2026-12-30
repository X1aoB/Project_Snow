"""A spoken page is the same page before and after audio end and archive refresh."""
import pytest

from tests.browser.site import FENNI
from tests.browser.test_preview_feedback import preview, running_site, shot  # noqa: F401


def open_stage(me, width, height, *, manual):
    page = preview(me)
    page.set_viewport_size({"width": width, "height": height})
    assert me.run("return host.visitCharacter(value)", FENNI)
    page.locator("#arrival-curtain").wait_for(state="hidden")
    me.until("return (await host.logic()).reading.enabled()")
    me.run("""const logic=await host.logic();
        logic.reading.setAuto(true);
        host.state.featurePreferences.viewPreferences={textSize:'larger'};
        host.syncReadingSize();
        await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
        const speech='今天的风筝差点飞到窗前。她们说，雨停了还想再去一次。'.repeat(6),
          lead='她掀起窗帘，指着对面树梢上缠住的线，笑着转过头来。'.repeat(3),
          key=host.newId(), track={waiting:false,started:true,done:false,position:2,stops:0,
            skip(){this.stops++;this.done=true;},offset(t){return this.done?t.length:this.position;}};
        document.getElementById('stage-narration').textContent=lead;
        window.demoLine = {track,lead,speech,key};
        const ok=logic.reading.present({message:{id:key,characterId:host.state.selected,contentBlocks:[
            {type:'action',text:lead},{type:'speech',text:speech}]}, lead, key, animate:true, track});
        if(!ok) throw Error('not presented');
        if(!value) track.done=true;""", manual)
    page.locator(".snow-page-next").wait_for()
    me.run("""const {toast}=await import('/ui/dom.js');toast('暂时的提示不该挡住按钮');""")
    return page


def assert_controls(page):
    assert page.locator(".snow-page-meter").evaluate("""meter => {
        const menu=document.querySelector('#stage-quick-menu').getBoundingClientRect();
        const narration=document.querySelector('#stage-narration'),
            speech=document.querySelector('.snow-page');
        const status=document.getElementById('toast'), rect=status.getBoundingClientRect();
        const box=meter.getBoundingClientRect();
        if (!status.hidden && rect.right>box.left && rect.left<box.right &&
            rect.bottom>box.top && rect.top<box.bottom)
          return false;
        if (narration.textContent!==demoLine.lead || narration.clientHeight<15 ||
            speech.scrollHeight>speech.clientHeight+1 || speech.scrollWidth>speech.clientWidth+1 ||
            meter.getBoundingClientRect().right>menu.left+1) return false;
        return [...meter.querySelectorAll('button')].every(button=>{
            const r=button.getBoundingClientRect();
            return r.width>=44 && r.height>=44 && r.bottom<=innerHeight && r.left>=0 && r.right<=innerWidth
              && button.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
        })
    }""")


@pytest.mark.parametrize("size", [(320, 640), (390, 844), (740, 360)])
def test_finished_audio_never_rewinds_to_action_and_controls_survive_refresh(visitor, size):
    me = visitor(phone=True)
    page = open_stage(me, *size, manual=False)
    me.until("return !(await host.logic()).reading.active()")
    count = page.locator(".snow-page-count")
    prev, after = page.locator(".snow-page-prev"), page.locator(".snow-page-next")
    last, total = map(int, count.inner_text().split("/"))
    assert last == total and total > 2
    assert prev.is_enabled() and not after.is_enabled()
    assert_controls(page)
    shot(me, f"stage-final-{size[0]}")
    me.run("""host.emit('history-changed',{fromCloud:true,keepStage:true});await wait(120)""")
    prev.tap()
    assert count.inner_text() == f"{last-1} / {total}"
    assert_controls(page)
    page.locator("#stage-action-more").tap()
    assert page.locator("dialog[open] .stage-action-copy").inner_text() == me.run("return demoLine.lead")
    page.locator("dialog[open] .sheet-head button").tap()
    after.tap()
    assert count.inner_text() == f"{last} / {total}"
    assert me.run("return demoLine.track.stops") == 0
    assert me.run("""const shown=document.querySelector('.snow-page').textContent;
                    return !!shown && demoLine.speech.endsWith(shown)""")


@pytest.mark.parametrize("width,height,available", [
    (320, 640, 252), (390, 844, 267), (740, 360, 230)
])
def test_largest_type_above_ime_keeps_a_real_line_and_both_arrows(visitor, width, height, available):
    me = visitor(phone=True)
    page = open_stage(me, width, height, manual=False)
    me.until("return !(await host.logic()).reading.active()")
    field = page.locator("#message-input")
    field.fill("把这个写在这里")
    me.run("""document.documentElement.style.setProperty('--safe-t','36px');
        Object.defineProperties(visualViewport, {
           height:{value:value,configurable:true}, offsetTop:{value:0,configurable:true}
        });
        visualViewport.dispatchEvent(new Event('resize'));
        await wait(200);
        const {toast}=await import('/ui/dom.js');toast('临时提示也要给动作让出位置')""", available)
    assert_controls(page)
    index, pages = map(int, page.locator(".snow-page-count").inner_text().split("/"))
    assert 1 < index == pages < 30
    assert me.run("""const get=key=>document.querySelector(key);
        const box=key=>get(key).getBoundingClientRect();
        const action=box('#stage-narration'), name=box('#stage-speaker'),
            text=box('.snow-page'), hint=box('#toast'), meter=box('.snow-page-meter'),
            more=box('#stage-action-more'), send=box('#send-message');
        return text.height>=parseFloat(getComputedStyle(get('.snow-page')).lineHeight)-.5 &&
            name.right<=action.left && action.right<=more.left && action.bottom<=text.top+1 &&
            text.bottom<=meter.top+1 && meter.bottom<=box('#message-input').top &&
            box('#message-input').bottom<=value && send.bottom<=value &&
            (hint.bottom<=name.top || hint.right<=name.left) &&
            get('#stage-action-more').contains(
                document.elementFromPoint(more.x+more.width/2,more.y+more.height/2)) &&
            get('#send-message').contains(document.elementFromPoint(send.x+send.width/2,send.y+send.height/2))
    """, available)
    page.locator(".snow-page-prev").tap()
    # Pause beyond the 420 ms editor-blur grace. Flipping should not dismiss
    # the IME or repaginate the same text against the full screen.
    me.run("await wait(550)")
    assert field.evaluate("el => el === document.activeElement")
    assert page.locator("#chat-app").get_attribute("data-keyboard") == "open"
    assert_controls(page)
    assert page.locator(".snow-page-count").inner_text() == f"{index-1} / {pages}"
    assert len(page.locator(".snow-page").inner_text()) > 1
    page.locator(".snow-page-next").tap()
    assert page.locator(".snow-page-count").inner_text() == f"{index} / {pages}"
    assert field.evaluate("el => el === document.activeElement")
    assert field.input_value() == "把这个写在这里"
    me.run("""delete visualViewport.height;delete visualViewport.offsetTop;
        visualViewport.dispatchEvent(new Event("resize"));await wait(180)""")
    assert me.run("return demoLine.speech.endsWith(document.querySelector('.snow-page').textContent)")


def test_manual_turn_during_speech_stays_on_selected_page_without_charging_again(visitor, site):
    me = visitor(phone=True)
    page = open_stage(me, 360, 800, manual=True)
    before = len(site.spent)
    count = page.locator(".snow-page-count")
    assert count.inner_text().startswith("1 / ")
    page.locator(".snow-page-next").tap()
    assert count.inner_text().startswith("2 / ")
    selected = page.locator(".snow-page").inner_text()
    me.run("demoLine.track.done=true;await wait(1800)")
    assert count.inner_text().startswith("2 / ") and page.locator(".snow-page").inner_text() == selected
    page.locator(".snow-page-prev").tap()
    assert count.inner_text().startswith("1 / ")
    page.locator("#stage-dialogue").press("ArrowRight")
    assert count.inner_text().startswith("2 / ")
    assert_controls(page)
    assert me.run("return demoLine.track.stops===0")
    assert len(site.spent) == before


def test_the_keyboard_turns_pages_without_a_press_on_the_words_first(visitor):
    """On a computer the empty message box keeps the focus after sending, so the page keys must work from there."""
    me = visitor()
    page = open_stage(me, 1280, 800, manual=True)
    at = lambda index: me.until("return document.querySelector('.snow-page-count').textContent.startsWith(value)", f"{index} / ")
    me.run("document.activeElement.blur()")
    page.keyboard.press("PageDown")
    at(2)
    page.keyboard.press("ArrowLeft")
    at(1)
    field = page.locator("#message-input")
    field.focus()
    page.keyboard.press("ArrowRight")
    at(2)
    field.fill("等等")  # Now the keys belong to the words being written.
    field.evaluate("el => el.setSelectionRange(1, 1)")
    page.locator(".snow-page-prev").click()
    at(1)
    page.locator(".snow-page-next").click()
    at(2)
    assert field.evaluate("""el => el === document.activeElement &&
        el.selectionStart === 1 && el.selectionEnd === 1""")
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("PageUp")
    page.keyboard.press("Control+k")
    page.locator("#chat-app.communicator-open").wait_for()
    me.until("return document.activeElement.id === 'character-search'")
    page.keyboard.press("ArrowLeft")
    me.run("await wait(200)")
    at(2)
