import pytest

from tests.browser.site import FENNI, LIFU, MIYA
from tests.browser.test_groups import settled, start_group
from tests.browser.test_preview_feedback import click, preview
from tests.browser.test_preview_voices import choose, running_site  # noqa: F401


def invite(me):
    page = me.page
    me.run("host.go('home')")
    page.locator(".home-tiles").get_by_text("发起小聚").click()
    box = page.locator("dialog[open]")
    for cid in (FENNI, LIFU, MIYA):
        box.locator(f'.pick[data-id="{cid}"]').click()
    click(box, "开始小聚")
    page.locator("#chat-app[data-surface='in_person:gathering']").wait_for()


def two_voices(me):
    choose(me)
    panel = me.page.locator(".pbody")
    panel.get_by_label("选择复刻角色").select_option(LIFU)
    click(panel, "抽一个")
    click(panel, "就是她了")
    panel.get_by_text("现在的声音", exact=True).wait_for()
    me.until("return window.projectSnowVoice.offered(value)", LIFU)


@pytest.mark.parametrize("phone", [True, False])
def test_only_people_in_the_room_are_addressable_in_order(visitor, site, phone):
    me = visitor(phone=phone)
    p = preview(me)
    me.run("await (await host.logic()).reading.setPreferences({textSpeed:'instant',autoDelay:'short'})")
    invite(me)
    settled(me, 3)
    form = p.locator(".group-composer")
    field = form.get_by_role("textbox", name="输入消息")
    field.fill("@")
    assert not form.get_by_role("listbox").count() and not form.get_by_role("button", name="@ 一位成员").count()
    field.fill("你们想去哪里？")
    choose_people = form.get_by_role("button", name="对她说", exact=True)
    choose_people.tap() if phone else choose_people.click()
    pick = p.get_by_role("dialog", name="对她说")
    assert pick.locator(".audience-choice button").count() == 3 and not pick.get_by_text("苔丝").count()
    for who in ("里芙", "芬妮"):
        pick.get_by_role("button", name=who, exact=True).click()
    click(pick, "选好了")
    assert form.locator(".draft-chips .chip").all_inner_texts() == ["对里芙说", "对芬妮说"]
    assert "@" not in field.input_value() and form.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    assert form.locator(".csend .i").is_visible() or form.locator(".csend span").is_visible()
    if phone:
        assert form.get_by_role("button", name="让她们接着聊").count() == 0
        assert field.bounding_box()["width"] > 160
    form.locator(".csend").click()
    rows = settled(me, 5)
    assert [m["who"] for m in rows if m["role"] == "character"][-2:] == [LIFU, FENNI]
    assert not form.locator(".draft-chips .chip").count()
    field.fill("苔丝、米娅和里芙，你们想先说什么？")
    form.locator(".csend").click()
    rows = settled(me, 7)
    assert [m["who"] for m in rows if m["role"] == "character"] == [FENNI,LIFU,MIYA,LIFU,FENNI,MIYA,LIFU]
    assert site.count("group") == 7 and site.count("director") == 0
    assert not any("@" in m["text"] for m in rows if m["role"]=="user")


