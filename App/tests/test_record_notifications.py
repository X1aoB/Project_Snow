"""Real record routes, synthetic accounts and a disposable encrypted object store."""
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from backend.snow_app.chat_sync.routes import PREFIX
from backend.snow_app.chat_sync.store import SyncStore
from tests import test_account_routes

site = test_account_routes.site
PATH = PREFIX + "/notifications"
SESSION = "X-Snow-Record-Session"
NOW = 1_790_000_000_000
THREAD = "thread:actor"
GROUP = "group:room-1"


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(SyncStore, "now_ms", lambda self: NOW)


@pytest.fixture
def devices(site):
    phone, other = site.browser(), site.browser()
    phone.sign_in()
    other.sign_in()
    phone.post(PREFIX + "/enable")
    return phone, other, phone.get(PREFIX)["cursor"]


def record(name, at=NOW, *, group=False, version=NOW, **props):
    data = {"id": name, "characterId": "actor", "createdAt": at, "role": "assistant", "status": "sent",
            "contentBlocks": [{"type": "message", "text": "synthetic-body"}]}
    if group:
        data.update(groupId="room-1", role="character", status="final", channel="text")
    else:
        data.update(communicationChannel="text", source="chat")
    return {"id": "m:" + name, "v": version, "data": {**data, **props}}


def push(browser, *rows, stream=THREAD, epoch=0, block_id=None):
    # Ordinary clients can still sync without the new read's required header.
    return browser.post(PREFIX + "/push", block_id=block_id or str(uuid4()), stream_id=stream,
                        epoch=epoch, records=list(rows))


def summary(browser, cursor, status=200, *, session=None):
    response = browser.client.get(PATH, params={"cursor": cursor},
                                  headers={SESSION: session or browser.get()["session_id"]})
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    if status != 200:
        return response.json()["detail"]["code"]
    result = response.json()
    assert len(response.content) < 16_384
    assert set(result) == {"cursor", "reset", "more", "items"}
    return result


def empty(cursor, *, more=False, reset=False):
    return {"cursor": cursor, "reset": reset, "more": more, "items": []}


def test_no_guest_bootstrap_cookie_only_or_ambiguous_request(site):
    phone, sibling = site.browser(), site.browser()
    assert phone.client.get(PATH).status_code == 401
    phone.sign_in()
    sibling.sign_in()
    sid = phone.get()["session_id"]
    other = sibling.get()["session_id"]
    cursor = "a" * 12 + ".0"
    assert summary(phone, cursor, 409) == "sync_off"
    assert not phone.get()["records"]["enabled"]
    phone.post(PREFIX + "/enable")
    for headers in ({}, {SESSION: ""}, {SESSION: other}, [(SESSION, sid), (SESSION, sid)]):
        assert phone.client.get(PATH, params={"cursor": cursor}, headers=headers).status_code == 409
    for value in ("", "0", "a" * 12 + ".00", "a" * 12 + ".-1", "A" * 12 + ".0", "a" * 12 + ".１",
                  "a" * 12 + ".9223372036854775808", cursor + "x" * 80):
        assert summary(phone, value, 422) == "record_cursor_invalid"
    for query in ("", f"?cursor={cursor}&cursor={cursor}", f"?cursor={cursor}&account_id=b"):
        assert phone.client.get(PATH + query, headers={SESSION: sid}).status_code == 422
    assert phone.client.request("GET", PATH, headers={SESSION: sid}, params={"cursor": cursor},
                                content=b"ignored").status_code == 422
    assert phone.get(PREFIX)["blocks"] == []


