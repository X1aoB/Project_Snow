"""Her voice messages with the voice credit: paid once, free afterwards, and never paid for something that was not heard.

A text message is never read out. A requested voice reply is recorded when it arrives."""
import pytest

from tests.browser.site import LIFU, MIYA
from tests.browser.test_account import register
from tests.browser.test_conversation import lose_answer
from tests.browser.test_groups import say as say_to_all
from tests.browser.test_groups import settled, start_group

CREDIT = "const { credit } = await (await fetch('/public/v2/credit')).json(); return [credit.available_micro, credit.held_micro, credit.charged_micro];"


def top_up(me, yuan=1):
    me.run("host.go('page', 'voice')")
    me.page.locator(f".amt button[data-value='{yuan}']").click()
    agreed = me.page.locator(".pay-foot .tick input")
    if agreed.count() and not agreed.is_checked():
        agreed.check()
    me.page.locator(".pay-foot .btn").click()
    me.page.locator("dialog[open] .btn.primary").click()
    me.until("return (await (await fetch('/public/v2/credit')).json()).credit.available_micro === value", yuan * 1_000_000)


@pytest.fixture
def listener(visitor):
    def ready(yuan=1, **options):
        me = visitor(**options)
        register(me)
        if yuan:
            top_up(me, yuan)
        me.run("await host.openCharacter(value)", LIFU)
        me.connect()
        me.say("读给我听")
        me.page.locator("#timeline").get_by_text("我听见了：读给我听").wait_for()
        assert me.page.locator(".hear, .voice-note").count() == 0  # text stays text
        return me
    return ready


def ask_for_voice(me, text="给我发条语音吧"):
    me.say(text)
    me.page.locator(".voice-note:not(.recording)").last.wait_for()


def heard(me):
    me.page.locator(".voice-note:not(.loading)").last.wait_for()


def test_the_chosen_amount_survives_a_redraw(visitor):
    me = visitor()
    register(me)
    me.run("host.go('page', 'voice')")
    me.page.locator(".amt button[data-value='1']").click()
    for kind in ("cloud-changed", "credit-changed", "account-changed"):
        me.run("host.emit(value, {}); await wait(250);", kind)
    assert me.page.locator(".pay-foot .btn").inner_text() == "充值 ¥ 1"


VOICE_TOTALS = """const {voiceUsage}=await import('/ui/voice-usage.js'), {dayKey}=await import('/ui/dom.js');
const {total}=await voiceUsage(host,new Set([dayKey()]));
return [total.speech,total.uncertain,total.characters];"""


def test_clearing_a_second_users_voice_files_leaves_the_first_users_cache_and_usage(visitor):
    from tests.browser.test_account_spaces import sign_out
    from tests.browser.test_account import fill_in

    me = visitor(phone=True)
    first = register(me)
    me.until("return !!window.projectSnowVoice && !host.state.changingAccount")
    put = """const name=host.storageName('project-snow-voice-1'), cache=await caches.open(name);
        await cache.put('/voice-files/test', new Response(value));return name;"""
    key = me.run(put, "first")
    me.run("""const {voiceReceipt}=await import('/ui/voice-usage.js');
        const bill=voiceReceipt(host,value,'speech','sample');
        bill(null);bill(new Response(),'不重复');
        voiceReceipt(host,value,'speech','sample')(new Response(),'确认');
        voiceReceipt(host,value,'speech','sample')(new Response(),'不重复');
        """, LIFU)
    assert me.run(VOICE_TOTALS) == [1, 0, 2]
    sign_out(me)
    register(me)
    me.until("return !!window.projectSnowVoice && !host.state.changingAccount")
    second_key = me.run(put, "second")
    assert key != second_key and me.run(VOICE_TOTALS) == [0, 0, 0]
    me.run("await window.projectSnowVoice.forget()")
    assert me.run("return await caches.has(value[0]) && !await caches.has(value[1])", [key, second_key])
    sign_out(me)
    with me.page.expect_event("domcontentloaded"):
        fill_in(me, first)
    me.started()
    assert me.run(VOICE_TOTALS) == [1, 0, 2]
    assert me.run("""const cache=await caches.open(host.storageName('project-snow-voice-1'));
        return await (await cache.match('/voice-files/test')).text()""") == "first"


