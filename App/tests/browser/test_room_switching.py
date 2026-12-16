"""An earlier scene or history read must not determine who is on screen."""
import pytest

from tests.browser.site import FENNI, LIFU, MIYA
from tests.browser.test_account import talk
from tests.browser.test_groups import start_group


@pytest.mark.parametrize("phone",[True,False])
def test_switch_with_a_slow_position_and_a_late_group_read(visitor, phone):
    me = visitor(phone=phone)
    page = me.page
    me.scene_settled()
    page.add_init_script("""const fetchNative=window.fetch;
        window.fetch=async (url,options)=>{
            if(window.holdNext && !window.held && /\\/(scene\\/action|presence\\/resolve)$/.test(String(url))){
                window.held=true;
                const result = await fetchNative(url, options);
                await new Promise(resolve => window.releaseScene = resolve);
                return result;
            }
            return fetchNative(url,options);
        };
        """)
    page.reload()
    me.scene_settled()
    talk(me, FENNI, "先喝热茶")
    talk(me, LIFU, "读完这本书")
    start_group(me, LIFU, MIYA)
    group = me.run("return host.groups().selectedId")
    field = page.locator(".group-composer textarea[aria-label]").first
    field.fill("留给两个人的草稿")
    me.run("""window.holdNext=true;
        void host.openCharacter(value);""",FENNI)
    me.until("return !!window.releaseScene")
    assert me.run("return host.state.selected===value && !host.groups().visible",FENNI)
    assert "芬妮" in page.locator("#chat-title").text_content()
    assert "先喝热茶" in page.locator("#timeline").text_content()
    assert "读完这本书" not in page.locator("#timeline").text_content()
    assert page.locator("#message-input").input_value() == ""
    page.locator("#message-input").fill("只给芬妮的草稿")
    # A hot group is available without rescanning every message in storage.
    assert me.run("""const store=host.groups().client.store, state=store.state.bind(store);
        store.state=async (...args)=>{await new Promise(resolve=>window.releaseRead=resolve);return state(...args)};
        window.restoreStore=()=>{store.state=state;window.releaseRead?.()};
        void host.openGroup(value);
        await new Promise(requestAnimationFrame);
        return host.groups().selectedId===value;""",group)
    assert field.input_value() == "留给两个人的草稿"
    me.run("window.releaseScene(); window.restoreStore()")
    me.until("return !host.busy()")
    assert me.run("return host.groups().selectedId===value",group)
    assert field.input_value() == "留给两个人的草稿"
    me.run("await host.openCharacter(value)", FENNI)
    assert page.locator("#message-input").input_value() == "只给芬妮的草稿"
    assert me.run("""await Promise.all(value.map(id => host.openCharacter(id)));
        return host.state.selected === value.at(-1) && !host.groups().visible;""",[MIYA,FENNI,LIFU])
    assert "里芙" in page.locator("#chat-title").text_content()
    assert "读完这本书" in page.locator("#timeline").text_content()
