"""Exercise the signed phone CSS and current site's real controls on synthetic records."""

from mobile.tests.phone_cloud import register

GEOMETRY = """step => {
  const get = sel => document.querySelector(sel), panel=get("dialog.xiaoji-tour[open]");
  const anchor=get("[data-tour-active]"), card=get(".tour-bubble"), arrow=get(".tour-arrow");
  if (!panel || !panel.contains(document.activeElement) || !anchor || !arrow || !card ||
      panel.dataset.step !== String(step) || anchor.disabled ||
      !anchor.getAttribute("aria-describedby")?.includes("xiaoji-tour-copy")) return null;
  const rect = el => el.getBoundingClientRect(), a=rect(anchor), b=rect(card), line=rect(arrow),
        ring=rect(get(".tour-ring")), nav=rect(get(".tabs")), root=document.documentElement;
  const xy = r => [r.left,r.top,r.right,r.bottom].map(x=>+x.toFixed(2));
  const near = (x,y) => Math.abs(x-y)<1.8;
  const ime=parseFloat(root.style.getPropertyValue('--phone-ime'))||0;
  const safe = r => r.left >= -1 && r.right <= innerWidth+1 && r.top >= 27
      && r.bottom <= innerHeight-Math.max(ime,20)+1;
  const next=panel.querySelector('footer .primary'), btn=rect(next);
  const body=panel.querySelector('.tour-step'), paragraph=rect(body.querySelector('p'));
  const nextHit=document.elementFromPoint((btn.left+btn.right)/2,(btn.top+btn.bottom)/2);
  const x=+arrow.dataset.tipX,y=+arrow.dataset.tipY;
  const vertical=line.height>line.width;
  const pointed = vertical
      ? x >= a.left && x <= a.right && near((line.left+line.right)/2,x)
        && ((near(y,a.top) && near(line.bottom,y) && near(line.top,b.bottom)) ||
            (near(y,a.bottom) && near(line.top,y) && near(line.bottom,b.top)))
      : y >= a.top && y <= a.bottom && near((line.top+line.bottom)/2,y)
        && ((near(x,a.left) && near(line.right,x) && near(line.left,b.right)) ||
            (near(x,a.right) && near(line.left,x) && near(line.right,b.left)));
  const gap=Math.max(a.top-b.bottom,b.top-a.bottom,a.left-b.right,b.left-a.right);
  return {step, viewport:[innerWidth,innerHeight], target:xy(a), bubble:xy(b), nav:xy(nav),
    layer:xy(rect(panel)),scroll:panel.scrollTop,footer:xy(btn),ime,
    more:panel.hasAttribute('data-phone-more'),textScroll:body.scrollTop,
    visibleLines:Math.floor((rect(body).bottom-paragraph.top-parseFloat(
      getComputedStyle(body.querySelector('p')).paddingTop))/parseFloat(
        getComputedStyle(body.querySelector('p')).lineHeight)),
    textOverflow:body.scrollHeight-body.clientHeight,
    lastLine:paragraph.bottom<=rect(body).bottom+1 && paragraph.bottom<=btn.top,
    next:safe(btn) && next.contains(nextHit) && btn.bottom<=b.bottom+1,
    tip:[x,y], gap:+gap.toFixed(2), safe:safe(a)&&safe(b), pointed, targetInNav:!!anchor.closest('.tabs'),
    ring:near(ring.left,a.left-4)&&near(ring.top,a.top-4)&&near(ring.right,a.right+4)&&near(ring.bottom,a.bottom+4),
    widthOK:card.scrollWidth<=card.clientWidth+1, font:getComputedStyle(root).getPropertyValue('--fs'),
    keyboard:root.hasAttribute('data-phone-typing')};
}"""


