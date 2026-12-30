"""Talking to one person: what is kept, what is lost, and what is paid for when the network fails."""
import threading

import pytest

from tests.browser.site import KEY, LIFU, MIYA

STORED = """const found = [];
for (const store of [localStorage, sessionStorage]) for (const key of Object.keys(store)) found.push(store.getItem(key));
for (const { name } of await indexedDB.databases()) {
  const database = await new Promise((done, fail) => { const request = indexedDB.open(name); request.onsuccess = () => done(request.result); request.onerror = () => fail(request.error); });
  for (const table of database.objectStoreNames) found.push(JSON.stringify(await new Promise(done => { const request = database.transaction(table).objectStore(table).getAll(); request.onsuccess = () => done(request.result); })));
  database.close();
}
return found.join("\\n");"""


def lose_answer(page, path, times=1):
    """The server does the work, the answer never arrives."""
    left = [times]

    def handle(route):
        if left[0]:
            left[0] -= 1
            route.fetch()
            route.abort()
        else:
            route.fallback()
    page.route(path, handle)


def test_a_conversation_survives_a_reload_and_the_key_is_never_stored(visitor):
    me = visitor()
    me.scene_settled()  # The rapid navigation test below covers an interrupted initial scene read.
    me.run("await host.openCharacter(value)", LIFU)
    me.connect()
    me.say("今天下雪了")
    me.page.locator("#timeline").get_by_text("我听见了：今天下雪了").wait_for()
    me.page.locator("#message-input").fill("写到一半")
    me.until("return JSON.stringify(await host.storeGet('app_state', 'drafts')).includes('写到一半')")
    stored = me.run(STORED)
    assert "今天下雪了" in stored and KEY not in stored
    me.page.reload()
    me.page.locator("#timeline").get_by_text("我听见了：今天下雪了").wait_for(state="attached")
    me.scene_settled()  # Restored messages can appear before the startup scene read commits.
    assert me.run("await host.openCharacter(value); return [host.configured(), document.querySelector('#message-input').value]", LIFU) == [True, "写到一半"]
    assert [(item["role"], item["status"]) for item in me.messages(LIFU)] == [("user", "sent"), ("assistant", "sent")]


def test_whoever_is_clicked_while_the_page_starts_is_the_one_who_opens(visitor):
    # Reloading this quickly can cut off the question where she is; it is asked afresh (410), or the next one finds the old answer taken (409).
    me = visitor(expected=("410 /public/v2/scene/action", "409 /public/v2/scene/action"))
    for person, name in ((MIYA, "米娅"), (LIFU, "里芙")) * 3:
        me.page.reload()
        me.started()
        assert me.run("await host.openCharacter(value); return host.state.selected", person) == person
        me.page.wait_for_timeout(250)
        assert me.run("return host.state.selected") == person and name in me.page.locator("#active-character").inner_text()


def test_reopening_during_startup_recovers_one_scene_read(visitor, site, monkeypatch):
    me = visitor(expected=("409 /public/v2/scene/action",))
    me.scene_settled()
    me.run("await host.openCharacter(value)", LIFU)
    interrupt_scene_after_claim(me, site, monkeypatch,
                               lambda: me.run("await host.openCharacter(value)", LIFU))
    assert me.run("return host.state.selected === value && !!host.state.sceneByCharacter.get(value)", LIFU)
    assert not site.spent


def interrupt_scene_after_claim(me, site, monkeypatch, reopen):
    """Allow a second lookup while the one real scene resolution is still in progress."""
    service, store = site.app.state.dialogue_v2_service, site.app.state.public_store
    resolve, commit = service.scene_action, store.complete_request
    started, release, committed = threading.Event(), threading.Event(), threading.Event()
    calls, answers, actions = [], [], []

    def hold(envelope, *args, **kwargs):
        actions.append(envelope.action)
        started.set()
        assert release.wait(timeout=12)
        return resolve(envelope, *args, **kwargs)

    def complete(key, *args, **kwargs):
        result = commit(key, *args, **kwargs)
        if calls and key == "scene-action:" + calls[0][0]:
            committed.set()
        return result

    def scene(route):
        request = route.request
        calls.append((request.post_data_json["request_id"], request.headers.get("x-snow-recovery-only")))
        if len(calls) == 1:
            return route.continue_()
        response = route.fetch()
        if len(calls) == 2:
            # Preserve the real in-progress answer. Commit before allowing the next lookup.
            release.set()
            assert committed.wait(timeout=12)
        data = response.json()
        answers.append((response.status, data.get("detail", {}).get("code"), data.get("idempotent_replay")))
        route.fulfill(response=response)

    monkeypatch.setattr(service, "scene_action", hold)
    monkeypatch.setattr(store, "complete_request", complete)
    me.page.route("**/public/v2/scene/action", scene)
    me.page.expose_function("sceneClaimed", started.is_set)
    try:
        me.page.reload()
        me.until("return window.sceneClaimed()")
        reopen()
        # reload() can finish loading HTML before the next lookup reaches the server.
        # Keep the claim open until the route above has seen its processing response.
        me.scene_settled()
    finally:
        release.set()
    assert actions == ["resolve"]
    assert len({key for key, _ in calls}) == 1
    assert [flag for _, flag in calls] == [None, "1", "1"]
    assert answers == [(409, "request_in_progress", None), (200, None, True)]
    assert me.errors == ["409 /public/v2/scene/action"]


