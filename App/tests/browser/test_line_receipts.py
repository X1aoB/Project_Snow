"""The same original packet can be looked up without a key, never generated twice."""
import pytest

from tests.browser.site import LIFU


@pytest.mark.parametrize("version", ("v1", "v2"))
def test_paid_reply_survives_a_disconnected_line(visitor, site, version):
    endpoint = f"/public/{version}/chat/stream"
    me = visitor(expected=(f"502 {endpoint}",))
    me.run("await host.openCharacter(value)", LIFU)
    me.connect()
    if version == "v1":
        me.run("delete host.state.config.capabilities.dialogue_protocol")
    attempts = []

    def broken(route):
        body = route.request.post_data_json
        chat = body.get("chat", body)
        recovery = route.request.headers.get("x-snow-recovery-only")
        attempts.append((recovery, bool(chat.pop("credential", "")), body))
        if len(attempts) == 1:
            assert route.fetch().ok
            error = {"code": "provider_stream_incomplete", "retryable": False}
            route.fulfill(status=502, json={"detail": error})
        else:
            route.fallback()

    me.page.route("**" + endpoint, broken)
    me.say("风停了")
    check = me.page.get_by_role("button", name="查询原结果", exact=True).first
    check.wait_for()
    me.run("host.clearCredential()")
    check.click()
    me.page.locator("#timeline").get_by_text("我听见了：风停了").wait_for()
    assert site.count("chat") == 1
    assert [a[:2] for a in attempts] == [(None, True), ("1", False)]
    assert attempts[0][2] == attempts[1][2]
    assert not me.run("return host.state.lineAnswered || host.configured()")
    assert len(me.messages(LIFU)) == 2


def test_missing_receipt_cannot_resubmit_without_consent(visitor, site):
    endpoint = "/public/v2/chat/stream"
    me = visitor(expected=(f"502 {endpoint}", f"410 {endpoint}"))
    me.run("await host.openCharacter(value)", LIFU)
    me.connect()
    attempts = []

    def broken(route):
        chat = route.request.post_data_json["chat"]
        recovery = route.request.headers.get("x-snow-recovery-only")
        attempts.append((recovery, bool(chat.get("credential")), chat["request_id"]))
        if len(attempts) == 1:
            error = {"code": "provider_stream_incomplete", "retryable": False}
            route.fulfill(status=502, json={"detail": error})
        else:
            route.fallback()

    me.page.route("**" + endpoint, broken)
    me.say("城里有风")
    me.page.get_by_role("button", name="查询原结果", exact=True).first.click()
    resend = me.page.get_by_role("button", name="再发一次", exact=True).first
    resend.click()
    me.page.get_by_role("button", name="确认再发").wait_for()
    assert site.count("chat") == 0
    assert [a[:2] for a in attempts] == [(None, True), ("1", False)]
    me.page.keyboard.press("Escape")
    me.page.locator("dialog[open]").wait_for(state="detached")
    assert len(me.messages(LIFU)) == 1
    resend.click()
    me.page.get_by_role("button", name="确认再发").click()
    me.page.locator("#timeline").get_by_text("我听见了：城里有风").wait_for()
    assert site.count("chat") == 1 and len(attempts) == 3
    assert attempts[2][:2] == (None, True)
    assert attempts[0][2] == attempts[1][2] != attempts[2][2]
    me.page.reload()
    me.until("return (await host.messagesOf(value)).length >= 2", LIFU)
    assert [item["status"] for item in me.messages(LIFU)] == ["sent", "sent"]


def test_model_listing_does_not_silently_enable_external_search(visitor, site):
    me = visitor()
    assert me.run("""const {listModels,validChatModel} = await import("/ui/line.js");
        const online = "station/gpt-9:free:online", calls = [];
        const mock = {state:{credential:"fixture",provider:"relay",model:"kept"},
          newId: () => "synthetic", api: async endpoint => {
            calls.push(endpoint);
            return calls.length === 1
              ? {models:[online,"other/gpt-8"],default_model:online}
              : {chat_models:[online,"qwen9-websearch"],recommended_chat:null};
          }};
        const first = await listModels(mock), next = await listModels(mock);
        return [first.default_model,next.default_model,next.models.length,validChatModel(online),
            mock.state.model,calls];""") == [
                "other/gpt-8", "", 2, True, "kept", ["/byok/models", "/byok/models"]]
    assert not site.spent


def test_phone_picker_warns_about_search_cost_without_blocking_manual_selection(visitor, site):
    me = visitor(phone=True, viewport={"width": 320, "height": 660})
    me.run("""const {pickModel} = await import("/ui/model-picker.js");
        const online = "station/gpt-9:online";
        window.__selection = null;
        void pickModel({...host,state:{...host.state,provider:"relay",model:""},
          api:async () => ({models:[online,"gpt-8"],default_model:online})
        }).then(model => window.__selection = model);""")
    picker = me.page.locator("dialog.model-picker[open]")
    rows = picker.locator(".line-model")
    rows.first.wait_for()
    assert rows.count() == 2
    assert "推荐" in rows.first.inner_text() and "gpt-8" in rows.first.inner_text()
    online = rows.nth(1)
    assert "可能另收搜索费" in online.inner_text() and "推荐" not in online.inner_text()
    assert online.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    online.click()
    me.until("return window.__selection === 'station/gpt-9:online'")
    assert not site.spent


def test_model_lengths_count_characters_and_preserve_the_line(visitor):
    me = visitor()
    assert me.run("""const {useModel,validChatModel} = await import("/ui/line.js");
        const result = [], calls = [];
        const mock = {state:{credential:"acct1.fixture",model:"old"}, constants:host.constants,
          v2: async (_, req) => {
            calls.push(Array.from(JSON.parse(req.body).model).length); return {line:{}};
          },
          setLine: next => Object.assign(mock.state, next), authorizeProactive: async () => {}};
        for(const size of [160,161,200,201]){
          const model = "🪐".repeat(size);
          let error="";
          try { await useModel(mock,model); } catch(e) { error=e.message; }
          result.push([validChatModel(model),error,Array.from(mock.state.model).length]);
        }
        return [result,calls];""") == [[
            [True, "", 160], [True, "hosted_model_too_long", 160],
            [True, "hosted_model_too_long", 160], [False, "model_not_chat", 160],
        ], [160]]