def review_tour(page, wait, folder, mode):
    page.set_viewport_size({"width": 320, "height": 568})
    run = page.evaluate
    run(
        """mode=>{
      const root=document.documentElement;
      root.style.setProperty("--fs","1.27");
      if(mode!=="web") SnowPhone.insets(28,20,0);
      if(mode!=="app"){
        root.style.setProperty("--safe-t","28px");root.style.setProperty("--safe-b","20px");
      }
    }""",
        mode,
    )
    run("window.capturePosition=" + GEOMETRY)
    run("""() => {
      const observer=new MutationObserver(()=>{
        if(!document.querySelector('dialog.xiaoji-tour[open] [autofocus]')) return;
        observer.disconnect();
        requestAnimationFrame(()=>{window.firstPosition=capturePosition(1)});
      });
      observer.observe(document.body,{subtree:true,childList:true});
    }""")
    register(page)
    wait("!!window.firstPosition && !document.querySelector('dialog[open]:not(.xiaoji-tour)')")
    assert run("location.hash==='#home' && !document.querySelector('#timeline [data-message-menu]')")
    rows = {"initial": run("firstPosition")}
    for phase in ["initial", "settled", "moved"]:
        if phase == "moved":
            run("document.querySelector('#home-surface').scrollTop -= 36")
        if phase != "initial":
            page.locator("#toast").wait_for(state="hidden")
            run("""()=>Promise.allSettled(document.getAnimations().filter(a=>
                a.effect?.getTiming?.()?.iterations!==Infinity).map(a=>a.finished))""")
            page.wait_for_timeout(600)
            rows[phase] = run(GEOMETRY, 1)
        page.screenshot(path=folder / (phase + ".png"))
    if mode == "app":
        run("document.documentElement.style.setProperty('--fs','1')")
        wait("capturePosition(1)?.font==='1' && capturePosition(1).pointed && capturePosition(1).next")
        rows["normal"] = run(GEOMETRY, 1)
        page.screenshot(path=folder / "normal.png")
    print(mode, "tutorial gaps and footer", [(r["gap"], r["next"]) for r in rows.values()], flush=True)
    return dict(mode=mode, frames=rows)


