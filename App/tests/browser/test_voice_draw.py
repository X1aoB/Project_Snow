"""Her voice, drawn from her recordings in the visitor's own Bailian account, and then reading her own lines."""
import re
import time

import pytest

from tests.browser.site import FENNI, MIYA, VOICE_KEY, Site
from tests.test_voice_draw import NO_GAME_OWNER, OPEN, build_library, tone

assert OPEN == FENNI and NO_GAME_OWNER == MIYA


@pytest.fixture(scope="module")
def running_site(tmp_path_factory):
    folder = tmp_path_factory.mktemp("voices")
    with Site(folder, voice_draw_v1=True, voice_library_root=build_library(folder / "library"),
              enabled_providers=("deepseek", "openai", "dashscope")).running() as site:
        yield site


def eventually(me, check, seconds=10):
    """Wait on the server's side. Requests pass through the test's own routing, so the page has to keep turning."""
    deadline = time.monotonic() + seconds
    while not (answer := check()):
        assert time.monotonic() < deadline, "never happened"
        me.page.wait_for_timeout(50)
    return answer


def profile(me, person):
    me.run("await host.openCharacter(value); host.openDrawer('info-panel');", person)
    return me.page.locator("#info-panel")


def test_voice_estimate_handles_legacy_rows_replays_and_unknown_charges(visitor):
    me = visitor(phone=True)
    result = me.run("""const {voiceUsage, voiceReceipt}=await import('/ui/voice-usage.js');
        const {dayKey}=await import('/ui/dom.js'), day=dayKey(), key='voice_usage_v1:'+day+':'+value;
        await host.storePut('app_state',{key,day,characterId:value,speech:1,preview:0,draw:0,characters:12,missing:0,uncertain:0});
        const old=voiceReceipt(host,value,'speech');
        old(new Response(),'未计费单位');
        const current=voiceReceipt(host,value,'preview');
        const receipt=new Response('',{headers:{'X-Snow-Voice-Characters':'6','X-Snow-Voice-Estimated-Characters':'8'}});
        current(receipt);current(receipt);
        const missing=voiceReceipt(host,value,'speech');missing(null);missing(receipt);
        const {total}=await voiceUsage(host,new Set([day]));
        const saved=await host.storeGet('app_state',key);
        return [total.speech,total.preview,total.characters,total.estimatedCount,total.estimatedCharacters,
                total.uncertain,JSON.stringify(saved).includes('未计费单位')];""", FENNI)
    assert result == [2, 1, 23, 1, 8, 1, False]
    me.run("host.go('page','usage')")
    me.page.get_by_role("radio", name="语音用量").click()
    me.page.get_by_text("有 2 笔无法估算", exact=True).wait_for()
    assert me.page.locator(".pbody tbody tr").first.locator("td").last.inner_text() == "8*"
    assert me.run("return document.body.scrollWidth<=innerWidth+1")


