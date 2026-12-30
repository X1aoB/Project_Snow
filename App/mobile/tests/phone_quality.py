"""Phone bridge, WebGL, wardrobe and synthetic conversation regressions."""

import hashlib
import json
from urllib.parse import urlsplit


def wardrobe(package):
    base = "/wardrobe/2026.12.13.3/"
    digest = "1dbc1e86cd73196c9d310cd5a615e2e9ee8005f04bf55592274b45aa267fb4c8"
    path = f"objects/{digest}.json"
    data = package.read("assets/resident" + base + path)
    assert hashlib.sha256(data).hexdigest() == digest
    return dict(base=base, manifest=dict(path=path, sha256=digest, bytes=len(data)))


def review(page, wait, hits, args, entry, baseline):
    from tests.browser.site import KEY, LIFU, MIYA

    def save():
        (args.output / "observations.json").write_text(json.dumps(observations, indent=2), "utf8")

    arrivals = []

    def greet(route):
        data = route.request.post_data_json
        arrivals.append(data["arrival_id"])
        route.fulfill(
            json={
                "arrival_id": data["arrival_id"],
                "character_id": data["character_id"],
                "reaction": {
                    "content_blocks": [{"type": "speech", "text": "你好。"}],
                    "expression_state": "neutral",
                },
            }
        )

    def letter(route):
        info = route.request.post_data_json
        route.fulfill(
            json={
                "request_id": info["request_id"],
                "character_id": info["character_id"],
                "status": "completed",
                "source": "letter",
                "message_id": "letter:" + info["request_id"],
                "content_blocks": [
                    {"type": "message", "text": part} for part in ("第一段", "第二段", "第三段")
                ],
            }
        )

    base = urlsplit(page.url)
    origin = base.scheme + "://" + base.netloc
    page.route(origin + "/public/v2/presence/arrival", greet)
    page.route(origin + "/public/v2/letters", letter)
    observations = dict(entry=entry, apk_sha256=args.apk_sha256, engine=args.engine, deployed=baseline)
    wait("!!document.querySelector('.spot-art.drawn img')?.naturalHeight")
    dimensions = page.evaluate("""() => {
        const img=document.querySelector('.spot-art.drawn img');
        const pixels = img.getBoundingClientRect();
        return {url:new URL(img.currentSrc).pathname,natural:[img.naturalWidth,img.naturalHeight],
          css:[pixels.width,pixels.height],screenHeight:Math.ceil(pixels.height*devicePixelRatio),
          dpr:devicePixelRatio,phone:document.documentElement.dataset.snowPhone};
    }""")
    dimensions["resident"] = dimensions["url"] in hits
    observations["portrait"] = dimensions
    save()
    assert dimensions["phone"] == "android" and dimensions["dpr"] == 3 and dimensions["resident"]
    assert dimensions["screenHeight"] > 768
    if not baseline:
        assert dimensions["natural"][1] > 768
    page.evaluate("void testUI.host.openConnect()")
    box = page.locator("dialog[open]")
    box.locator("input[type=password]").first.fill(KEY)
    box.get_by_role("button", name="接通", exact=True).click()
    box.wait_for(state="detached")
    wait("testUI.host.configured() && !testUI.busy()")
    page.evaluate("""() => {
      const sample = window.firstDraw = {frames:0,live:0,stillAfterReady:0,overlap:0,ghost:0,earlyCanvas:0};
      function frame(){
        const stage=document.querySelector('#scene-stage');
        const still=document.querySelector('#stage-character-art');
        if (stage && still && stage.getBoundingClientRect().height>0) {
          const canvas=stage.querySelector('.single-spine canvas');
          const visible=el=>{
            if (!el || el.hidden) return false;
            const s=getComputedStyle(el);
            return s.visibility==='visible' && s.display!=='none' && +s.opacity>0 &&
              el.getBoundingClientRect().height>0;
          };
          sample.frames++;
          if (stage.dataset.spineReady==='true') {
            if (visible(canvas)) sample.live++;
            if (visible(still)) sample.stillAfterReady++;
            if (visible(still) && visible(canvas)) sample.overlap++;
            const old = stage.querySelectorAll('.stage-character-art-outgoing');
            if (Array.from(old).some(visible)) sample.ghost++;
          } else if(visible(canvas)) sample.earlyCanvas++;
        }
        if (!sample.finished) requestAnimationFrame(frame);
      }
      requestAnimationFrame(frame);
    }""")
    visit = page.locator(".spotlight [data-tour=visit]")
    actor = page.locator(".spotlight").get_attribute("data-snow-character")
    visit.click()
    wait(
        "location.hash==='#chat' && testUI.host.currentThread()?.channel==='in_person' && !testUI.host.busy()"
    )
    page.locator("#arrival-curtain").wait_for(state="hidden")
    wait("firstDraw.live>=8")
    frames = page.evaluate("() => { firstDraw.finished=true; return firstDraw; }")
    observations["frames"] = frames
    observations["greeting"] = dict(first=len(arrivals))
    save()
    if not baseline:
        assert frames["overlap"] == frames["ghost"] == frames["earlyCanvas"] == frames["stillAfterReady"] == 0
        assert len(arrivals) == 1
    page.locator("#stage-more").click()
    page.get_by_role("menuitem", name="用通讯器聊").click()
    wait("testUI.host.currentThread()?.channel==='text' && !testUI.busy()")
    page.locator("#go-in-person").click()
    wait("testUI.host.currentThread()?.channel==='in_person' && !testUI.busy()")
    page.locator("#arrival-curtain").wait_for(state="hidden")
    observations["greeting"]["switch"] = len(arrivals)
    save()
    if not baseline:
        assert len(arrivals) == 1
    page.locator("#stage-more").click()
    page.get_by_role("menuitem", name="首页", exact=True).click()
    page.locator(f'.spotlight[data-snow-character="{actor}"] [data-tour=visit]').click()
    wait("location.hash==='#chat' && testUI.host.currentThread()?.channel==='in_person' && !testUI.busy()")
    page.locator("#arrival-curtain").wait_for(state="hidden")
    observations["greeting"].update(revisit=len(arrivals), different=len(set(arrivals)))
    save()
    if not baseline:
        assert len(arrivals) == len(set(arrivals)) == 2
    page.locator("#stage-more").click()
    page.get_by_role("menuitem", name="首页", exact=True).click()
    wait("location.hash==='#home' && !testUI.host.busy()")
    page.evaluate("""async () => {
      const {host}=testUI;
      await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false}}},true);
      await (await host.features()).proactive.enable({acceptedCostNotice:true,duration:"tab"});
    }""")
    cid = LIFU if actor != LIFU else MIYA
    for _ in range(2):
        assert page.evaluate(
            "async id => (await (await testUI.host.features()).proactive.letter(id)).ok", cid
        )
    page.wait_for_timeout(250)
    counts = page.evaluate(
        """async id => {
      const {host}=testUI;
      const badge=s=>Number(document.querySelector(s)?.textContent||0);
      return {unread:host.unread(id),badges:badge('.tab-dot:not([hidden])'),
        room:badge('#character-list [data-character="'+id+'"] .badge'),
        stored:(await host.messagesOf(id)).filter(m=>m.source==='letter').map(m=>m.bubbles||1),
        phone:events.filter(e=>e.op==='phoneMessage').map(e=>e.bubbles||1)};
    }""",
        cid,
    )
    observations["bubbles"] = counts
    save()
    if not baseline:
        assert counts["stored"] == [3, 3] and counts["phone"][-2:] == [3, 3]
        assert counts["unread"] == counts["badges"] == counts["room"] == 6
    page.evaluate("id=>SnowPhone.open('thread',id,'',false)", cid)
    wait("location.hash==='#chat' && testUI.host.currentThread()?.channel==='text' && !testUI.busy()")
    counts["afterOpen"] = page.evaluate("id=>testUI.host.unread(id)", cid)
    save()
    if not baseline:
        assert counts["afterOpen"] == 0
        page.locator("#go-in-person").click()
        wait("testUI.host.currentThread()?.channel==='in_person' && !testUI.busy()")
        page.locator("#arrival-curtain").wait_for(state="hidden")
        observations["greeting"]["notificationToStage"] = len(arrivals)
        save()
        assert len(set(arrivals)) == len(arrivals) == 3
    return observations