def surface_cases(page, wait, folder, engine):
    from tests.browser.site import FENNI, KEY, LIFU

    run = page.evaluate
    dialog = page.locator("dialog.xiaoji-tour[open]")
    geometry = []
    checks = []

    def passed(label):
        checks.append(label)
        print("surface", label, flush=True)

    def anchor(step, ime=0):
        for _ in range(60):
            row = run(GEOMETRY, step)
            if (
                row
                and row["ring"]
                and row["pointed"]
                and row["gap"] > 12
                and row["ime"] == ime
                and row["next"]
            ):
                break
            page.wait_for_timeout(50)
        print("geometry", row, flush=True)
        assert row and row["safe"] and row["widthOK"] and row["ring"] and row["pointed"]
        assert row["gap"] > 12 and row["font"] == "1.27" and row["keyboard"] == bool(ime)
        assert row["ime"] == ime and row["next"] and row["layer"] == [0, 0, 320, 568] and row["scroll"] == 0
        geometry.append(row)
        return row

    assert page.locator("#go-home").is_hidden() and page.locator(".list-title").is_visible()
    assert run("SnowPhone.back() && location.hash==='#home'")
    page.set_viewport_size({"width": 320, "height": 568})
    run("""() => {
      document.documentElement.style.setProperty('--fs','1.27');
      SnowPhone.insets(28,20,0);
    }""")
    wait("document.documentElement.style.getPropertyValue('--phone-top')==='28px'")
    assert run(r"""() => {
      const hello=document.querySelector('.hello .welcome');
      return hello.firstElementChild.matches('.xiaoji') && !!hello.querySelector('h1')
        && /^\d{2}:\d{2}$/.test(hello.querySelector('time').textContent)
        && ['早上','中午','晚上'].includes(hello.querySelector('.local-period').textContent);
    }""")
    page.locator(".welcome .xiaoji").tap()
    link = page.get_by_role("link", name="去官网看看")
    assert link.get_attribute("href") == "/official/" and not link.get_attribute("target")
    assert run("SnowPhone.back() && location.hash==='#home'")
    link.wait_for(state="detached")
    passed("single list header, local greeting, exact same-window official link and back")
    register(page)
    dialog.wait_for()
    assert "API Key" in dialog.inner_text()
    first = anchor(1)
    assert first["lastLine"] and first["textOverflow"] <= 1 and not first["more"]
    # Save only the tutorial on the synthetic home, never the registration or conversation screens.
    wait("!document.querySelector('dialog[open]:not(.xiaoji-tour)') && location.hash==='#home'")
    assert not page.locator(
        "input[type=password]:visible, .settings-email:visible, #timeline [data-message-menu]:visible"
    ).count()
    page.locator("#toast").wait_for(state="hidden")
    page.screenshot(path=folder / f"tour-{engine}-320.png")
    run("document.querySelector('#home-surface').scrollTop -= 36")
    wait(
        "document.querySelector('[data-tour-active]').getBoundingClientRect().top > "
        + str(first["target"][1] + 10)
    )
    moved = anchor(1)
    assert moved["tip"] != first["tip"] and moved["bubble"] != first["bubble"]
    run("SnowPhone.insets(28,20,205)")
    short = anchor(1, 205)
    assert short["more"] and short["textOverflow"] > 1 and short["visibleLines"] >= 1
    page.screenshot(path=folder / f"tour-{engine}-ime.png")
    body = dialog.locator(".tour-step")
    if engine == "chromium":
        body.hover()
        page.mouse.wheel(0, 360)
        passed("Chromium mouse wheel sent to overflowing tutorial text")
    else:
        # Wheel input is unsupported in Playwright's mobile WebKit context.
        body.evaluate("node=>node.scrollTo(0,node.scrollHeight)")
        passed("WebKit programmatic scroll; footer uses touch input")
    wait("!document.querySelector('.xiaoji-tour').hasAttribute('data-phone-more')")
    end = anchor(1, 205)
    assert end["lastLine"] and end["textScroll"] > 0
    if engine == "chromium":
        body.evaluate("node=>node.scrollTop=0")
        wait("document.querySelector('.xiaoji-tour').hasAttribute('data-phone-more')")
        devtools = page.context.new_cdp_session(page)
        box = body.bounding_box()
        x = box["x"] + box["width"] * 0.55
        y = box["y"] + box["height"] * 0.9
        for _ in range(4):
            for i in range(7):
                devtools.send(
                    "Input.dispatchTouchEvent",
                    {
                        "type": "touchStart" if not i else "touchMove",
                        "touchPoints": [{"x": x, "y": y - i * box["height"] * 0.125}],
                    },
                )
                page.wait_for_timeout(20)
            devtools.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
            page.wait_for_timeout(180)
            position = run(GEOMETRY, 1)
            print("touch scroll", position["textScroll"], position["textOverflow"], flush=True)
            assert position["textScroll"] > 0
            if not position["more"]:
                break
        devtools.detach()
        wait("!document.querySelector('.xiaoji-tour').hasAttribute('data-phone-more')")
        assert anchor(1, 205)["lastLine"]
        passed("Chromium touch swipes reach last text line")
    page.screenshot(path=folder / f"tour-{engine}-end.png")
    dialog.get_by_text("下一步", exact=True).tap()
    assert anchor(2, 205)["textScroll"] == 0
    run("SnowPhone.insets(28,20,0)")
    anchor(2)
    assert "消息列表" in dialog.inner_text()
    assert run("SnowPhone.back() && location.hash==='#home'")
    dialog.wait_for(state="detached")
    assert run("localStorage.getItem('project-snow-public:tour:1')==='2'")
    page.locator(".welcome .xiaoji").tap()
    page.get_by_text("继续教程", exact=True).tap()
    anchor(2)
    # The loopback phone fixture offers a simulated draw with a real consent screen.
    # In this mode the tour states the eligibility, recipient and charges explicitly.
    for n, expected in (
        (3, ("小聚", "群聊")),
        (4, ("角色声音", "年满 18 周岁", "抽一个", "角色录音交给百炼", "试听和朗读", "计费")),
        (5, ("用量", "同步")),
    ):
        dialog.get_by_text("下一步", exact=True).click()
        anchor(n)
        assert all(word in dialog.inner_text() for word in expected)
    dialog.get_by_text("知道了", exact=True).tap()
    dialog.wait_for(state="detached")
    assert run("localStorage.getItem('project-snow-public:tour:1')==='done'")
    passed("new account tour follows moving target, closes before home and resumes through all five steps")
    page.set_viewport_size({"width": 320, "height": 720})
    run("void testUI.host.openConnect()")
    box = page.locator("dialog[open]")
    box.locator("input[type=password]").first.fill(KEY)
    box.get_by_role("button", name="接通", exact=True).click()
    box.wait_for(state="detached")
    for meet, count in [(True, 4), (False, 6)]:
        run(
            """([meet,n])=>{const {host}=testUI;
            void host.groups().composeGroup(host.state.characters.slice(0,n).map(c=>c.character_id),
                {gathering:meet});}""",
            [meet, count],
        )
        form = page.get_by_role("dialog", name="发起小聚" if meet else "新建群聊")
        form.get_by_role("button", name="开始小聚" if meet else "创建群聊", exact=True).tap()
        confirm = page.get_by_role(
            "dialog", name="多人小聚会消耗更多额度" if meet else "大群聊天会消耗更多额度"
        )
        confirm.get_by_text(f"已选 {count} 位角色", exact=False).wait_for()
        confirm.get_by_role("button", name="取消", exact=True).tap()
        confirm.wait_for(state="detached")
        assert run("testUI.host.groups().client.store.state().then(s=>!s.groups.length)")
        assert run("SnowPhone.back()")
        form.wait_for(state="detached")
    passed("four-person gathering and six-person group warn before creation, cancellation creates nothing")
    arrivals = []

    def greet(route):
        assert not route.request.headers.get("x-snow-recovery-only")
        data = route.request.post_data_json
        arrivals.append(data["arrival_id"])
        route.fulfill(
            json={
                "arrival_id": data["arrival_id"],
                "character_id": data["character_id"],
                "reaction": {
                    "content_blocks": [{"type": "speech", "text": "来了。"}],
                    "expression_state": "neutral",
                },
            }
        )

    page.route("**/public/v2/presence/arrival", greet)
    field = page.locator("#message-input")

    def arrived():
        wait("!testUI.host.busy() && testUI.host.currentThread()?.channel==='in_person'")
        page.locator("#arrival-curtain").wait_for(state="hidden")
        assert field.get_attribute("placeholder") == "发点什么"

    assert run("key=>testUI.host.visitCharacter(key)", FENNI)
    arrived()
    assert len(arrivals) == 1
    page.locator("#stage-more").tap()
    page.get_by_text("离开芬妮身边，用通讯器聊", exact=True).tap()
    wait("!testUI.host.busy() && testUI.host.currentThread()?.channel==='text'")
    assert field.get_attribute("placeholder") == "发点什么"
    field.focus()
    run("SnowPhone.insets(28,20,266)")
    wait("document.documentElement.hasAttribute('data-phone-typing')")
    assert run("SnowPhone.back() && location.hash==='#chat' && document.activeElement.id!=='message-input'")
    run("SnowPhone.insets(28,20,0)")
    wait("!document.documentElement.hasAttribute('data-phone-typing')")
    page.locator("#go-in-person").tap()
    arrived()
    assert len(arrivals) == 1
    assert run("SnowPhone.back() && location.hash==='#home'")
    # Match test_visit_intent: Back alone is free. An explicit home visit is
    # a new encounter even if the last thread was left on the stage.
    colocated = run("!!testUI.host.state.scene?.co_located")
    assert colocated and len(arrivals) == 1
    assert run("key=>testUI.host.visitCharacter(key)", FENNI)
    arrived()
    print("home after face", colocated, "arrival count", len(arrivals), flush=True)
    assert len(arrivals) == len(set(arrivals)) == 2
    page.locator("#stage-more").tap()
    page.get_by_text("离开芬妮身边，用通讯器聊", exact=True).tap()
    wait("!testUI.host.busy() && testUI.host.currentThread()?.channel==='text'")
    assert run("SnowPhone.back() && location.hash==='#home'")
    assert len(arrivals) == 2
    assert run("key=>testUI.host.visitCharacter(key)", FENNI)
    arrived()
    print("home after leaving in-person", len(arrivals), flush=True)
    assert len(arrivals) == len(set(arrivals)) == 3
    assert run("SnowPhone.back() && location.hash==='#home'")
    passed("exact prompt, keyboard back, face to text to face one arrival, home creates new arrival")
    run(
        """async key=>{
      const {host}=testUI,at=+new Date(2026,1,2,23,59,50), NativeDate=Date;
      let time=at;
      window.Date=class extends NativeDate {
        constructor(...args){super(...(args.length?args:[time]))}
        static now(){return time}
      };
      document.dispatchEvent(new Event('visibilitychange'));
      host.state.birthdayCalendar=[]; host.state.birthdaysToday=[];
      const thread=await host.dbGetThread(key);
      // Older records without source are normalized by the real IndexedDB reader.
      // Bypassing it would create an ineligible in-memory bubble.
      await host.dbPutThread(thread);
      await host.storePut('messages',{id:'local',role:'assistant',characterId:key,status:'sent',
        conversationSegmentId:thread.conversationSegmentId,communicationChannel:'text',
        createdAt:at,contentBlocks:[{type:'message',text:'synthetic-unread'}]});
      await host.saveUiPreferences({unread:{[key]:1}},true);
      await host.reloadHistory();
      host.renderHome();
      window.advance=()=>{time+=12000;document.dispatchEvent(new Event('visibilitychange'));};
    }""",
        LIFU,
    )
    page.locator(".spot-line").filter(has_text="synthetic-unread").wait_for()
    assert run("key=>testUI.host.state.threads.get(key).messages[0].source==='chat'", LIFU)
    run("advance()")
    # This account has a second, recent in-person thread. Its legitimate
    # headline may replace the old preview once the local date changes.
    wait("""!document.querySelector('.hello p,.waiting')
        && !document.querySelector('#home-surface').textContent.includes('synthetic-unread')
        && !document.querySelector('#home-surface').textContent.includes('在等你回复')""")
    assert run(
        """async key=>{
          const {host}=testUI, thread=host.state.threads.get(key);
          return host.unread(key)===1 && thread.messages.length===1 &&
            (await host.storeGet('app_state','ui_preferences'))?.unread?.[key]===1 &&
            (await host.storeGet('messages','local'))?.characterId===key;
        }""", LIFU
    )
    passed("local midnight removes only home preview, retaining previous unread and thread")
    return dict(checks=checks, geometry=geometry, arrivals=len(arrivals))


