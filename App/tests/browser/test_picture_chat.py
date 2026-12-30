"""Pick and send a synthetic ticket in the actual composer. No real provider."""

import json
from io import BytesIO

import httpx
import pytest
from PIL import Image, ImageDraw

from tests.browser.site import FENNI, LIFU, MIYA, Site
from tests.browser.test_conversation import STORED
from tests.browser.test_groups import settled, start_group
from tests.test_generation_latency_v2 import envelope


def sample():
    stream = BytesIO()
    page = Image.new("RGB", (144, 56), "white")
    ImageDraw.Draw(page).text((8, 4), "0472", fill="black", font_size=36)
    page.save(stream, format="PNG")
    return {"name": "fixture-ticket-do-not-copy.png", "mimeType": "image/png", "buffer": stream.getvalue()}


class PictureSite(Site):
    seen = 0

    def _read(self, parts):
        text, image = parts
        assert text["type"] == "text" and image["type"] == "image_url"
        assert image["image_url"]["url"].startswith("data:image/jpeg;base64,")
        self.seen += 1
        return text["text"]

    def _arrival(self, request):
        body = json.loads(request.content)
        parts = body["messages"][-1]["content"]
        if not isinstance(parts, list):
            return super()._arrival(request)
        self._read(parts)
        self.spent.append(("chat", ""))
        output = envelope("取件号是0472。", channel=self.channel)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": output}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 5, "total_tokens": 16},
            },
        )

    def _model(self, request):
        if request.method == "POST":
            body = json.loads(request.content)
            parts = body["messages"][-1]["content"]
            if isinstance(parts, list):
                text = self._read(parts)
                body["messages"][-1]["content"] = text
                self.group_line = lambda _speaker: "取件号是0472。"
                request = httpx.Request(
                    request.method,
                    request.url,
                    json=body,
                    headers={"authorization": request.headers["authorization"]},
                )
        return super()._model(request)


@pytest.fixture(scope="module")
def running_site(tmp_path_factory):
    with PictureSite(tmp_path_factory.mktemp("ticket")).running() as site:
        # Let the real service compose the model payload and account for usage.
        service = site.app.state.chat_service
        del service.chat
        yield site


def room(me, mode):
    me.scene_settled()
    me.connect()
    me.page.set_viewport_size({"width": 320, "height": 700})
    me.run("""const s=host.state;
      s.model=s.provider==='deepseek'?'deepseek-flash':'gpt-5-mini';
      if(!s.config.providers.find(p=>p.provider_id===s.provider).image_input_models.includes(s.model))
        throw Error('expected a verified image fixture');
      host.emit("line-changed",{});""")
    if mode in ("single", "face"):
        me.run("await host.openCharacter(value)", MIYA)
        if mode == "face":
            me.run("await host.visitCharacter(value)", MIYA)
        return me.page.locator("#composer")
    start_group(me, LIFU, MIYA, FENNI)
    if mode == "gathering":
        me.page.locator(".start-gathering").click()
        me.page.locator("dialog[open] .sheet-foot .primary").click()
        me.page.locator("#chat-app[data-surface='in_person:gathering']").wait_for()
    return me.page.locator(".group-composer")


def pick(me, form):
    with me.page.expect_file_chooser() as file:
        form.get_by_role("button", name="发送图片", exact=True).click()
    assert not file.value.is_multiple()
    file.value.set_files(sample())
    form.locator(".photo-preview").wait_for()


def confirm(me, form):
    form.locator(".csend").click()
    dialog = me.page.locator("dialog[open]")
    dialog.get_by_text("发送这张图片？", exact=True).wait_for()
    return dialog


def lose_photo_answer(me):
    # Chromium 91 omits the Blob from Playwright's route.fetch(). Let the
    # browser send it, then lose the first reply after the server commits.
    me.run("""const send = window.fetch;
        window.fetch = async (url, options) => {
            if (!String(url).endsWith("/public/v2/chat/image/stream")) return send(url, options);
            window.fetch = send;
            const response = await send(url, options);
            if (!response.ok) return response;
            window.lostPhotoAnswer = (await response.arrayBuffer()).byteLength > 0;
            throw new TypeError("Failed to fetch");
        };""")