def test_latest_per_room_repeated_delivery_and_old_protocol(devices):
    phone, other, cursor = devices
    assert cursor.endswith(".0")
    assert summary(phone, cursor) == empty(cursor)
    direct = record("latest", NOW - 25)
    block_id = str(uuid4())
    assert not push(other, direct, block_id=block_id)["duplicate"]
    assert push(other, direct, block_id=block_id)["duplicate"]
    push(other, record("older", NOW - 40))
    stamp = datetime.fromtimestamp(NOW / 1000, UTC).isoformat().replace("+00:00", "Z")
    push(other, record("req:0", stamp, group=True, requestId="req", utteranceIndex=0,
                       contentBlocks=[{"type": "sticker"}]), stream=GROUP)
    push(phone, record("own", NOW))
    push(other, record("irrelevant"), stream="shared")
    old = phone.get(PREFIX)
    assert set(old) == {"blocks", "clears", "cursor", "more", "reset"}
    assert old["blocks"][0]["records"] == [direct]
    expected = {**empty(old["cursor"]), "items": [
        {"kind": "group", "room": "room-1", "created_ms": NOW},
        {"kind": "thread", "room": "actor", "created_ms": NOW - 25},
    ]}
    assert summary(phone, cursor) == expected
    assert summary(phone, cursor) == expected
    assert summary(phone, old["cursor"]) == empty(old["cursor"])
    assert phone.get(PREFIX) == old


def test_only_terminal_ordinary_messages_from_known_remote_sessions(devices):
    phone, other, cursor = devices
    invalid = [
        {"role": "user"}, {"source": "letter"}, {"source": "imported"}, {"imported": True},
        {"source": "presence_arrival"}, {"communicationChannel": "in_person"}, {"channel": "in_person"},
        {"status": "pending"}, {"status": "partial"}, {"partial": True}, {"createdAtEstimated": True},
        {"contentBlocks": []}, {"contentBlocks": [{"type": "action"}]}, {"characterId": "different"},
        {"id": "mismatch"}, {"createdAt": NOW - 6 * 3600000 - 1}, {"createdAt": NOW + 120001},
        {"createdAt": "2025-01-01T00:00:00"}, {"createdAt": {}}, {"source": []},
    ]
    push(other, *(record(str(i), **values) for i, values in enumerate(invalid)))
    stripped_letter = record("proactive:fixture")
    del stripped_letter["data"]["source"]
    push(other, stripped_letter)
    push(other, record("a", group=True, status="partial"), record("b", group=True, role="user"),
         record("c", group=True, groupId="another"), record("d", group=True, characterId=None),
         record("e", group=True, channel="in_person"),
         record("f", group=True, requestId="r", utteranceIndex=1), stream=GROUP)
    assert summary(phone, cursor)["items"] == []
    legacy = record("legacy", str(NOW))
    del legacy["data"]["communicationChannel"], legacy["data"]["source"]
    push(other, legacy)
    assert summary(phone, cursor)["items"] == [{"kind": "thread", "room": "actor", "created_ms": NOW}]


def test_wrong_partition_and_future_cursor_never_read_historical_blocks(site, devices, monkeypatch):
    phone, other, cursor = devices
    push(other, record("first"))
    outsider = site.browser()
    outsider.sign_in("other@example.test")
    outsider.post(PREFIX + "/enable")
    push(outsider, record("second"))
    foreign = outsider.get(PREFIX)["cursor"]
    future = cursor.partition(".")[0] + ".2"
    with monkeypatch.context() as patch:
        patch.setattr(SyncStore, "_read", lambda *args: pytest.fail("untrusted history was opened"))
        assert summary(phone, foreign) == empty(foreign, reset=True)
        assert summary(outsider, cursor) == empty(cursor, reset=True)
        assert summary(phone, future) == empty(future, reset=True)
    # An older full sync still receives history with the reset flag.
    restored = phone.get(PREFIX + "?cursor=" + foreign)
    assert restored["reset"] and len(restored["blocks"]) == 1
    phone.post(PREFIX + "/disable")
    assert summary(phone, cursor, 409) == "sync_off"
    phone.post(PREFIX + "/enable")
    push(other, record("new-space"))
    assert summary(phone, cursor) == empty(cursor, reset=True)


def short_pages(monkeypatch):
    calls, pull = [], SyncStore.pull

    def one(store, account, cursor="", **kwargs):
        calls.append(cursor)
        return pull(store, account, cursor, limit=1, **kwargs)

    monkeypatch.setattr(SyncStore, "pull", one)
    return calls