def test_a_voice_is_drawn_kept_and_then_reads_only_her_lines(visitor, site):
    me = visitor(expected=("410 /public/v2/scene/action",))  # when the reload cut off the question where she is
    spoken = lambda: [text for kind, text in site.spent if kind == "voice"]
    me.run("await host.openCharacter(value)", FENNI)
    me.connect()
    me.say("读给我听")
    me.page.locator("#timeline").get_by_text("我听见了：读给我听").wait_for()
    assert me.page.locator(".hear").count() == 0  # no voice chosen yet

    card = profile(me, FENNI)
    card.get_by_role("button", name="抽一个").click()
    key = me.page.locator("dialog[open]")  # 12-10 「声音说明不需要」: straight to the key, no notice first
    assert key.get_by_role("heading", name="填写百炼 Key").count() == 1
    assert key.get_by_role("checkbox", name="保存后自动合成语音").is_checked()
    key.get_by_label("百炼 API Key").fill(VOICE_KEY)
    key.get_by_role("button", name="保存").click()
    card.get_by_text("第 1 个").wait_for()
    card.get_by_role("button", name="试听").click()
    assert eventually(me, spoken)[-1].startswith("合成的试听台词")

    for drawn in (2, 3, 4):
        card.get_by_role("button", name="再抽一个", exact=True).click()
        eventually(me, lambda: site.vendor.calls.count("create_voice") == drawn)
        card.get_by_text(f"第 {drawn} 个").wait_for()
    me.until("return !document.querySelector('#info-panel .vdo button[disabled]')")
    assert len(site.vendor.voices) == 4  # no implicit provider deletion
    hand = me.run("return host.state.featurePreferences.voices[value].hand.map(item => item.voice)", FENNI)
    card.get_by_role("button", name="就是她了").nth(1).click()
    card.get_by_text("现在的声音").wait_for()
    assert set(site.vendor.voices) == set(hand)
    assert me.run("return host.state.featurePreferences.voices[value].kept", FENNI) == hand[1]
    assert card.get_by_role("button", name="就是她了").count() == 3
    candidate = card.locator(".vcard:not(.kept)").first
    candidate.get_by_role("button", name="保留", exact=True).click()
    candidate.get_by_text("已保留", exact=True).wait_for()
    assert candidate.get_by_role("button", name="删除").count() == 0
    candidate.get_by_role("button", name="取消保留").click()
    candidate.get_by_role("button", name="删除", exact=True).click()
    me.page.get_by_role("button", name="删除备选").click()
    me.until("return host.state.featurePreferences.voices[value].hand.length === 2", FENNI)
    assert set(site.vendor.voices) == set(hand)
    candidate.get_by_role("button", name="换句合成").click()
    me.page.get_by_role("button", name="确认合成").click()
    eventually(me, lambda: len(spoken()) == 2)

    me.run("host.closeDrawers()")
    assert me.page.locator(".hear, .voice-note").count() == 0  # a text message is never read out
    paid = len(spoken())
    me.page.locator("#toggle-voice-ask").click()
    me.say("在忙吗")
    me.page.locator(".voice-note:not(.recording)").last.wait_for()
    assert site.replies_as[-1] == "voice"  # she was asked for a voice message
    assert eventually(me, lambda: spoken()[paid:])[-1] == "我听见了：在忙吗"  # recorded in her kept voice
    assert me.page.locator("#toggle-voice-ask").get_attribute("aria-pressed") == "false"  # one message, not all from now on
    me.page.locator("[data-transcript]").last.click()
    me.page.locator(".voice-text").get_by_text("我听见了：在忙吗").wait_for()

    me.say("给我发条语音吧")  # asking in words works the same
    me.page.locator(".voice-note:not(.recording)").nth(1).wait_for()
    assert site.replies_as[-1] == "voice"
    eventually(me, lambda: spoken()[-1] == "我听见了：给我发条语音吧")
    me.say("今天天气不错")
    me.page.locator("#timeline").get_by_text("我听见了：今天天气不错").wait_for()
    assert site.replies_as[-1] == "" and me.page.locator(".voice-note").count() == 2
    paid = len(spoken())

    me.page.reload()
    me.started()
    me.run("await host.openCharacter(value)", FENNI)
    me.page.locator(".voice-note").last.click()
    me.page.wait_for_timeout(600)
    assert len(spoken()) == paid  # heard before: from this device, not paid again

    assert profile(me, MIYA).get_by_text("她的声音").count() == 0
    me.run("host.closeDrawers();host.go('page','usage')")
    me.page.get_by_role("radio", name="语音用量").click()
    me.page.get_by_text("台词 2 · 试听 2", exact=True).wait_for()
    me.page.get_by_role("radio", name="今天", exact=True).click()
    row = me.page.locator(".pbody tbody tr").filter(has_text="芬妮")
    data = row.locator("td").all_text_contents()
    assert data[1:3] == ["2", "2"] and data[4:6] == ["4", "0"]
    assert int(data[3]) == sum(map(len, spoken()))
    assert int(data[6]) == sum(2 if "一" <= char <= "鿿" else 1 for text in spoken() for char in text)
    me.page.get_by_role("radio", name="聊天用量").click()
    me.page.get_by_text("调用次数", exact=True).wait_for()


