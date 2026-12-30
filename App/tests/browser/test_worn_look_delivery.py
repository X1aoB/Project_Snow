"""Frozen outfit selections in the real composer, against a synthetic loopback service."""

import json
from io import BytesIO

import pytest
from PIL import Image

from tests.browser.site import FENNI, LIFU, MIYA, NAMES
from tests.browser.test_cold_start import descriptor
from tests.browser.test_groups import say, start_group
from tests.worn_look_fixtures import selections

IDS = {owner: f"look-test-{i}" for i, owner in enumerate(NAMES.values())}
SINGLE = "/public/v2/chat/stream"
GROUP = "/public/v2/group/chat/stream"


@pytest.fixture(autouse=True)
def released_wardrobe(site):
    # Starlette State proxies attribute reads into a private backing map.
    # Restore the actual value between visitors of this module-scoped site.
    prior = site.app.state.wardrobe
    site.app.state.wardrobe = selections(*IDS)
    try:
        yield
    finally:
        site.app.state.wardrobe = prior


def dressed(visitor, site, *, offered=True, expected=()):
    me = visitor(phone=True, expected=expected)
    me.scene_settled()
    page = me.page
    base = "/wardrobe/2026.12.16.1/"

    def asset(raw, suffix, mime):
        ref = descriptor(raw, suffix)
        page.route(site.origin + base + ref["path"], lambda route: route.fulfill(body=raw, content_type=mime))
        return ref

    picture = BytesIO()
    Image.new("RGB", (30, 60), "#bfd9ff").save(picture, "WEBP")
    still = asset(picture.getvalue(), "webp", "image/webp")
    rig = asset(b"{}", "json", "application/json")
    looks = {
        cid: [dict(id=look, title="合成试衣", armor="只留在衣橱", asset=rig, thumbnail=still, still=still)]
        for cid, look in IDS.items()
    }
    data = dict(schema="snow.local-wardrobe/1", version="2026.12.16.1", characters=looks)
    manifest = asset(json.dumps(data).encode(), "json", "application/json")

    def configure(route):
        response = route.fetch(max_redirects=0)
        config = response.json()
        config["wardrobe"] = dict(base=base, manifest=manifest, worn_looks=offered)
        config["proactive_messages"]["default_enabled"] = False
        route.fulfill(response=response, json=config)

    page.route(site.origin + "/public/v1/config*", configure)
    page.reload()
    me.scene_settled()
    me.until("return !!host.wardrobe?.()")
    me.connect()
    return me


def wear(me, *owners):
    assert me.run(
        """const rack=host.wardrobe();
        return value.every(cid=>rack.choose(cid,rack.list(cid)[0]))""",
        list(owners),
    )


def undress(me, person):
    assert me.run("return host.wardrobe().choose(value,null)", person)


def answered(me, cid, n):
    me.until(
        """return !host.busy() &&
        (await host.messagesOf(value.cid)).filter(r=>r.role==='assistant').length>=value.n""",
        {"cid": cid, "n": n},
    )


@pytest.mark.parametrize("offered", [True, False])
def test_only_a_confirmed_outfit_on_a_capable_gateway_is_serialized(visitor, site, offered):
    me = dressed(visitor, site, offered=offered)
    me.run("await host.openCharacter(value)", LIFU)
    me.scene_settled()
    captures = []

    def observe(route):
        payload = route.request.post_data_json
        assert "look_id" not in payload["chat"]
        assert "合成试衣" not in route.request.post_data and "只留在衣橱" not in route.request.post_data
        captures.append(payload.get("look_id", "missing"))
        route.fallback()

    me.page.route(site.origin + SINGLE, observe)
    wear(me, MIYA)
    assert me.run(
        """const r=host.wardrobe();
        return !!r.preview(value,r.list(value)[0]) && !r.current(value)""",
        LIFU,
    )
    me.say("第一轮")
    answered(me, LIFU, 1)
    wear(me, LIFU)
    me.say("第二轮")
    answered(me, LIFU, 2)
    undress(me, LIFU)
    me.say("第三轮")
    answered(me, LIFU, 3)
    assert captures == ["missing", IDS[LIFU] if offered else "missing", "missing"]
    assert site.count("chat") == 3


def test_original_look_is_recovered_after_switching_outfits_without_resending(visitor, site):
    me = dressed(visitor, site)
    me.run("await host.openCharacter(value)", LIFU)
    me.scene_settled()
    wear(me, LIFU)
    seen = []

    def lose(route):
        payload = route.request.post_data_json
        seen.append(
            (
                payload["chat"]["request_id"],
                payload.get("look_id"),
                route.request.headers.get("x-snow-recovery-only") == "1",
            )
        )
        if len(seen) == 1:
            assert route.fetch(max_redirects=0).ok
            undress(me, LIFU)
            route.abort()
        else:
            route.fallback()

    me.page.route(site.origin + SINGLE, lose)
    me.say("原号查回")
    answered(me, LIFU, 1)
    me.say("新的轮次")
    answered(me, LIFU, 2)
    assert len(seen) == 3 and seen[0][0] != seen[-1][0]
    assert seen == [(seen[0][0], IDS[LIFU], False), (seen[0][0], IDS[LIFU], True), (seen[-1][0], None, False)]
    assert site.count("chat") == 2