def test_a_lost_answer_is_fetched_again_and_paid_once(visitor, site):
    me = visitor()
    me.run("await host.openCharacter(value)", LIFU)
    me.connect()
    lose_answer(me.page, "**/public/v2/chat/stream")
    me.say("听得到吗")
    me.page.locator("#timeline").get_by_text("我听见了：听得到吗").wait_for()
    assert site.count("chat") == 1
    assert [item["text"] for item in me.messages(LIFU)] == ["听得到吗", "我听见了：听得到吗"]


def test_closing_the_page_while_she_thinks_loses_nothing(visitor, site):
    me = visitor()
    me.run("await host.openCharacter(value)", LIFU)
    me.connect()
    site.hold.clear()
    me.say("我先去忙一下")
    me.until("return (await host.messagesOf(value)).length === 1", LIFU)
    while not site.count("chat"):
        me.page.wait_for_timeout(20)
    me.page.close()
    site.hold.set()
    me.page = me.open()
    me.until("return (await host.messagesOf(value)).length === 2", LIFU)
    assert [item["status"] for item in me.messages(LIFU)] == ["sent", "sent"] and site.count("chat") == 1


def test_a_message_that_never_left_can_be_sent_again(visitor, site):
    me = visitor()  # Offline preflight means that no request ever left the browser.
    me.run("await host.openCharacter(value)", LIFU)
    me.connect()
    me.context.set_offline(True)
    me.say("信号不好")
    again = me.page.locator("[data-retry-message]")
    again.wait_for()
    assert site.count("chat") == 0 and me.messages(LIFU)[0]["status"] == "failed"
    again.click()
    assert len(me.messages(LIFU)) == 1 and me.messages(LIFU)[0]["status"] == "failed"
    me.context.set_offline(False)
    again.click()
    me.page.locator("#timeline").get_by_text("我听见了：信号不好").wait_for()
    assert site.count("chat") == 1 and [item["status"] for item in me.messages(LIFU)] == ["sent", "sent"]


def test_one_tab_writes_and_the_other_can_take_over(visitor):
    me = visitor()
    me.run("await host.openCharacter(value)", LIFU)
    me.connect()
    second = me.open()
    second.locator(".banners").get_by_text("另一个标签页正在使用").wait_for()
    assert me.run("return host.state.writerOwned", page=second) is False
    # Interleave a selection with the handoff, while group recovery still
    # owns the new lock but has not reloaded either archive.
    me.run("""const groups = host.groups(), take = groups.writerChanged.bind(groups);
        groups.writerChanged = async owned => {
            if (owned) await new Promise(resolve => { window.releaseGroups = resolve; });
            return take(owned);
        };""", page=second)
    second.get_by_role("button", name="在这里继续").click()
    me.until("return host.state.writerOwned && !!window.releaseGroups", page=second)
    me.until("return !host.state.writerOwned")
    me.run("""window.opening = host.openCharacter(value);
        window.releaseGroups();
        await window.opening;""", LIFU, page=second)
    second.locator("#message-input").fill("我换到这边了")
    second.locator("#send-message").click()
    second.locator("#timeline").get_by_text("我听见了：我换到这边了").wait_for()
    me.until("return (await host.messagesOf(value)).length === 2", LIFU)


def test_meeting_her_going_somewhere_together_and_coming_back(visitor, site):
    me = visitor(expected=("410 /public/v2/scene/action",))  # when the reload cut off the question where she is
    me.run("await host.openCharacter(value)", MIYA)
    me.connect()
    me.run("await host.visitCharacter(value)", MIYA)
    assert me.page.locator("#chat-app").get_attribute("data-channel") == "in_person"
    me.nothing_shines_through()
    before = me.run("return host.here()")
    me.run("await host.submitUserBlocks([{ type: 'speech', text: '我们现在一起去观景区吧' }])")
    place = me.until("return host.here() !== value && host.here()", before)
    assert "观景" in place and site.count("chat") == 1
    me.page.reload()
    me.started()
    me.run("await host.openCharacter(value)", MIYA)
    assert me.page.locator("#chat-app").get_attribute("data-channel") == "in_person" and me.run("return host.here()") == place


def test_she_is_still_there_when_the_last_page_closed_before_it_could_ask(visitor):
    me = visitor(expected=("410 /public/v2/scene/action",))
    me.run("await host.openCharacter(value)", MIYA)
    me.connect()
    me.run("await host.visitCharacter(value)", MIYA)
    place = me.run("return host.here()")
    asked = []
    me.page.route("**/public/v2/scene/action", lambda route: (asked.append(1), route.abort()))
    me.page.reload()
    me.started()
    me.page.wait_for_timeout(600)
    me.page.close()
    assert asked
    me.page = me.open()
    me.run("await host.openCharacter(value)", MIYA)
    assert me.page.locator("#chat-app").get_attribute("data-channel") == "in_person" and me.run("return host.here()") == place


@pytest.mark.parametrize("phone", [False, True])
def test_cutting_the_line_makes_the_old_credential_worthless(visitor, site, phone):
    me = visitor(phone=phone, expected=("401", "403"))
    me.run("await host.openCharacter(value)", LIFU)
    me.connect()
    credential = me.run("return host.groupContext().credential")
    assert credential and KEY not in credential
    me.run("host.go('page', 'line')")
    me.page.get_by_role("button", name="断开").click()
    with me.page.expect_response("**/public/v1/byok/revoke"):
        me.page.locator("dialog[open]").get_by_role("button", name="断开").click()
    assert not me.run("return host.configured()")
    assert credential not in me.run(STORED)
    answer = me.run("const reply = await fetch('/public/v1/byok/models', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ provider: 'deepseek', credential: value, request_id: host.newId() }) }); return reply.status;", credential)
    assert answer in {401, 403} and site.spent == []