def test_voice_requests_are_affirmative_and_addressed_to_the_speaker(visitor):
    me = visitor()
    assert me.run("""const {requestsVoice}=await import('/ui/voice.js');
      return ["发语音", "给我发一条语音吧", "请用语音说我爱你", "用语音的形式回答", "想听听你的声音",
        "请你说「好的」，来条语音", "这次还是发段录音"].every(requestsVoice) &&
        !["我给你发语音", "我发条语音吧", "请不要发语音", "语音消息怎么发", "讨论一下语音消息",
          "她说“给我发一条语音”", "上次没收到语音消息", "给我发段语音，还是文字吧", "刚才发的语音没有声音"]
        .some(requestsVoice);""")


def test_without_a_bailian_key_nothing_is_drawn(visitor, site):
    me = visitor()
    created = site.vendor.calls.count("create_voice")
    card = profile(me, FENNI)
    card.get_by_role("button", name="抽一个").click()
    me.page.locator("dialog[open]").get_by_role("button", name="取消").click()
    me.page.wait_for_timeout(300)
    assert site.vendor.calls.count("create_voice") == created
    assert not me.run("return (host.state.featurePreferences.voices?.[value]?.hand || []).length", FENNI)


def test_her_voice_has_its_own_settings_page_that_explains_it(visitor, site):
    me = visitor()
    me.run("host.go('page', 'voices')")
    page = me.page.locator(".pbody")
    page.get_by_role("heading", name="角色声音").wait_for()
    assert page.locator(".howto li").count() == 4  # how it works: the library, cloning, choosing, speaking
    assert page.get_by_text("还没有填写").is_visible() and page.get_by_role("link", name=re.compile("去阿里云百炼获取")).count() == 1
    assert page.locator(".bx h3").first.inner_text().startswith(me.run("return host.characterById(value).display_name", OPEN))
    assert page.get_by_role("button", name="填写百炼 Key").count() == 0  # the key is step one, not asked again per person
    assert me.page.locator(".pnav").get_by_role("button", name="角色声音").count() == 1
    assert page.get_by_text("角色声音说明").count() == 0  # 12-10 「声音说明不需要」
    me.run("host.go('page', 'view')")
    view = me.page.locator(".pbody")
    view.get_by_role("heading", name="显示与通知").wait_for()
    assert view.locator(".sr > div > b", has_text=re.compile("^百炼 Key$")).count() == 0  # moved to its own page


@pytest.mark.parametrize("hosted", [False, True])
def test_chat_line_needs_explicit_voice_opt_in_and_never_reuses_a_replacement(visitor, site, hosted):
    from tests.browser.test_account import register

    me = visitor(phone=True)
    if hosted:
        register(me)
    page = me.page
    issued = []
    page.on("request", lambda req: issued.append(True) if req.url.endswith("/byok/session") else None)
    open_line = """const {openLine} = await import('/ui/line.js');
        const line = await openLine(host, {provider:'dashscope',key:value.key,retention:'tab',
            account:value.hosted,hosting:host.state.account?.documents?.key_hosting},
            {signal:new AbortController().signal,container:document.createElement('div')});
        host.setLine({...line,model:'qwen-plus'});
        host.go('page','voices');"""
    me.run(open_line, dict(key=VOICE_KEY, hosted=hosted))
    reuse = page.get_by_role("button", name="使用当前百炼 API", exact=True)
    reuse.wait_for()
    read = "const v=await import('/ui/voices.js'); return v.voiceLine(host)?.source||''"
    assert not me.run(read) and len(issued) == 1
    calls = len(site.vendor.calls)
    reuse.click()
    page.get_by_role("button", name="确认关联").click()
    page.get_by_text("已关联当前百炼 API", exact=True).wait_for()
    assert me.run(read) == "line" and len(issued) == 1 and len(site.vendor.calls) == calls
    assert me.run("""return [sessionStorage,localStorage].every(s=>!s.getItem('project-snow-public:voice-line')
        && !JSON.stringify(s).includes(value)
        && !String(s.getItem('project-snow-public:voice-use-line')).includes(host.state.credential))""", VOICE_KEY)
    page.get_by_role("button", name="抽一个", exact=True).click()
    page.get_by_text("第 1 个", exact=True).wait_for()
    assert len(issued) == 1
    me.run(open_line, dict(key=VOICE_KEY, hosted=hosted))
    reuse.wait_for()
    assert not me.run(read)
    reuse.click()
    page.get_by_role("button", name="确认关联").click()
    page.get_by_role("button", name="取消关联").click()
    assert not me.run(read) and me.run("return host.configured()")


