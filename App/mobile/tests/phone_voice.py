"""Run the real fingerprinted web player, navigation and persistence in the phone lab."""


def exit_cases(page, site, actor, wait, group, other):
    checks = []
    run = page.evaluate

    def passed(name):
        checks.append(name)
        print("voice check", name, flush=True)

    def enter():
        run("id=>testUI.openCharacter(id)", actor)
        wait("location.hash==='#chat' && testUI.host.currentThread().channel==='in_person'")
        wait("!testUI.busy()")

    def counters():
        return run("[playback.starts,playback.stops]")

    def manual():
        before = counters()[0]
        run("projectSnowVoice.toggle(playback.saved)")
        wait(f"playback.starts==={before + 1}")
        return before + 1

    def stopped(n):
        assert counters() == [n, n]
        assert run("!document.querySelector('.speaking-now:not([hidden])')")

    enter()
    assert run("""()=>{
      playback.saved=testUI.host.currentThread().messages.findLast(m=>m.role==='assistant'&&m.voiceProof);
      return !!playback.saved;
    }""")
    n = manual()
    field = page.locator("#message-input")
    field.focus()
    run("SnowPhone.insets(30,20,320)")
    wait("document.documentElement.hasAttribute('data-phone-typing')")
    assert run("SnowPhone.back() && location.hash==='#chat' && document.activeElement.id!=='message-input'")
    run("SnowPhone.insets(30,20,0)")
    wait("!document.documentElement.hasAttribute('data-phone-typing')")
    run("void testUI.host.openConnect()")
    page.wait_for_selector("dialog[open]")
    assert run("SnowPhone.back() && location.hash==='#chat'")
    page.locator("dialog[open]").wait_for(state="hidden")
    run("testUI.go('chat')")
    assert counters() == [n, n - 1]
    passed("keyboard, dialog and same chat preserve playback")
    run("document.querySelector('.tabs [data-tab=home]').click()")
    assert run("location.hash==='#home'")
    stopped(n)
    passed("home tab stops manual playback")
    enter()
    n = manual()
    run("document.getElementById('open-contacts').click()")
    assert run("location.hash==='#list'")
    stopped(n)
    passed("in-page back")
    enter()
    n = manual()
    run("id=>testUI.openCharacter(id)", other)
    stopped(n)
    passed("switch character")
    enter()
    n = manual()
    run("id=>testUI.openGroup(id)", group)
    wait("testUI.host.groups().visible")
    stopped(n)
    n = manual()
    run("document.querySelector('.tabs [data-tab=me]').click()")
    stopped(n)
    passed("switch group and leave group via settings tab")
    enter()
    run("testUI.host.openDrawer('transcript-panel')")
    replay = page.locator("#transcript-panel .replay-speech").last
    replay.tap()
    wait(f"playback.starts==={n + 1}")
    n += 1
    assert run("SnowPhone.back() && location.hash==='#chat'")
    stopped(n)
    assert site.count("voice") == 1
    passed("cached transcript replay, no repeat synthesis")
    # Stop a manual replay while its actual Web Audio continuation is delayed.
    # Exit by browser history, immediately return to the same person and start
    # another replay. The first decode must neither play nor stop the new one.
    run("testUI.go('list');testUI.go('chat');playback.hold='decode';projectSnowVoice.toggle(playback.saved)")
    wait("!!playback.release")
    run("history.back()")
    wait("location.hash==='#list' && document.getElementById('chat-app').dataset.view==='list'")
    enter()
    n = manual()
    run("playback.release(); SnowPhone.pause(); SnowPhone.resume()")
    page.wait_for_timeout(200)
    assert counters() == [n, n - 1]
    assert run("SnowPhone.back() && location.hash===testUI.afterBack")
    stopped(n)
    passed("late decode, browser back and immediate replay in a fresh visit")
    # The response has already been produced by the offline server. Hold its
    # receipt on the browser side, without aborting, paying or retrying.
    for phase in ("chat", "speech", "decode"):
        enter()
        original = site.count("voice")
        run(
            """phase=>{
          playback.hold=phase;
          playback.last=testUI.host.submitUserBlocks([{type:'speech',text:'合成测试'}]);
        }""",
            phase,
        )
        wait("!!playback.release")
        assert run("SnowPhone.back() && location.hash===testUI.afterBack")
        run("testUI.go('chat');playback.release()")
        assert run("playback.last")
        wait("!testUI.busy()")
        assert run("""async ()=>{
          const m=testUI.host.currentThread().messages.at(-1);
          const row=await testUI.host.storeGet("messages",m.id);
          return row?.role==='assistant' && row.status==='sent' && row.requestId===m.requestId;
        }""")
        page.wait_for_timeout(260)
        stopped(n)
        assert site.count("voice") == original + (0 if phase == "chat" else 1)
        passed("late " + phase + " saved, silent after re-entry")
    run("void testUI.host.submitUserBlocks([{type:'speech',text:'新的合成测试'}])")
    wait(f"playback.starts==={n + 1}")
    n += 1
    run("playback.elapsed+=.4")
    wait("playback.lip.at(-1)===true")
    assert run("SnowPhone.back() && location.hash===testUI.afterBack && playback.lip.at(-1)===false")
    stopped(n)
    passed("fresh auto reply in same room, synchronous mouth off")
    enter()
    # Same JavaScript turn: the IndexedDB read in submitUserBlocks has not
    # even returned yet when the old room closes.
    prior = site.count("voice")
    assert run("""async ()=>{
      const pending=testUI.host.submitUserBlocks([{type:'speech',text:'等待本地读取'}]);
      SnowPhone.back();
      testUI.go('chat');
      return await pending;
    }""")
    wait("!testUI.busy()")
    assert run("""async ()=>{
      const m=testUI.host.currentThread().messages.at(-1);
      return (await testUI.host.storeGet("messages",m.id))?.status==='sent';
    }""")
    assert site.count("voice") == prior
    stopped(n)
    passed("exit before local thread read completes")
    if page.context.browser.browser_type.name == "chromium":
        page.emulate_media(reduced_motion="no-preference")
        run("""async()=>{
          await testUI.host.saveUiPreferences({dynamicPortraits:true});
          testUI.host.renderStage();
        }""")
        wait("!!document.querySelector('#scene-stage[data-spine-ready=true] canvas')")
        run("void testUI.host.submitUserBlocks([{type:'speech',text:'动态表情测试'}])")
        wait(f"playback.starts==={n + 1}")
        n += 1
        run("playback.elapsed+=.28")
        wait("playback.lip.at(-1)===true && testUI.mouth()===true")
        assert run("SnowPhone.back() && playback.lip.at(-1)===false && testUI.mouth()!==true")
        stopped(n)
        page.emulate_media(reduced_motion="reduce")
        passed("dynamic Spine canvas and audio-clock mouth")
        enter()
    field.fill("保留测试草稿")
    run("""()=>{
      SnowPhone.pause();
      Object.defineProperty(document,"hidden",{configurable:true,value:true});
      document.dispatchEvent(new Event("visibilitychange"));
    }""")
    wait("""(async()=>{
      const row=await testUI.host.storeGet("app_state","drafts");
      const stored=row?.values?.[testUI.host.state.composerDraftKey];
      return stored===document.getElementById("message-input").value;
    })()""")
    run("""()=>{
      delete document.hidden;
      document.dispatchEvent(new Event("visibilitychange"));
      SnowPhone.resume();
    }""")
    assert field.input_value() == "保留测试草稿"
    passed("draft persisted in the chat store across visibility and native pause/resume")
    page.locator("#stage-activities").tap()
    sheet = page.locator("dialog.activity-sheet[open]")
    sheet.locator("[data-kind=truth]").tap()
    sheet.get_by_role("button", name="在这里开始", exact=True).tap()
    game = page.locator(".play-chat-controls")
    game.locator("textarea").fill("仅本局")
    game.get_by_role("button", name="回答", exact=True).tap()
    game.get_by_role("button", name="记入手账", exact=True).wait_for()
    assert page.locator(".play-chat-stage .plate").is_visible()
    game.get_by_role("button", name="记入手账", exact=True).tap()
    wait("!testUI.host.state.playingActivity")
    assert field.input_value() == "保留测试草稿"
    field.fill("")
    passed("inline truth game with fixture response preserves chat draft")
    n = manual()
    page.locator("#stage-more").tap()
    page.get_by_text("离开芬妮身边，用通讯器聊", exact=True).tap()
    wait("testUI.host.currentThread().channel==='text' && !testUI.busy()")
    stopped(n)
    passed("leave face-to-face through its menu")
    assert run("""()=>testUI.host.submitUserBlocks(
      [{type:"message",text:"语音测试"}], {replyAs:"voice"})""")
    note = page.locator("#timeline .voice-note[data-hear]").last
    note.tap()
    wait(f"playback.starts==={n + 1}")
    n += 1
    page.locator("#open-contacts").tap()
    wait("location.hash==='#list'")
    stopped(n)
    passed("tap a text-chat voice message, then tap the visible list button")
    run("id=>testUI.openGroup(id)", group)
    form = page.locator(".group-composer")
    form.locator("textarea[aria-label]").first.fill("芬妮，发一条语音。")
    form.locator(".csend").tap()
    group_note = page.locator(".voice-note[data-hear]:visible").last
    group_note.tap()
    wait(f"playback.starts==={n + 1}")
    n += 1
    assert run("SnowPhone.back() && location.hash===testUI.afterBack")
    stopped(n)
    passed("tap a group voice message and back out")
    run("id=>testUI.openGroup(id)", group)
    wait("!testUI.host.groups().busy")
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
    wait(f"playback.starts==={n + 1}")
    n += 1
    wait("!testUI.host.groups().busy")
    assert run("""async ()=>{
      const groups=testUI.host.groups(), rows=await groups.client.store.state(groups.selectedId);
      const messages=rows.messages.filter(m=>m.role==='character');
      return messages.length>=2 && messages.every(m=>m.voiceProof);
    }""")
    assert run("SnowPhone.back()")
    wait("!testUI.host.groups().gathering")
    stopped(n)
    run("SnowPhone.pause();SnowPhone.resume();playback.elapsed+=10")
    page.wait_for_timeout(600)
    stopped(n)
    passed("exit active gathering with a second voiced line queued, then resume")
    return checks