@pytest.mark.parametrize("group", [False, True])
def test_retired_look_is_rejected_once_and_subsequent_text_works(visitor, site, group):
    path = GROUP if group else SINGLE
    me = dressed(visitor, site, expected=("422 " + path,))
    if group:
        start_group(me, LIFU, MIYA)
    else:
        me.run("await host.openCharacter(value)", LIFU)
        me.scene_settled()
    wear(me, LIFU, MIYA, FENNI)
    site.app.state.wardrobe = selections()
    requests = []

    def observe(route):
        data = route.request.post_data_json
        requests.append(data["chat"].get("worn_looks") if group else data.get("look_id"))
        route.fallback()

    me.page.route(site.origin + path, observe)

    def submit(text):
        if group:
            me.page.locator(".group-composer textarea[aria-label]").first.fill(text)
            me.page.locator(".group-composer .csend").click(timeout=5000)
        else:
            me.say(text)

    submit("已经下线的装束")
    read = "const data = await host.groups().client.store.state(); "
    if group:
        me.until(read + "return data.records.some(r=>r.phase==='failed'&&r.errorCode==='invalid_look')")
    else:
        me.until(
            """return !host.busy() && (await host.messagesOf(value)).some(r=>
            r.status==='failed' && r.errorCode==='invalid_look' && !r.requestSnapshot)""",
            LIFU,
        )
    assert not site.spent and requests == [{LIFU: IDS[LIFU], MIYA: IDS[MIYA]} if group else IDS[LIFU]]
    undress(me, LIFU)
    undress(me, MIYA)
    submit("换回默认再聊")
    if group:
        me.until(read + "return data.records.some(r=>r.phase==='committed')")
    else:
        answered(me, LIFU, 1)
    assert len(requests) == 2 and requests[-1] is None and site.spent


def test_unpersisted_or_relabeled_look_and_retired_feature_never_cross_the_wire(visitor, site):
    me = dressed(visitor, site)
    assert me.run(
        """const {readWardrobe}=await import("/modules/character-stage/wardrobe-source.mjs");
        const [one,two] = value;
        const blocked=await readWardrobe(host.state.config, {getItem(){return null},setItem(){}});
        if (blocked.choose(one,blocked.list(one)[0]) || blocked.forChat(one).look_id) return false;
        const rack=host.wardrobe(), item=rack.list(one)[0], other=rack.list(two)[0], original=item.id;
        if (!rack.choose(one,item) || rack.forChat(one).look_id!==original) return false;
        try { rack.choose(one,other); return false; } catch {}
        item.id=other.id;
        if (rack.forChat(one).look_id) return false;
        item.id=original;
        host.state.config.wardrobe.worn_looks=false;
        return !rack.forChat(one).look_id;""",
        [FENNI, LIFU],
    )
    assert not site.spent


def test_active_group_members_supply_their_own_outfits_only(visitor, site):
    me = dressed(visitor, site)
    start_group(me, LIFU, MIYA)
    wear(me, LIFU, MIYA, FENNI)
    with me.page.expect_request(site.origin + GROUP) as submitted:
        say(me, "大家好")
    request = submitted.value.post_data_json
    assert request["chat"]["worn_looks"] == {LIFU: IDS[LIFU], MIYA: IDS[MIYA]}
    me.until("""const data=await host.groups().client.store.state();
        return data.records.some(r=>r.phase==='committed')""")
    assert site.spent


def test_face_to_face_arrival_and_own_reply_share_the_committed_outfit(visitor, site):
    me = dressed(visitor, site)
    wear(me, FENNI, MIYA)
    path = "/public/v2/presence/arrival"
    with me.page.expect_request(site.origin + path, timeout=8000) as arriving:
        assert me.run("return await host.visitCharacter(value)", FENNI)
    data = arriving.value.post_data_json
    assert data["character_id"] == FENNI and data["look_id"] == IDS[FENNI]
    me.until("return !host.busy() && host.currentThread()?.channel==='in_person'")
    with me.page.expect_request(site.origin + SINGLE) as sending:
        me.say("现在能听到我说话吗")
    request = sending.value.post_data_json
    assert request["chat"]["communication_channel"] == "in_person"
    assert request["look_id"] == IDS[FENNI]
    me.until("return !host.busy()")
    assert site.count("chat") == 1


def test_gathering_excludes_outfits_of_absentees(visitor, site):
    me = dressed(visitor, site)
    start_group(me, FENNI, LIFU, MIYA)
    wear(me, FENNI, LIFU, MIYA)
    me.page.locator(".group-surface .start-gathering").click()
    box = me.page.get_by_role("dialog", name="发起小聚")
    absent = box.locator(f'.pick[data-id="{MIYA}"]')
    absent.click(timeout=3000)
    box.get_by_role("button", name="开始小聚", exact=True).click()
    me.page.locator("#chat-app[data-surface='in_person:gathering']").wait_for()
    # Public gatherings start at the player's first message. Preview builds
    # may have an extra automatic greeting.
    with me.page.expect_request(site.origin + GROUP) as submitted:
        say(me, "先聊聊今天的安排")
    chat = submitted.value.post_data_json["chat"]
    assert MIYA in chat["members"] and MIYA not in chat["participants"]
    assert chat["worn_looks"] == {FENNI: IDS[FENNI], LIFU: IDS[LIFU]}
    me.until("""const data=await host.groups().client.store.state();
        return data.records.some(r=>r.phase==='committed'&&r.snapshot.envelope.chat.gathering_id)""")