def test_separate_voice_credential_survives_refresh_but_not_an_account_switch(visitor, site):
    from tests.browser.test_account import register

    me = visitor(phone=True)
    calls = len(site.vendor.calls)
    register(me)
    me.until("return !!window.projectSnowVoice && !host.state.changingAccount")
    me.run("host.go('page','voices')")
    me.page.get_by_role("button", name="填写", exact=True).click()
    sheet = me.page.locator("dialog[open]")
    sheet.get_by_label("百炼 API Key").fill(VOICE_KEY)
    sheet.locator("select").select_option("tab")
    sheet.get_by_role("button", name="保存").click()
    me.page.get_by_text("已经填好", exact=True).wait_for()
    assert me.run("""const line=JSON.parse(sessionStorage.getItem("project-snow-public:voice-line"));
      return !!line.binding && !JSON.stringify(line).includes(value)
        && !JSON.stringify(line).includes(host.state.account.session_id)""", VOICE_KEY)
    me.until("return !host.busy()")
    me.page.reload()
    me.started()
    me.until("""return window.projectSnowVoice && (await import('/ui/voices.js')).voiceLine(host)?.source==='own'""")
    saved = me.run("""const saved=sessionStorage.getItem("project-snow-public:voice-line");
        host.state.config.local_connected=true;
        window.projectSnowVoice.setAutomatic(true);
        host.go("page","account");return saved;""")
    me.page.locator(".pbody .card").get_by_role("button", name="退出", exact=True).click()
    with me.page.expect_event("domcontentloaded"):
        me.page.locator("dialog[open]").get_by_role("button", name="退出", exact=True).click()
    me.started()
    me.until("return host.state.account?.signed_in === false && !!window.projectSnowVoice")
    assert me.run("""const voice=await import('/ui/voices.js');
        const name="project-snow-public:voice-line";
        if(voice.voiceLine(host)||localStorage.getItem(name)||sessionStorage.getItem(name)
           || !window.projectSnowVoice.automatic() || window.projectSnowVoice.expects(host.state.selected))return false;
        // A stale copy in a second tab cannot silently resume using the prior session.
        sessionStorage.setItem(name,value);
        await voice.restoreVoiceLink(host);
        return !voice.voiceLine(host);""", saved)
    assert len(site.vendor.calls) == calls


def test_bailian_automatic_default_respects_explicit_refusal_on_replacement(visitor, site):
    me = visitor(phone=True)
    me.until("return !!window.projectSnowVoice")
    me.run("host.go('page','voices')")
    before = len(site.vendor.calls)
    for index, label in enumerate(["填写", "换一个"]):
        me.page.get_by_role("button", name=label, exact=True).click()
        sheet = me.page.locator("dialog[open]")
        switch = sheet.get_by_role("checkbox", name=re.compile("^保存后自动合成语音"))
        assert switch.is_checked() == (index == 0)
        if index == 0:
            switch.uncheck()
        sheet.get_by_label("百炼 API Key").fill(VOICE_KEY)
        sheet.locator("select").select_option("tab")
        sheet.get_by_role("button", name="保存").click()
        sheet.wait_for(state="hidden")
        me.page.get_by_text("已经填好", exact=True).wait_for()
        assert not me.run("return window.projectSnowVoice.automatic()")
        me.until("return !host.busy()")
        me.page.reload()
        me.started()
        me.until("return !!window.projectSnowVoice")
        assert not me.run("return window.projectSnowVoice.automatic()")
        me.run("host.go('page','voices')")
    assert len(site.vendor.calls) == before


