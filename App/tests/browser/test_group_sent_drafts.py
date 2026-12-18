"""Group draft ownership across real IndexedDB enqueue, pending and re-entry."""
import pytest

from tests.browser.site import FENNI, LIFU, MIYA
from tests.browser.test_groups import start_group
from tests.browser.test_phone_lifecycle import app, phone_visitor  # noqa: F401


def room(visitor):
    me = app(visitor)
    me.scene_settled()
    start_group(me, LIFU, MIYA)
    requests = []

    def observe(request):
        if request.url.endswith("/group/chat/stream"):
            requests.append(request.headers.get("x-snow-recovery-only") == "1")

    me.page.on("request", observe)
    me.run("""const runtime = host.groups(), store = runtime.client.store, id = runtime.selectedId;
        window.checkDraft = {id, read: async expected => {
            const data = await store.state(id);
            return {
                persisted: !!store.db && !store.memory,
                matches: (data.groups.find(g => g.groupId === id).drafts?.text?.text || "") === expected,
                users: data.messages.filter(m => m.role === "user").length,
                committed: data.records.filter(r => r.phase === "committed").length,
            };
        }};""")
    return me, me.page.locator(".group-composer .composer-row textarea"), requests


def check(me, field, requests, *, draft="", count=1, failed=0, recovered=False):
    expected = dict(persisted=True, matches=True, users=count, committed=count - failed)
    saved = me.run("return checkDraft.read(value)", draft)
    visible = field.input_value() == draft
    me.run("host.go('list');await host.openGroup(checkDraft.id)")
    me.until("return host.groups().visible && location.hash === '#chat'")
    reopened = field.input_value() == draft
    assert requests == [False] * count + ([True] if recovered else [])
    assert visible
    assert saved == expected
    assert reopened
    assert me.run("return checkDraft.read(value)", draft) == expected


@pytest.mark.parametrize("during", ["timer", "pause", "leave"])
def test_group_send_cannot_write_the_submitted_draft_back(visitor, during):
    me, field, requests = room(visitor)
    # Hold only the debounce registered by this field's next input. The timeout
    # is still cancellable. A slow browser tap must not change the test order.
    field.evaluate("""field => {
        const later = window.setTimeout, cancel = window.clearTimeout;
        field.addEventListener("input", () => {
            window.setTimeout = (callback, delay, ...args) => {
                if (delay !== 400) return later(callback, delay, ...args);
                const token = later(() => {}, 60000);
                window.clearTimeout = id => {
                    if (id === token) checkDraft.tick = null;
                    cancel(id);
                };
                checkDraft.tick = () => { clearTimeout(token); callback(...args); };
                return token;
            };
        }, {capture: true, once: true});
        field.addEventListener("input", () => window.setTimeout = later, {once: true});
        checkDraft.restore = () => { window.clearTimeout = cancel; };
    }""")
    me.run("""const store = host.groups().client.store, begin = store.begin.bind(store);
        store.begin = async (...args) => {
            const record = await begin(...args);
            await new Promise(resolve => checkDraft.release = resolve);
            return record;
        };""")
    field.fill("draft-a")
    assert me.run("return !!checkDraft.tick")
    me.page.locator(".group-composer .csend").tap()
    try:
        me.until("return !!checkDraft.release")
        if during == "timer":
            me.run("checkDraft.tick?.()")
        elif during == "pause":
            me.run("SnowPhone.pause(); SnowPhone.pause()")
        else:
            me.run("host.groups().leave(); await host.openGroup(checkDraft.id)")
        queued = me.run("return checkDraft.read('')")
    finally:
        me.run("checkDraft.restore(); checkDraft.release?.()")
    me.until("return !host.busy() && (await checkDraft.read('')).committed === 1")
    if during == "pause":
        me.run("SnowPhone.resume()")
    check(me, field, requests)
    assert queued == dict(persisted=True, matches=True, users=1, committed=0)


@pytest.mark.parametrize("change", ["before", "after", "same", "rejected"])
def test_draft_edited_during_submission_belongs_to_the_next_round(visitor, change):
    me, field, requests = room(visitor)
    me.run("""const store = host.groups().client.store, begin = store.begin.bind(store);
        store.begin = async (...args) => {
            const result = value === "after" && await begin(...args);
            await new Promise(resolve => checkDraft.release = resolve);
            if (value === "rejected") throw Error("history_busy");
            return result || begin(...args);
        };""", change)
    field.fill("draft-a")
    me.page.locator(".group-composer .csend").tap()
    me.until("return !!checkDraft.release")
    expected = "draft-a" if change in ("same", "rejected") else "draft-b"
    if change != "rejected":
        field.fill("draft-b")
        if change == "same":
            field.fill(expected)
    me.run("SnowPhone.pause(); SnowPhone.resume()")
    assert me.run("return (await checkDraft.read(value)).matches", expected)
    me.run("checkDraft.release()")
    count = int(change != "rejected")
    me.until("return !host.busy() && (await checkDraft.read('')).committed === value", count)
    check(me, field, requests, draft=expected, count=count)


