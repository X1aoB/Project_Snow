"""Round trips between two distinct local browser profiles must converge."""
from tests.browser.site import LIFU, MIYA
from tests.browser.test_account import fill_in, register, talk
from tests.browser.test_groups import say, settled, start_group


def observe(person, events, name):
    def inspect(request):
        if not request.url.endswith("/records/push"):
            return
        batch = request.post_data_json
        events.extend((name, batch["stream_id"].split(":")[0], row["id"].split(":")[0],
                       len(str(row["data"]))) for row in batch["records"])
    person.page.on("request", inspect)


def acknowledged_sync(person):
    # A committed group message can still hold the writer until the response closes.
    # Wait for it and assert the actual sync result before relying on the other device.
    person.until("return !host.busy() && !host.state.cloud?.working")
    assert person.run("const {syncNow} = await import('/ui/cloud.js'); return await syncNow(host)")
    person.until("return !host.state.cloud.working && !host.state.cloud.problem")


def exchange(phone, desktop, rounds=2):
    for _ in range(rounds):
        for person in (phone, desktop):
            person.scene_settled()
            acknowledged_sync(person)


def test_pc_phone_sync_stops_writing_after_changes_converge(visitor):
    phone, desktop = visitor(phone=True), visitor()
    sent = []
    observe(phone, sent, "phone")
    observe(desktop, sent, "desktop")
    user = register(phone)
    talk(phone, LIFU, "今天下班早")
    start_group(phone, LIFU, MIYA)
    say(phone, "晚上去散步吧")
    settled(phone, 1)
    acknowledged_sync(phone)
    fill_in(desktop, user)
    desktop.until("return (await host.messagesOf(value)).length === 2 && !host.state.cloud.working", LIFU)
    talk(desktop, LIFU, "一起去看看书")
    exchange(phone, desktop, 3)
    sent.clear()
    exchange(phone, desktop, 4)
    assert sent == []
    # Auto-sync on a new window should also be a read unless the day or
    # actual scene changes. Every login above used its own browser store.
    for person in (phone, desktop, phone, desktop):
        person.run("host.go('home')")
        person.scene_settled()
        person.page.reload()
        person.scene_settled()
        person.until("return !host.state.cloud.working")
        acknowledged_sync(person)
    assert sent == []
    for person in (phone, desktop):
        assert len(person.messages(LIFU)) == 4
        assert person.run("const s = await host.groups().client.store.state(); return s.messages.length >= 2 && new Set(s.messages.map(m => m.id)).size === s.messages.length")