@pytest.mark.parametrize("failure", ["lost", "timeout", "truncated", "uncertain-409"])
def test_uncertain_synthesis_cannot_be_repeated_automatically_after_a_reload(visitor, failure):
    me = visitor()
    audio = tone(.01, 200)
    fixture = dict(person=OPEN, wave=list(audio), failure=failure)
    setup = """const voice=await import('/ui/voices.js');
      const deps={...host,state:{...host.state,featurePreferences:{voices:{[value.person]:{kept:'test-voice'}}}}};
      deps.tabPreferences.setItem('project-snow-public:voice-line',JSON.stringify({credential:'synthetic',expiresAt:Date.now()+60000}));
      const original=window.fetch;
      window.attempts=0;
      window.fetch=async (url,options)=>{
        if(url!=='/public/v2/voices/speak')return original(url,options);
        ++window.attempts;await wait(40);
        if(!window.resumeVoice&&value.failure==='lost') throw Error("no reply");
        if(!window.resumeVoice&&value.failure==='timeout') return new Response('',{status:408});
        if(!window.resumeVoice&&value.failure==='uncertain-409') return Response.json({detail:{code:'voice_result_unknown'}},{status:409});
        const samples=window.resumeVoice?value.wave:value.wave.slice(0,-8);
        return new Response(new Uint8Array(samples),{headers:{'Content-Type':'audio/wav'}});
      };
      window.tryVoice=async automatic=>{
        try { const audio=await voice.speak(deps,{characterId:value.person,requestId:'fixture',index:0,text:'合成测试',proof:'test'},{automatic});
          return audio.byteLength; } catch(error){return error.message;}
      };"""
    # A reload during the unrelated scene read correctly enters 409 recovery.
    # Start the synthesis only once that first visit has committed. Keep all
    # response errors visible and reload immediately after the uncertain call.
    me.scene_settled()
    me.run(setup, fixture)
    assert me.run("return Promise.all([tryVoice(true),tryVoice(true)])") == ["voice_receipt_unknown"] * 2
    assert me.run("return window.attempts") == 1
    totals = """const {voiceUsage}=await import('/ui/voice-usage.js'), {dayKey}=await import('/ui/dom.js');
        const {total}=await voiceUsage(host,new Set([dayKey()]));
        return [total.speech,total.preview,total.characters,total.uncertain];"""
    assert me.run(totals) == [0, 0, 0, 1]
    me.page.reload()
    me.started()
    me.run(setup, fixture)
    assert me.run("return await tryVoice(true)") == "voice_receipt_unknown"
    assert me.run("return window.attempts") == 0
    me.run("window.result=tryVoice(false);")
    me.page.get_by_role("button", name="取消", exact=True).click()
    assert me.run("return await window.result") == "cancelled"
    assert me.run("return window.attempts") == 0
    me.run("window.resumeVoice=true;window.result=tryVoice(false)")
    me.page.get_by_role("button", name="已核对，重新合成", exact=True).click()
    assert me.run("return await window.result") == len(audio)
    assert me.run("return window.attempts===1&&!Object.keys(localStorage).some(k=>k.includes('unconfirmed-voice'))")
    # This was a new synthesis. We cannot infer whether the first one was billed.
    assert me.run(totals) == [1, 0, 4, 1]


