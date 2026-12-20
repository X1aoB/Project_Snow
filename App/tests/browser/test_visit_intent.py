"""Exercise the public entry points through the real scene, ticket and model pipeline."""
import json

import httpx
import pytest

from backend.snow_app.public_service import PublicChatService
from tests.browser.site import FENNI, LIFU, NAMES


@pytest.fixture
def model(site, monkeypatch):
    """Stub only model transport. Count actual calls independently from HTTP arrival attempts."""
    calls = []

    def answer(request):
        payload = json.loads(request.content)
        prompt = json.loads(payload["messages"][-1]["content"])
        calls.append(prompt["conversation_context"]["turns"])
        text = f"见到你了，第{len(calls)}次。"
        output = json.dumps({"answer": text, "content_blocks": [{"type": "speech", "text": text}],
                             "state_updates": [], "used_document_ids": [], "used_relation_candidate_ids": [],
                             "interaction_decision": None, "memory_candidates": [], "confidence": "medium"})
        usage = {"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60}
        if payload.get("stream"):
            chunks = [{"choices": [{"index": 0, "delta": {"content": output}, "finish_reason": None}]},
                      {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": usage}]
            events = "".join("data: " + json.dumps(c) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=events)
        return httpx.Response(200, json={"choices": [{"message": {"content": output}, "finish_reason": "stop"}],
                                         "usage": usage})

    svc = site.app.state.chat_service
    monkeypatch.setattr(svc, "chat", PublicChatService.chat.__get__(svc))
    with httpx.Client(transport=httpx.MockTransport(answer), trust_env=False) as client:
        monkeypatch.setattr(svc.mvp, "_model_http_client", client)
        yield calls


def home(me):
    me.scene_settled()
    me.connect()
    me.run("host.renderHome()")
    me.page.locator(".spotlight [data-tour=visit]").wait_for()


def stage(me):
    me.until("""return !host.busy() && location.hash === '#chat' && host.currentThread()?.channel === 'in_person'
        && document.getElementById('chat-app').dataset.channel === 'in_person'""")
    me.page.locator("#arrival-curtain").wait_for(state="hidden")


def communicator(me):
    me.until("""return !host.busy() && location.hash === '#chat' && host.currentThread()?.channel === 'text'
        && document.getElementById('chat-app').dataset.channel === 'text'""")


def to_text(me):
    me.page.locator("#stage-more").click()
    me.page.get_by_role("menuitem", name="用通讯器聊").click()
    communicator(me)


def assert_greeted(me, model, count):
    stage(me)
    assert len(model) == count
    me.page.locator("#stage-speech").get_by_text(f"见到你了，第{count}次。").wait_for()
    assert me.run("""const messages=host.currentThread().messages.filter(m => m.source==='presence_arrival');
        return messages.length===value && new Set(messages.map(m=>m.requestId)).size===value &&
            messages.every(m=>m.status==='sent' && m.role==='assistant' && m.usage.provider_calls===1)""", count)


@pytest.mark.parametrize("entry", ["home", "messages"])
def test_first_face_after_opening_messages_is_one_visible_visit(visitor, model, entry):
    me = visitor(phone=entry == "messages")
    p = me.page
    home(me)
    if entry == "messages":
        p.locator(".home-tiles").get_by_text("消息", exact=True).click()
        p.locator(f'#contact-panel [data-character="{FENNI}"]').first.click()
    else:
        p.locator(".spotlight .spot-do .primary").click()
    communicator(me)
    assert not model
    p.locator("#go-in-person").click()
    assert_greeted(me, model, 1)
    for refresh in (False, True):
        to_text(me)
        if refresh:
            p.reload()
            me.scene_settled()
            communicator(me)
        p.locator("#go-in-person").click()
        assert_greeted(me, model, 1)


@pytest.mark.parametrize("phone", [True, False])
def test_new_home_visit_even_if_the_stage_was_left_open(visitor, model, phone):
    me = visitor(phone=phone)
    p = me.page
    home(me)
    visit = p.locator(".spotlight [data-tour=visit]")
    actor = p.locator(".spotlight").get_attribute("data-snow-character")
    visit.click()
    assert_greeted(me, model, 1)
    p.locator("#stage-more").click()
    p.get_by_role("menuitem", name="首页", exact=True).click()
    p.locator(f'.spotlight[data-snow-character="{actor}"] [data-tour=visit]').click()
    assert_greeted(me, model, 2)
    to_text(me)
    p.locator("#go-in-person").click()
    assert_greeted(me, model, 2)


@pytest.mark.parametrize("entry", ["letter", "home", "channel", "birthday"])
def test_unanswered_letter_survives_greeting_and_first_question(visitor, model, site, entry):
    me = visitor(phone=entry != "home", timezone_id="UTC")
    p = me.page
    home(me)
    if entry in ("home", "birthday"):
        me.until("return host.state.birthdayCalendar?.length === 22")
        day = 20 if entry == "birthday" else 19
        p.clock.set_fixed_time(f"2026-12-{day}T11:00:00Z")
        p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        assert me.run("return host.state.birthdaysToday.length") == int(entry == "birthday")
    me.until("return host.state.characters.some(c => host.presenceOf(c.character_id).location !== host.here())")
    owner = me.run("""return host.state.characters.find(c =>
        host.presenceOf(c.character_id).location !== host.here() && c.character_id !== value)?.character_id""",
                   NAMES["安卡希雅"] if entry == "birthday" else None)
    assert owner
    if entry not in ("home", "birthday"):
        assert me.run("return host.openCharacter(value)", owner)
    p.unroute("**/public/v2/letters")
    me.run("""await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false}}}, true);
        const {proactive} = await host.features();
        await proactive.enable({acceptedCostNotice:true, duration:'tab'});
        void proactive.letter(value)""", owner)
    me.until("""return !host.state.typingByCharacter.has(value) &&
        (await host.messagesOf(value)).some(m=>m.source==='letter')""", owner)
    assert site.count("letter") == 1 and not model
    if entry == "letter":
        menu = me.run("return host.currentThread().messages.find(m=>m.source==='letter').id")
        p.locator(f'#timeline [data-message-menu="{menu}"]').click()
        p.get_by_role("menuitem", name="去找她").click()
    elif entry == "home":
        p.locator(f'.spotlight[data-snow-character="{owner}"] [data-tour=visit]').click()
    elif entry == "birthday":
        assert p.locator(".spotlight").get_attribute("data-snow-character") == NAMES["安卡希雅"]
        assert p.locator(".spot-tag").inner_text() == "今天是她的生日"
        name = me.run("return host.characterById(value).display_name", owner)
        p.locator(".waiting-list").get_by_role("button", name=f"{name}发来了消息，去回复", exact=True).click()
        communicator(me)
        assert me.run("return host.state.selected === value", owner)
        assert not model and site.count("letter") == 1
        p.locator("#go-in-person").click()
    else:
        p.locator("#go-in-person").click()
    assert_greeted(me, model, 1)
    assert me.run("return host.state.selected===value", owner)
    with p.expect_request("**/public/v2/chat/stream"):
        me.say("你刚刚给我发的是什么？")
    me.until("return !host.busy() && host.currentThread().messages.some(m=>m.source==='chat' && m.role==='assistant')")
    assert len(model) == 2
    for turns in model:
        letters = [t for t in turns if t.get("origin") == "letter"]
        assert len(letters) == 1
        letter = letters[0]
        assert letter["communication_channel"] == "text" and letter["assistant"] == "今天的风很舒服。你在忙吗？"
        assert not letter.get("user") and not letter.get("analyst_content_blocks")
    assert any(t.get("assistant") == "见到你了，第1次。" for t in model[1])


def test_map_revisit_and_changing_character_are_real_visits(visitor, model):
    me = visitor(phone=False)
    home(me)
    p = me.page
    assert me.run("return host.visitCharacter(value)", FENNI)
    assert_greeted(me, model, 1)
    p.locator("#stage-more").click()
    p.get_by_role("menuitem", name="首页", exact=True).click()
    p.locator(".home-tiles .map-key").click()
    p.get_by_role("combobox", name="定位角色").select_option(FENNI)
    p.locator(f'dialog[open] button[data-snow-character="{FENNI}"]').click()
    p.get_by_role("menuitem", name="去见她").click()
    assert_greeted(me, model, 2)
    other = me.run("return host.state.characters.find(c=>c.character_id!==value).character_id", FENNI)
    assert me.run("return host.visitCharacter(value)", other)
    stage(me)
    p.locator("#stage-speech").get_by_text("见到你了，第3次。").wait_for()
    assert me.run("return host.visitCharacter(value)", FENNI)
    stage(me)
    p.locator("#stage-speech").get_by_text("见到你了，第4次。").wait_for()
    assert len(model) == 4
    assert me.run("return host.visitCharacter(value)", FENNI)
    assert len(model) == 4


def test_late_arrival_during_return_cannot_start_another_visit(visitor, model):
    me = visitor(phone=True)
    p = me.page
    home(me)
    held = []

    p.route("**/public/v2/presence/arrival", lambda route: held.append(route))
    with p.expect_request("**/public/v2/presence/arrival"):
        me.run("void host.visitCharacter(value); void host.visitCharacter(value)", FENNI)
    me.until("return host.state.arrivalRequestByCharacter.has(value)", FENNI)
    response = held[0].fetch()
    assert len(held) == len(model) == 1
    me.run("host.go('home')")
    assert not me.run("return host.visitCharacter(value)", FENNI)
    held[0].fulfill(response=response)
    assert_greeted(me, model, 1)
    me.run("""host.renderHome(); document.dispatchEvent(new Event('visibilitychange'));
        window.dispatchEvent(new Event('pageshow')); window.dispatchEvent(new Event('resize'))""")
    p.reload()
    me.scene_settled()
    assert_greeted(me, model, 1)
    to_text(me)
    p.locator("#go-in-person").click()
    assert_greeted(me, model, 1)


@pytest.mark.parametrize("select_other", [False, True])
def test_revisit_with_an_unconfirmed_paid_result_only_checks_the_original_id(visitor, model, select_other):
    me = visitor(phone=True)
    home(me)
    attempts = []

    def lose_ack(route):
        body = route.request.post_data_json
        attempts.append((body["arrival_id"], route.request.headers.get("x-snow-recovery-only")))
        if len(attempts) == 1:
            response = route.fetch()
            # The server committed a paid answer. A mismatched receipt must not be accepted.
            route.fulfill(response=response, json={**response.json(), "arrival_id": "wrong"})
        else:
            route.continue_()

    me.page.route("**/public/v2/presence/arrival", lose_ack)
    assert me.run("return host.visitCharacter(value)", FENNI)
    assert len(model) == 1
    assert me.run("""return host.state.dialogueByCharacter.get(value)?.arrivalSnapshot?.dispatched &&
        !host.currentThread().messages.some(m=>m.source==='presence_arrival')""", FENNI)
    if select_other:
        assert me.run("return host.openCharacter(host.state.characters.find(c=>c.character_id!==value).character_id)", FENNI)
    me.run("host.go('home')")
    assert me.run("return host.visitCharacter(value)", FENNI)
    assert attempts == [(attempts[0][0], None), (attempts[0][0], "1")]
    assert_greeted(me, model, 1)


@pytest.mark.parametrize("visit_other", [False, True], ids=["messages-only", "another-visit"])
def test_only_the_last_actual_visit_can_resume_from_the_contact_list(visitor, model, visit_other):
    me = visitor(phone=True)
    p = me.page
    home(me)

    def pick(actor):
        p.locator(f'#contact-panel [data-character="{actor}"]').first.click()
        communicator(me)
        assert me.run("return host.state.selected === value", actor)

    p.locator(".home-tiles").get_by_text("消息", exact=True).click()
    pick(FENNI)
    p.locator("#go-in-person").click()
    assert_greeted(me, model, 1)
    p.locator("#open-communicator").click()
    p.locator("#close-communicator").click()
    assert_greeted(me, model, 1)
    to_text(me)
    p.locator("#open-contacts").click()
    pick(LIFU)
    assert len(model) == 1
    if visit_other:
        p.locator("#go-in-person").click()
        stage(me)
        assert len(model) == 2
        to_text(me)
    # This contacts entry used to remember A. History navigation must not roll back B's visit.
    p.go_back()
    pick(FENNI)
    p.locator("#go-in-person").click()
    stage(me)
    count = 3 if visit_other else 1
    assert len(model) == count
    p.locator("#stage-speech").get_by_text(f"见到你了，第{count}次。").wait_for()
    to_text(me)
    p.locator("#go-in-person").click()
    stage(me)
    assert len(model) == count


def test_late_real_letter_is_not_another_visit_to_the_same_person(visitor, model, site):
    me = visitor(phone=True)
    p = me.page
    home(me)
    actor = me.run("""return host.state.characters.find(c =>
        host.presenceOf(c.character_id).location !== host.here()).character_id""")
    assert me.run("return host.openCharacter(value)", actor)
    # The server only allows letters from a different location. Delay a real receipt until
    # after our first in-person visit, without visiting anyone else or changing the world.
    p.unroute("**/public/v2/letters")
    held = []
    p.route("**/public/v2/letters", lambda route: held.append(route))
    with p.expect_request("**/public/v2/letters"):
        me.run("""await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false}}}, true);
            const {proactive} = await host.features();
            await proactive.enable({acceptedCostNotice:true, duration:'tab'});
            window.pendingLetter = proactive.letter(value)""", actor)
    me.until("return !!window.pendingLetter")
    response = held[0].fetch()
    assert response.ok and site.count("letter") == 1
    p.locator("#go-in-person").click()
    assert_greeted(me, model, 1)
    to_text(me)
    held[0].fulfill(response=response)
    assert me.run("return (await pendingLetter).ok && host.currentThread().messages.some(m=>m.source==='letter')")
    p.locator("#go-in-person").click()
    assert_greeted(me, model, 1)


def test_first_visit_with_no_line_does_not_request_a_reaction(visitor, model):
    me = visitor(phone=True)
    me.scene_settled()
    attempts = []
    me.page.on("request", lambda req: attempts.append(True) if req.url.endswith("/presence/arrival") else None)
    assert not me.run("return host.configured()")
    assert me.run("return host.openCharacter(value)", FENNI)
    communicator(me)
    me.page.locator("#go-in-person").click()
    stage(me)
    assert not model and not attempts
    assert me.run("""return !host.state.dialogueByCharacter.get(host.state.selected)?.arrivalSnapshot &&
        !host.currentThread().messages.some(m=>m.source==='presence_arrival')""")