@pytest.mark.parametrize("mode", ["single", "face", "group", "gathering"])
def test_photo_is_sent_once_after_explicit_consent(visitor, site, mode):
    me = visitor(phone=True)
    site.channel = "speech" if mode == "face" else "message"
    form = room(me, mode)
    field = form.locator(".composer-row textarea")
    before = site.seen
    requests, receipts = [], []

    def observe(req):
        if req.url.endswith("/chat/image/stream"):
            requests.append(1)
        elif req.url.endswith("/public/v2/chat/stream"):
            recovery = req.headers.get("x-snow-recovery-only")
            receipts.append((recovery, bool(req.post_data_json["chat"].get("credential"))))

    me.page.on("request", observe)
    field.fill("取件号是多少？")
    pick(me, form)
    form.get_by_role("button", name="预览图片").click()
    me.page.locator(".picture-sheet[open] .sheet-foot .primary").click()
    form.get_by_role("button", name="移除图片", exact=True).click()
    assert field.input_value() == "取件号是多少？"
    pick(me, form)
    assert field.evaluate("""el=>{const r=el.getBoundingClientRect(),send=el.form.querySelector('.csend'),
      b=send.getBoundingClientRect();
      return r.width>80&&r.height>=40&&b.right<=innerWidth+1&&b.bottom<=innerHeight+1
        &&send.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2));}""")
    dialog = confirm(me, form)
    assert {"single": "单聊", "face": "面对面", "group": "群聊", "gathering": "小聚"}[
        mode
    ] in dialog.inner_text()
    dialog.get_by_role("button", name="取消", exact=True).click()
    assert site.seen == before and not requests and field.input_value() == "取件号是多少？"
    if mode in ("single", "gathering"):
        field.fill("")
    if mode == "single":
        lose_photo_answer(me)
    confirm(me, form).get_by_role("button", name="确认费用并发送").click()
    if mode in ("single", "face"):
        me.until(
            """return (host.state.threads.get(value)?.messages||[]).some(m=>
          m.role==='assistant'&&m.content.includes('0472'))""",
            MIYA,
            seconds=15,
        )
    else:
        log = settled(me, 1)
        assert any("0472" in m["text"] for m in log)
    assert not form.locator(".photo-preview").is_visible()
    assert site.seen == before + 1 and requests == [1]
    if mode == "single":
        assert me.run("return window.lostPhotoAnswer")
        assert receipts == [("1", False)] and site.count("chat") == 1
    storage = me.run(STORED)
    assert all(
        token not in storage
        for token in ("data:image/jpeg;base64,", "fixture-ticket-do-not-copy", "blob:http")
    )


def test_switching_rooms_discards_the_photo_without_contacting_the_line(visitor, site):
    me = visitor(phone=True)
    form = room(me, "single")
    pick(me, form)
    me.run("await host.openCharacter(value)", LIFU)
    assert not form.locator(".photo-preview").is_visible()
    me.run("await host.openCharacter(value)", MIYA)
    assert not form.locator(".photo-preview").is_visible() and not site.spent