def test_unsent_group_draft_retries_a_failed_save_on_leave(visitor):
    me, field, requests = room(visitor)
    me.run("""const store = host.groups().client.store, save = store.saveDraft.bind(store);
        store.saveDraft = async (...args) => {
            store.saveDraft = save;
            checkDraft.failed = true;
            throw Error("history_storage_required");
        };""")
    field.fill("draft-b")
    me.run("SnowPhone.pause(); SnowPhone.resume()")
    assert me.run("return checkDraft.failed && (await checkDraft.read('')).matches")
    me.run("host.groups().leave(); await host.openGroup(checkDraft.id)")
    check(me, field, requests, draft="draft-b", count=0)


def test_pending_in_the_previous_group_cannot_clear_another_editor(visitor):
    me, field, requests = room(visitor)
    start_group(me, LIFU, FENNI)
    me.run("""const groups = host.groups(), store = groups.client.store, begin = store.begin.bind(store);
        checkDraft.other = groups.selectedId;
        await host.openGroup(checkDraft.id);
        store.begin = async (...args) => {
            const record = await begin(...args);
            await new Promise(resolve => checkDraft.release = resolve);
            return record;
        };""")
    field.fill("draft-a")
    me.page.locator(".group-composer .csend").tap()
    me.until("return !!checkDraft.release")
    me.run("await host.openGroup(checkDraft.other)")
    assert not field.input_value()
    field.fill("draft-b")
    me.run("SnowPhone.pause(); SnowPhone.resume(); checkDraft.release()")
    me.until("return !host.busy() && (await checkDraft.read('')).committed === 1")
    assert field.input_value() == "draft-b"
    assert me.run("""const other = checkDraft.other, state = await host.groups().client.store.state(other);
        const row = state.groups.find(g => g.groupId === other);
        return !state.messages.length && row.drafts.text.text === "draft-b";""")
    me.run("await host.openGroup(checkDraft.id)")
    check(me, field, requests)
    me.run("await host.openGroup(checkDraft.other)")
    assert field.input_value() == "draft-b"


def test_continue_preserves_a_quoted_draft_until_the_user_sends_it(visitor):
    me, field, requests = room(visitor)
    send = me.page.locator(".group-composer .csend")
    field.fill("draft-a")
    send.tap()
    me.until("return !host.busy() && (await checkDraft.read('')).committed === 1")
    check(me, field, requests)
    me.page.locator(".group-surface .message.assistant [data-message-menu]").first.click()
    me.page.get_by_role("menuitem", name="引用", exact=True).click()
    field.fill("draft-b")
    me.run("SnowPhone.pause(); SnowPhone.resume()")
    me.page.locator('.group-surface [data-round="continue"]').tap()
    me.until("return !host.busy() && (await checkDraft.read('')).committed === 2")
    check(me, field, requests, draft="draft-b", count=2)
    assert me.page.locator(".group-composer .draft-chips [aria-label='去掉引用']").is_visible()
    send.tap()
    me.until("return !host.busy() && (await checkDraft.read('')).committed === 3")
    check(me, field, requests, count=3)
    assert not me.page.locator(".group-composer .draft-chips").is_visible()
    assert me.run("""const state = await host.groups().client.store.state(checkDraft.id);
        const turns = state.messages.filter(m => m.role === 'user');
        return turns[1].trigger === 'continue' && !turns[1].contentBlocks.length && !!turns[2].quote
            && !state.groups.find(g => g.groupId === checkDraft.id).drafts?.text?.quote;""")


def test_cancel_then_retry_a_failed_group_message_keeps_the_next_draft(visitor):
    me, field, requests = room(visitor)
    me.expected.append("400 /public/v2/group/chat/stream")
    me.page.route("**/public/v2/group/chat/stream",
                  lambda route: route.fulfill(status=400, json={"detail": {"code": "invalid_request"}}),
                  times=1)
    field.fill("draft-a")
    me.page.locator(".group-composer .csend").tap()
    retry = me.page.locator('.group-surface [data-round="again"]')
    retry.wait_for()
    assert not field.input_value()
    field.fill("draft-b")
    me.run("SnowPhone.pause(); SnowPhone.resume()")
    retry.tap()
    dialog = me.page.locator("dialog[open]")
    dialog.get_by_role("button", name="取消", exact=True).click()
    check(me, field, requests, draft="draft-b", count=1, failed=1)
    retry.tap()
    dialog.get_by_role("button", name="再发一次", exact=True).click()
    me.until("return !host.busy() && (await checkDraft.read('')).committed === 1")
    check(me, field, requests, draft="draft-b", count=2, failed=1)


def test_reading_a_lost_result_keeps_the_next_draft_and_cannot_send_again(visitor, site):
    me, field, requests = room(visitor)
    # Finish the synthetic server response, then lose it before the client can read it.
    me.run("""const client = host.groups().client, send = client.fetcher;
        client.fetcher = async (...args) => {
            client.fetcher = send;
            await (await send(...args)).arrayBuffer();
            throw Error("network_error");
        };""")
    field.fill("draft-a")
    me.page.locator(".group-composer .csend").tap()
    recover = me.page.locator('.group-surface [data-round="recover"]')
    recover.wait_for()
    spent = site.count("group")
    assert spent and not field.input_value()
    field.fill("draft-b")
    me.run("SnowPhone.pause(); SnowPhone.resume()")
    recover.tap()
    me.until("return !host.busy() && (await checkDraft.read('')).committed === 1")
    check(me, field, requests, draft="draft-b", recovered=True)
    assert site.count("group") == spent