def menu(page, wait, args, entry):
    """Follow only visible controls from home. Do not authenticate or show private material."""
    from tests.browser.site import KEY

    body = page.locator("#page-surface .pbody")
    info = dict(apk_sha256=args.apk_sha256, entry=entry, engine=args.engine, guest=True)
    assert page.evaluate("!testUI.host.state.account?.signed_in && !testUI.host.configured()")
    page.evaluate("SnowPhone.insets(35,22,0)")

    def shot(name):
        page.wait_for_timeout(450)
        page.screenshot(path=args.output / (name + ".png"))

    def me():
        page.locator(".tabs [data-tab=me]").tap()
        wait("!!document.querySelector('#phone-settings')")
        body.get_by_text("通讯线路", exact=True).first.wait_for()

    me()
    shot("my")
    option = page.locator("#phone-settings")
    assert option.is_visible()
    option.tap()
    wait("events.filter(e=>e.op==='phoneOptions').length===1")
    info["options"] = True
    body.get_by_text("通讯线路", exact=True).first.tap()
    page.wait_for_url("**/#page/line")
    body.get_by_text("接通线路", exact=True).first.wait_for()
    shot("line")
    info["line"] = True
    me()
    body.get_by_text("聊天", exact=True).first.tap()
    page.wait_for_url("**/#page/chat")
    switch = body.get_by_role("switch", name="她们主动发消息")
    switch.wait_for()
    switch.scroll_into_view_if_needed()
    shot("chat")
    info["letter"] = True
    assert body.get_by_text("主动消息免打扰", exact=True).first.count()
    page.locator(".tabs [data-tab=home]").tap()
    direct = page.locator(".terminal-links [data-tour=line]")
    direct.get_by_text("通讯线路", exact=True).wait_for()
    direct.get_by_text("接入 API", exact=True).wait_for()
    direct.scroll_into_view_if_needed()
    shot("home")
    direct.tap()
    box = page.locator("dialog[open]")
    box.locator("input[type=password]").first.wait_for()
    info["homeDisconnected"] = "connect"
    box.locator("input[type=password]").first.fill(KEY)
    box.get_by_role("button", name="接通", exact=True).click()
    box.wait_for(state="detached")
    wait("testUI.host.configured() && !testUI.busy()")
    direct.get_by_text("管理 API", exact=True).wait_for()
    direct.scroll_into_view_if_needed()
    shot("home-ready")
    direct.tap()
    page.wait_for_url("**/#page/line")
    body.get_by_text("换一条线路", exact=True).first.wait_for()
    info["homeConnected"] = "line"
    assert not page.locator("dialog[open]").count()
    (args.output / "menu.json").write_text(json.dumps(info, indent=2), "utf8")