def test_slow_preview_cannot_interrupt_a_new_choice_or_start_after_cancellation(visitor):
    me = visitor(phone=True)
    me.page.set_viewport_size({"width": 320, "height": 720})
    me.run("""const {voiceBox}=await import('/ui/voices.js'), {sheet,loadStyles}=await import('/ui/dom.js');
      await loadStyles('/ui/panels.css');
      const hand=['one','two','three'].map(voice=>({voice,state:'ready'}));
      const deps={...host,state:{...host.state,featurePreferences:{voices:{[value.person]:{hand}}}}};
      deps.tabPreferences.setItem('project-snow-public:voice-line', JSON.stringify({credential:'test',expiresAt:Date.now()+60000}));
      const original=window.fetch;
      const waiting=window.waiting={}, starts=window.starts=[], requests=window.requests=[];
      window.fetch=async (url,options)=>{
        if(url!=='/public/v2/voices/preview') return original(url,options);
        const id=JSON.parse(options.body).voice_id;
        requests.push(id);
        await new Promise(resolve=>{waiting[id]=resolve});
        return new Response(new Uint8Array(value.wave),{headers:{'Content-Type':'audio/wav'}});
      };
      window.stops=0;
      window.AudioContext=class {
        async resume(){} async decodeAudioData(a){return a;}
        createBufferSource(){return {connect(){},disconnect(){},start(){starts.push(1)},stop(){++window.stops}}}
      };
      sheet({title:"试听",body:[voiceBox(deps,host.characterById(value.person))]});""",
           dict(person=OPEN, wave=list(tone(.01, 220))))
    play = me.page.locator("dialog[open] .vcard .ib")
    assert me.run("""return [...document.querySelectorAll('.vcard > div b')].every(n=>
        n.getBoundingClientRect().height < 28 && n.parentNode.clientWidth >= 60)""")
    play.nth(0).click()
    me.until("return !!waiting.one")
    play.nth(1).click()
    me.until("return !!waiting.two")
    me.run("waiting.two()")
    me.until("return starts.length===1")
    me.run("waiting.one();await wait(90)")
    assert me.run("return starts.length") == 1
    assert play.nth(1).get_attribute("aria-label") == "停止试听"
    play.nth(2).click()
    me.until("return !!waiting.three")
    play.nth(2).click()
    me.run("waiting.three();await wait(90)")
    assert me.run("return starts.length") == 1
    play.nth(0).click()
    me.until("return starts.length===2")
    assert me.run("return requests") == ["one", "two", "three"]
    # A confirmed, cancelled result can be reused on the same line. The same
    # public voice alias on another line must not play the cached waveform.
    play.nth(2).click()
    me.until("return starts.length===3")
    assert me.run("return requests") == ["one", "two", "three"]
    me.run("""host.tabPreferences.setItem('project-snow-public:voice-line',
        JSON.stringify({credential:'another-test',expiresAt:Date.now()+60000}))""")
    play.nth(0).click()
    me.until("return requests.length===4")
    assert me.run("return starts.length") == 3
    me.run("waiting.one()")
    me.until("return starts.length===4")
    stopped = me.run("return window.stops")
    me.page.get_by_role("button", name="关闭", exact=True).last.click()
    me.until("return window.stops===value+1", stopped)


def test_draw_notice_follows_the_live_catalogue_and_keeps_its_read_receipt(visitor, site):
    me = visitor(phone=True)
    me.until("return !!host.state.update")
    assert me.run("return host.state.update.id") == "snow-2-1-0-release"
    me.run("host.go('page', 'about')")
    me.page.locator(".pbody details[open]").filter(has_text="海姆圈").wait_for()
    voice = me.page.locator(".pbody details").filter(has_text="给她挑个声音")
    assert voice.count() == 1 and not voice.evaluate("el => el.open")
    voice.locator("summary").click()
    voice.get_by_text("声音复刻", exact=False).first.wait_for()
    assert me.run("""const {loadFeed, unreadUpdate, markUpdateRead} = await import('/ui/feed.js');
        const original = await loadFeed(host.state.config);
        const off = await loadFeed({});
        const empty = await loadFeed({voice_draw: {characters: []}});
        const selected = original.updates.filter(item => item.requires === 'voice_draw');
        if (!selected.length || off.updates.some(item => selected.includes(item)) ||
            empty.updates.some(item => selected.includes(item))) return false;
        // Replay the preceding release, when this optional notice was the newest.
        const preceding = feed => ({...feed, updates: feed.updates.filter(item => !['snow-2-0-0-release', 'snow-2-1-0-release'].includes(item.id))});
        if (unreadUpdate(preceding(original), host.localPreferences)?.requires !== 'voice_draw') return false;
        markUpdateRead(preceding(original), host.localPreferences);
        markUpdateRead(preceding(off), host.localPreferences);
        return !!off.updates.length && off.birthdays.length === 22 &&
            !unreadUpdate(preceding(original), host.localPreferences) && !unreadUpdate(preceding(off), host.localPreferences) &&
            !unreadUpdate(original, host.localPreferences) && !unreadUpdate(off, host.localPreferences);""")
    assert not site.spent