@pytest.mark.parametrize("fault", ["missing-end", "hidden-before-clock", "stalled-clock", "no-audio"])
def test_speech_starts_with_acting_and_never_strands_the_next_speaker(visitor, site, fault):
    me = visitor(phone=True)
    p = preview(me)
    two_voices(me)
    # Decode real mock WAVs, stretching only the local, synthetic samples. Stall the first source
    # or lose its end callback without delaying real synthesis paths in the application.
    me.run("""await (await host.logic()).reading.setPreferences({autoDelay:'short'});
      window.trace = {started:[], acted:[], attempts:0, interrupted:0, responses:[], decoded:0};
      const oldFetch = window.fetch;
      window.fetch = async function(url, opts){
        if (String(url).endsWith('/voices/speak') && ++trace.attempts===1) {
          await wait(750);
          if (value==='no-audio') return new Response('{"detail":{"code":"voice_unavailable"}}', {
            status:409, headers:{'Content-Type':'application/json'}});
        }
        const response=await oldFetch.call(this,url,opts);
        if(String(url).endsWith('/voices/speak')) trace.responses.push(response.status);
        return response;
      };
      const decode = AudioContext.prototype.decodeAudioData, make = AudioContext.prototype.createBufferSource;
      AudioContext.prototype.decodeAudioData = async function(bytes) {
        await decode.call(this,bytes); trace.decoded++;
        const sound = this.createBuffer(1,Math.floor(this.sampleRate * .88),this.sampleRate);
        sound.getChannelData(0).fill(.02);
        return sound;
      };
      AudioContext.prototype.createBufferSource = function(){
        const ctx=this, source=make.call(ctx), start=source.start, stop=source.stop;
        let at=null;
        source.start=function(...args){
          trace.started.push(performance.now()); at=ctx.currentTime;
          if (trace.started.length===1) {
            window.firstDevice=ctx;
            trace.firstClock=at;
            if (value==='missing-end' || value==='hidden-before-clock') this.onended=null;
          }
          start.apply(this,args);
          // Hide in the same turn as start(), before a timer can confirm clock progress.
          if (trace.started.length===1 && value==='hidden-before-clock') {
            Object.defineProperty(document,'hidden',{configurable:true,value:true});
            document.dispatchEvent(new Event('visibilitychange'));
          }
          if (trace.started.length===1 && value==='stalled-clock') {
            const suspend=ctx.suspend.bind(ctx), resume=ctx.resume.bind(ctx);
            ctx.resume = () => trace.started.length>1 ? resume() : Promise.resolve();
            setTimeout(()=>suspend(),180);
            setTimeout(()=>{ctx.resume=resume; void resume();},3950);
          }
        };
        source.stop=function(...args){
          if(at!==null && ctx.currentTime-at<.7) trace.interrupted++;
          return stop.apply(this,args);
        };
        return source;
      };
      new MutationObserver(()=>{
        const face=document.querySelector('.gathering-hud button.speaking');
        if(face && trace.acted.at(-1)?.id!==face.dataset.snowCharacter) {
          if (!trace.acted.length) trace.firstActedClock=window.firstDevice?.currentTime ?? null;
          trace.acted.push({id:face.dataset.snowCharacter, at:performance.now()});
        }
      }).observe(document.body,{attributes:true,attributeFilter:['class'],subtree:true});
    """, fault)
    invite(me)
    p.locator("#stage-speech").get_by_text("正在说话中…").wait_for(timeout=6000)
    assert me.run("return !trace.acted.length && !trace.started.length && !document.querySelector('.gathering-actors [data-active=true]')")
    assert me.run("return document.querySelector('#stage-dialogue').dataset.snowCharacter===value", FENNI)
    assert "结束" not in p.locator(".round-meter").inner_text()
    if fault != "no-audio":
        outcome = me.until("return (trace.started.length || trace.acted.length) && trace")
        assert outcome["started"], (outcome["responses"], outcome["decoded"])
        p.locator("#stage-dialogue").dispatch_event("click")
        me.run("document.querySelector('#stage-dialogue').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}))")
        if fault == "missing-end":
            me.until("return trace.acted.length===1")
            me.run("""Object.defineProperty(document,'hidden',{configurable:true,value:true});
              document.dispatchEvent(new Event('visibilitychange'))""")
        if fault in ("missing-end", "hidden-before-clock"):
            me.until("return document.hidden && firstDevice.state==='suspended'")
            assert me.run("""const paused=firstDevice.currentTime;
              await wait(230);
              return firstDevice.currentTime===paused && trace.started.length===1 &&
                trace.acted.length===value""", int(fault == "missing-end"))
            me.run("delete document.hidden; document.dispatchEvent(new Event('visibilitychange'))")
        # start() queues the sound. In particular after resuming, the first visible
        # action can only be checked once the audio clock has actually advanced.
        assert me.run("return !trace.interrupted")
    me.until("return trace.acted.length===3", seconds=17)
    result=me.run("return trace")
    assert [row["id"] for row in result["acted"]] == [FENNI,LIFU,MIYA]
    if fault != "no-audio":
        assert result["acted"][0]["at"] >= result["started"][0]
        assert 0 < result["firstActedClock"] - result["firstClock"] < .88
    assert result["attempts"] == 2 and len(result["started"]) == (1 if fault=="no-audio" else 2)
    assert result["interrupted"] == int(fault=="stalled-clock")
    assert not p.locator("dialog[open]").count()
    assert site.count("voice") == (1 if fault=="no-audio" else 2)
    p.locator(".round-meter", has_text="本轮发言结束").wait_for(timeout=6000)