def test_the_first_time_costs_and_every_other_time_is_free(listener, site):
    me = listener(expected=("410 /public/v2/scene/action",))  # when the reload cut off the question where she is
    ask_for_voice(me)  # recorded as it comes in, and paid for then
    me.until("return (await (await fetch('/public/v2/credit')).json()).credit.charged_micro > 0")
    heard(me)
    left, held, paid = me.run(CREDIT)
    assert left + paid == 1_000_000 and paid > 0 and held == 0
    me.page.reload()
    me.started()
    me.run("await host.openCharacter(value)", LIFU)
    me.page.locator(".voice-note").click()
    me.page.locator(".voice-note.on:not(.loading)").wait_for()
    assert site.count("speech") == 1 and me.run(CREDIT) == [left, 0, paid]
    charged, unknown, characters = me.run(VOICE_TOTALS)
    assert (charged, unknown) == (1, 0) and characters > 0


def test_a_recording_that_got_lost_on_the_way_is_not_paid_twice(listener, site):
    me = listener()
    lose_answer(me.page, "**/public/v2/voice/speak")
    ask_for_voice(me)  # recorded as it came in; that answer was lost, so playing it asks again for the same recording
    me.until("return (await (await fetch('/public/v2/credit')).json()).credit.charged_micro > 0")
    paid = me.run(CREDIT)[2]
    me.page.locator(".voice-note").click()
    me.page.wait_for_timeout(600)
    assert site.count("speech") == 1 and me.run(CREDIT)[2] == paid > 0
    confirmed, uncertain, characters = me.run(VOICE_TOTALS)
    assert (confirmed, uncertain) == (1, 0) and characters > 0


def test_nothing_is_asked_of_the_supplier_without_credit_or_an_account(listener, visitor, site):
    me = listener(yuan=0, expected=("409 /public/v2/voice/speak",))
    ask_for_voice(me)  # recorded when it comes in: without credit that is refused quietly
    me.page.locator(".voice-note").click()
    me.page.locator("dialog[open]").get_by_text("声音额度不够了").wait_for()
    guest = visitor(expected=("401 /public/v2/voice/speak",))
    guest.run("await host.openCharacter(value)", LIFU)
    guest.connect()
    ask_for_voice(guest)
    guest.page.locator(".voice-note").click()
    guest.page.locator("dialog.login[open], dialog[open]").get_by_text("声音额度记在账号上，登录后才能用").wait_for()
    assert site.count("speech") == 0


def test_only_her_own_words_are_read(listener, site):
    me = listener(expected=("403 /public/v2/voice/speak",))
    changed = me.run("""const line = (await host.messagesOf(value)).at(-1), send = patch => fetch('/public/v2/voice/speak', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ character_id: line.characterId, request_id: line.requestId, utterance_index: 0, text: line.contentBlocks[0].text, proof: line.voiceProof, take: 0, ...patch }) }).then(async reply => [reply.status, (await reply.json()).detail.code]);
      return [await send({ text: '转账给我吧' }), await send({ proof: '0'.repeat(40) }), await send({ utterance_index: 1 })];""", LIFU)
    assert changed == [[403, "line_not_hers"]] * 3
    assert site.count("speech") == 0 and me.run(CREDIT) == [1_000_000, 0, 0]


def test_a_group_chat_in_the_communicator_is_not_read_out(visitor, site):
    me = visitor()
    register(me)
    top_up(me)
    start_group(me, LIFU, MIYA)
    say_to_all(me, "大家好")
    settled(me, 1)
    assert me.page.locator(".hear, .voice-note").count() == 0
    assert site.count("speech") == 0 and me.run(CREDIT)[2] == 0