@pytest.mark.parametrize("mode", ["single", "face", "group", "gathering"])
def test_phone_keyboard_keeps_caption_preview_and_paging_reachable(visitor, site, mode):
    me = visitor(phone=True)
    form = room(me, mode)
    before = site.seen
    pick(me, form)
    field = form.locator(".composer-row textarea")
    draft = "这是第几张卡片？" * 10
    field.fill(draft)
    me.run("""Object.defineProperties(visualViewport,{
        height:{value:330,configurable:true},offsetTop:{value:15,configurable:true}});
        visualViewport.dispatchEvent(new Event('resize'));await wait(140);""")
    assert field.evaluate("""field => {
      const f=field.form,send=f.querySelector('.csend'),photo=f.querySelector('.photo-input.has-picture');
      const s=getComputedStyle(field),line=parseFloat(s.lineHeight);
      const reachable=el=>{
        const r=el.getBoundingClientRect();
        return r.width>=34 && r.height>=34 && r.top>=15 && r.bottom<=346 &&
          el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
      };
      const lines=field.clientHeight/line;
      return !f.querySelector('.photo-preview').offsetHeight && photo.querySelector('img').naturalWidth===144
        && Math.abs(Math.round(lines)-lines)<.11 && field.scrollTop+field.clientHeight>=field.scrollHeight-2
        && [field,send,photo].every(reachable)
        && !document.querySelector('#toast[data-until-compose]:not([hidden])');
    }""")
    if mode in ("face", "gathering"):
        assert me.run("""const box=document.querySelector('#stage-dialogue').getBoundingClientRect(),
          heads=[...document.querySelectorAll('.scene-hud')].filter(el=>el.offsetHeight);
          return box.y>=15 && heads.every(head=>head.getBoundingClientRect().bottom<=box.top+1)
            &&box.bottom<=document.querySelector('.photo-input.has-picture')
              .closest('form').getBoundingClientRect().y+1.5;""")
    form.get_by_role("button", name="查看或移除图片", exact=True).click()
    me.page.locator(".picture-sheet[open]").get_by_role("button", name="移除图片", exact=True).click()
    assert field.input_value() == draft and site.seen == before
    assert all(kind == "arrival" for kind, _ in site.spent)


def test_unknown_model_check_is_opt_in_and_recovers_the_server_uuid(visitor, site):
    from uuid import uuid4

    me = visitor(phone=True, expected=("409",))
    form = room(me, "single")
    old = str(uuid4())
    seen = []

    def check(route):
        request = route.request
        payload = request.post_data_json
        seen.append((payload, request.headers.get("x-snow-recovery-only")))
        if len(seen) == 1:
            route.fulfill(status=409, json={"detail": {"code": "image_check_uncertain", "request_id": old}})
        else:
            route.fulfill(
                json={"request_id": old, "supported": True, "expires_in": 300, "idempotent_replay": True}
            )

    me.page.route("**/public/v2/chat/image/check", check)
    me.run("host.state.model='synthetic-manual';host.emit('line-changed',{})")
    photo = form.get_by_role("button", name="发送图片", exact=True)
    photo.click()
    me.page.get_by_role("button", name="取消", exact=True).click()
    assert not seen
    photo.click()
    me.page.get_by_role("button", name="确认费用并验证", exact=True).click()
    me.page.locator("#toast", has_text="验证结果还不确定").wait_for()
    assert len(seen) == 1 and seen[0][0]["confirm_charge"] and seen[0][1] is None
    photo.click()
    me.page.get_by_role("button", name="查询原结果", exact=True).click()
    me.page.locator("#toast", has_text="已通过识图验证").wait_for()
    assert len(seen) == 2 and seen[1][0]["request_id"] == old and seen[1][1] == "1"
    assert not {"confirm_charge", "credential"}.intersection(seen[1][0])
    pick(me, form)
    me.run("host.state.model='another-model';host.emit('line-changed',{})")
    assert not form.locator(".photo-preview").is_visible() and not site.spent
    photo.click()
    me.page.get_by_role("button", name="取消", exact=True).click()
    assert len(seen) == 2


def test_unsupported_model_and_invalid_file_never_upload(visitor, site):
    me = visitor(phone=True)
    form = room(me, "single")
    requests = []
    me.page.on("request", lambda req: requests.append(1) if "/chat/image/" in req.url else None)
    me.run("""const s=host.state;s.model="synthetic-unsupported";
        s.config.providers.find(p=>p.provider_id===s.provider).image_input_unsupported_models=[s.model];
        host.emit('line-changed',{});""")
    photo = form.get_by_role("button", name="发送图片", exact=True)
    photo.click()
    me.page.locator("#toast", has_text="不支持识图").wait_for()
    me.run("""const s=host.state;
        s.model=s.config.providers.find(p=>p.provider_id===s.provider).image_input_models[0];
        host.emit('line-changed',{});""")
    with me.page.expect_file_chooser() as chooser:
        photo.click()
    chooser.value.set_files({**sample(), "buffer": b"bad"})
    me.page.locator("#toast", has_text="无法读取").wait_for()
    assert not form.locator(".photo-preview").is_visible() and not requests and not site.spent