def gathering_size(page, wait):
    """Keep slow editing gestures out of the precisely timed queued-voice exit."""
    run = page.evaluate
    page.locator(".start-gathering").tap()
    page.locator("dialog[open] [data-place]").first.wait_for()
    assert run("""()=>{
      const place=testUI.host.movementCatalog().find(x=>x.display_name)?.display_name;
      const places=[...document.querySelectorAll('dialog[open] [data-place]')];
      const button=places.find(b=>b.dataset.place===place);
      button?.click();
      return !!button;
    }""")
    page.locator("dialog[open] .sheet-foot .primary").tap()
    page.locator("#chat-app[data-surface='in_person:gathering']").wait_for()
    wait("!testUI.host.groups().busy")
    page.set_viewport_size({"width": 320, "height": 700})
    run("""()=>{
      const style = document.documentElement.style;
      style.setProperty("--fs", "1.27");
      style.setProperty("--safe-l", "8px"); style.setProperty("--safe-r", "8px");
      SnowPhone.insets(28,20,0);
    }""")
    field = page.locator(".group-composer.in-scene .composer-row textarea")
    field.wait_for()
    wait(
        "innerWidth===320 && innerHeight===700 && !document.documentElement.hasAttribute('data-phone-typing')"
    )
    page.wait_for_timeout(320)
    layout = field.evaluate("""el=>{
      const c=getComputedStyle(el), pen=document.createElement("canvas").getContext("2d");
      const text=getComputedStyle(el,"::placeholder");
      pen.font = text.fontSize+" "+text.fontFamily;
      const available=el.clientWidth-parseFloat(c.paddingLeft)-parseFloat(c.paddingRight);
      const needed=pen.measureText(el.placeholder).width;
      const row=el.closest(".composer-row"), bounds=el.getBoundingClientRect();
      const controls=[...row.querySelectorAll('button,textarea')].filter(n=>n.getClientRects().length);
      const hit=controls.every(node=>{
        const r=node.getBoundingClientRect();
        return r.left>=7 && r.right<=313 && r.top>=27 && r.bottom<=681 &&
          node.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
      });
      return testUI.gatheringLayout={viewport:[innerWidth,innerHeight],fontScale:1.27,sideInset:8,
        available,needed,bounds:[bounds.left,bounds.right],prompt:el.placeholder==="发点什么",
        hit,controls:controls.length,nowrap:row.scrollWidth<=row.clientWidth+1};
    }""")
    print("gathering controls", layout, flush=True)
    assert layout["available"] >= layout["needed"] and layout["prompt"]
    assert layout["controls"] >= 3 and layout["hit"] and layout["nowrap"]
    assert not field.input_value()
    field.tap()
    field.fill("临时草稿")
    send = page.locator(".group-composer.in-scene .csend")
    send.tap(trial=True)
    field.fill("")
    field.blur()
    return layout