def test_solo_stage_follows_the_playing_sound_and_skips_only_when_asked(visitor, site):
    me = visitor(reduced_motion="no-preference")
    p = preview(me)
    choose(me)
    # Observe the public renderer callbacks independently of the GPU.
    p.route("**/modules/character-stage/product.mjs", lambda r: r.fulfill(content_type="text/javascript",
        body="""export async function mountSingleStage(){
          return { dispose(){}, present(v){if(window.beats && v.live)beats.poses.push(performance.now());},
            setSpeaking(v){if(window.beats)beats.mouth.push([v,performance.now()]);}};
        }"""))
    me.run("host.state.config.group_chat.features.spine=true;host.state.featurePreferences.dynamicPortraits=true;")
    assert me.run("return host.visitCharacter(value)", FENNI)
    p.locator("#arrival-curtain").wait_for(state="hidden")
    me.until("return !host.busy()")
    me.run("""await window.projectSnowVoice.finished();
      window.beats={poses:[],mouth:[],sound:[],stops:[]};
      const make=AudioContext.prototype.createBufferSource,decode=AudioContext.prototype.decodeAudioData;
      AudioContext.prototype.decodeAudioData=async function(bytes){
        await decode.call(this,bytes);
        const buffer=this.createBuffer(1,Math.floor(this.sampleRate*1.65),this.sampleRate);
        const samples=buffer.getChannelData(0);
        for(let i=0;i<samples.length;i++)samples[i]=.03*Math.sin(i/18);
        return buffer;
      };
      AudioContext.prototype.createBufferSource=function(){
        const source=make.call(this),start=source.start,stop=source.stop;
        window.testClock = this;
        source.start=function(...args){beats.sound.push(performance.now()); start.apply(this,args);};
        source.stop=function(...args){beats.stops.push(performance.now()); stop.apply(this,args);};
        return source;
      };
      const fetchNative=window.fetch;
      window.fetch=async(url,options)=>{
        if(String(url).endsWith('/voices/speak'))await wait(650);
        return fetchNative(url,options);
      };""")
    skip = p.locator('[data-stage-quick="skip"]')
    assert not skip.is_visible()
    me.say("等一下再出门")
    p.locator("#stage-speech").get_by_text("正在说话中…").wait_for()
    assert me.run("return !beats.poses.length && !beats.sound.length")
    me.until("return beats.sound.length && beats.mouth.some(row=>row[0])")
    # Simulate a WebView which has already interrupted the audio device
    # when it tells the page it is hidden, then restores from a frozen tab.
    # Keep the synthetic freeze interval on the driver clock. Chromium can
    # collect an evaluation promise held across visibility changes.
    frozen_at = me.run("""await testClock.suspend();
        Object.defineProperty(document,'hidden',{configurable:true,value:true});
        document.dispatchEvent(new Event('visibilitychange'));
        window.dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}));
        document.dispatchEvent(new Event('freeze'));
        return testClock.currentTime;""")
    p.wait_for_timeout(250)
    assert me.run("""const quiet=!beats.mouth.at(-1)[0] && testClock.currentTime === value;
        window.resumeAt = performance.now();
        delete document.hidden;
        document.dispatchEvent(new Event('resume'));
        window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));
        document.dispatchEvent(new Event('visibilitychange'));
        return quiet;""", frozen_at)
    me.until("return beats.mouth.some(([opened,t])=>opened && t>resumeAt)")
    assert me.run("return beats.sound.length===1 && !beats.stops.length")
    p.locator("#stage-dialogue").dispatch_event("click")
    me.until("return beats.stops.length && !host.busy()")
    report = me.run("return beats")
    assert report["poses"][0] >= report["sound"][0]
    assert report["stops"][0] - report["sound"][0] > 1350
    assert not report["mouth"][-1][0]
    me.run("""await (await host.logic()).reading.setPreferences({skipEnabled:true});host.emit('skip-setting',{})""")
    me.say("准备好了")
    me.until("return beats.sound.length===2")
    skip.click()
    me.until("return beats.stops.length===2 && !host.busy()")
    assert me.run("return beats.stops[1]-beats.sound[1]<1350 && !beats.mouth.at(-1)[0]")


@pytest.mark.parametrize("phone,exit_mode", [(True, "wait"), (False, "repeat"), (True, "enabled")])
def test_back_during_speech_and_exit_to_read_only_memories(visitor, site, phone, exit_mode):
    me = visitor(phone=phone)
    p = preview(me)
    choose(me)
    me.run("""const reading= (await host.logic()).reading;
      if (value==='enabled') await reading.setPreferences({skipEnabled:true});
      const decode=AudioContext.prototype.decodeAudioData;
      AudioContext.prototype.decodeAudioData=async function(bytes){
        await decode.call(this,bytes);
        return this.createBuffer(1,2*this.sampleRate,this.sampleRate);
      };""", exit_mode)
    invite(me)
    me.until("return document.querySelector('.gathering-hud .speaking') && window.projectSnowVoice.automatic()")
    settled(me, 3)
    p.keyboard.press("Escape")
    p.go_back(wait_until="commit")
    if exit_mode != "enabled":
        p.locator("#toast").filter(has_text="再按一次返回").wait_for()
        assert p.url.endswith("#chat") and me.run("return (await host.logic()).reading.protectsSpeech()")
        if exit_mode == "wait":
            me.run("await window.projectSnowVoice.finished()")
            assert not me.run("return (await host.logic()).reading.protectsSpeech()")
        p.go_back(wait_until="commit")
    panel = p.locator(".meeting-memories[open]")
    panel.locator(".memory-line").nth(2).wait_for()
    assert p.url.endswith("#home") and not panel.locator("input, textarea, [type=submit]").count()
    assert site.count("voice") == 1
    click(panel, "看完了")
    assert p.locator(".home-tiles").is_visible()


def test_back_from_a_meeting_restores_the_original_group_draft(visitor):
    me = visitor(phone=True)
    page = preview(me)
    start_group(me, FENNI, LIFU, MIYA)
    group_id = me.run("return host.groups().selectedId")
    draft = page.locator(".group-composer").get_by_role("textbox", name="输入消息")
    draft.fill("等大家回来再发")
    page.locator(".start-gathering").click()
    click(page.locator("dialog[open]"), "开始小聚")
    settled(me, 3)
    page.go_back(wait_until="commit")
    click(page.locator(".meeting-memories[open]"), "看完了")
    page.locator(".group-surface").wait_for()
    assert group_id == me.run("return host.groups().selectedId")
    assert draft.input_value() == "等大家回来再发" and page.url.endswith("#chat")
    assert page.locator(".group-surface .message").count() == 0