def test_later_pages_retire_tombstones_own_updates_and_nonterminal_replacements(devices, monkeypatch):
    phone, other, cursor = devices
    push(other, record("gone"), record("changed"), record("own"), record("survives", NOW - 99))
    push(other, {"id": "m:gone", "v": NOW - 1, "data": None}, record("changed", status="partial"),
         record("survives", status="partial", version=NOW - 1))
    push(phone, record("own"))
    calls = short_pages(monkeypatch)
    result = summary(phone, cursor)
    assert len(calls) == 3
    assert result["items"] == [{"kind": "thread", "room": "actor", "created_ms": NOW - 99}]
    assert result["cursor"].endswith(".3")


def test_cleared_room_suppresses_older_backfills_but_allows_a_later_arrival(devices):
    phone, other, cursor = devices
    push(other, record("before"))
    epoch = other.post(PREFIX + "/clear", stream_id=THREAD)["epoch"]
    push(other, record("backfill", NOW - 1), epoch=epoch)
    assert summary(phone, cursor)["items"] == []
    push(other, record("after", NOW + 1), epoch=epoch)
    assert summary(phone, cursor)["items"] == [{"kind": "thread", "room": "actor", "created_ms": NOW + 1}]


def test_partial_windows_never_acknowledge_a_page_and_share_pull_quota(site, devices, monkeypatch):
    phone, other, cursor = devices
    for i in range(4):
        push(other, record(str(i)))
    calls = short_pages(monkeypatch)
    store = site.app.state.async_store
    previous, consumed = store.call, []

    async def observe(name, *args, **kwargs):
        if name == "consume_limits" and args[1][0][0] == "records_pull":
            consumed.append(args[1])
        return await previous(name, *args, **kwargs)

    monkeypatch.setattr(store, "call", observe)
    assert summary(phone, cursor) == empty(cursor, more=True)
    assert len(calls) == 3 and len(set(calls)) == 3
    assert consumed == [[("records_pull", "hour", 2400)]] * 3


def test_too_many_rooms_returns_no_partial_result(devices):
    phone, other, cursor = devices
    for i in range(96):
        room = f"room_{i}".ljust(56, "x")
        push(other, record(str(i), group=True, groupId=room), stream="group:" + room)
    assert len(summary(phone, cursor)["items"]) == 96
    push(other, record("more"))
    assert summary(phone, cursor) == empty(cursor, more=True)


@pytest.mark.parametrize("change", ["signout", "closing", "disable", "rotate", "clear", "compact"])
def test_status_and_identity_are_checked_after_object_reads(site, devices, monkeypatch, change):
    phone, other, cursor = devices
    sid = phone.get()["session_id"]
    push(other, record("test"))
    read = SyncStore.pull

    def race(store, account, *args, **kwargs):
        if change == "compact":
            store.push(account, str(uuid4()), str(uuid4()), THREAD, 0, [record("another")])
            store.compact(account, THREAD)
        page = read(store, account, *args, **kwargs)
        if change == "signout":
            site.accounts.sign_out(account, sid)
        if change == "closing":
            site.accounts.close(account)
        if change in ("disable", "rotate"):
            store.disable(account)
            if change == "rotate":
                store.enable(account)
        if change == "clear":
            store.clear(account, THREAD)
        return page

    monkeypatch.setattr(SyncStore, "pull", race)
    if change == "signout":
        assert summary(phone, cursor, 401, session=sid) == "session_expired"
    elif change == "closing":
        assert summary(phone, cursor, 403, session=sid) == "account_closing"
        assert summary(phone, cursor, 403, session=sid) == "account_closing"
    elif change == "disable":
        assert summary(phone, cursor, 409, session=sid) == "sync_off"
    else:
        result = summary(phone, cursor, session=sid)
        assert result["items"] == []
        assert result["more"] == (change == "clear")
        assert result["reset"] == (change == "rotate")
