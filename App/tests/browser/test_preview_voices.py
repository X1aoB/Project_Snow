"""Only generated waveforms, a fake Bailian and a local application database."""
import json
import re
import pytest

from tests.browser.site import FENNI, MIYA, LIFU, VOICE_KEY
from tests.browser.test_preview_feedback import PreviewSite, click, preview, shot
from tests.browser.test_groups import say, settled, start_group
from tests.test_voice_draw import build_library


@pytest.fixture(scope="module")
def running_site(tmp_path_factory):
    folder = tmp_path_factory.mktemp("two-draws")
    library = build_library(folder / "library")
    manifest = library / "library.json"
    fixture = json.loads(manifest.read_text("utf8"))
    # Two fully synthetic clips available, third one still not offered.
    fixture["characters"][2]["rights"]["user_account_clone"] = True
    manifest.write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf8")
    with PreviewSite(folder, voice_draw_v1=True, voice_library_root=library,
                     enabled_providers=("deepseek","openai","dashscope")).running() as site:
        yield site


def voices(me):
    me.run("host.go('page','voices')")
    root = me.page.locator(".pbody")
    root.locator(".cast-grid").wait_for()
    return root


def synthetic_key(me):
    panel = voices(me)
    click(panel, "填写")
    box = me.page.locator("dialog[open]")
    box.get_by_label("百炼 API Key").fill(VOICE_KEY)
    box.locator("select").select_option("tab")
    click(box,"保存")
    panel.get_by_text("已经填好", exact=True).wait_for()
    return panel


def choose(me):
    panel = synthetic_key(me)
    panel.get_by_label("选择复刻角色").select_option(FENNI)
    click(panel, "抽一个")
    click(panel, "就是她了")
    panel.get_by_text("现在的声音", exact=True).wait_for()


@pytest.mark.parametrize("script", ["voice.js", "voices.js", "voice-usage.js", "speech-timeline.js"])
def test_reconnect_reloads_only_the_failed_voice_module_and_shares_the_choice(visitor, site, script):
    me = visitor(phone=True)
    page = preview(me)
    me.until("return !!window.projectSnowVoice")
    attempts = []

    def interrupt(route):
        attempts.append(1)
        if len(attempts) == 1:
            route.abort("internetdisconnected")
        else:
            route.continue_()

    page.route(re.compile(r"/(?:ui|modules)/" + re.escape(script) + r"(?:\?retry=\d+)?$"), interrupt)
    with page.expect_event("requestfailed", predicate=lambda req: req.url.endswith("/" + script)):
        page.reload()
    me.scene_settled()
    # The server has not received a voice request. Reconnection only repairs
    # the player and the shared selector, including after repeated events.
    me.context.set_offline(True)
    me.until("return !navigator.onLine")
    me.context.set_offline(False)
    me.until("return !!window.projectSnowVoice")
    assert len(attempts) == 2 and not site.count("voice") and not site.count("chat")
    me.run("window.testPlayer=window.projectSnowVoice; for(let i=0;i<3;i++)dispatchEvent(new Event('online'))")
    choose(me)
    me.until("return window.projectSnowVoice.offered(value)", FENNI)
    assert me.run("return window.testPlayer===window.projectSnowVoice")
    assert len(attempts) == 2 and not site.count("voice")


@pytest.mark.parametrize("binding", ["", "f" * 64])
def test_old_fenny_voice_survives_missing_key_and_unrelated_draw(visitor, site, binding):
    me = visitor(phone=True)
    p = preview(me)
    calls = len(site.vendor.calls)
    me.run("""await host.saveUiPreferences({voices:{[value.id]:{kept:'fixture-old',paused:false,pending:false,hand:[]}},
        ...(value.binding?{voiceBinding:value.binding}:{})},true);""", {"id": FENNI,"binding": binding})
    p.reload()
    me.until("return host?.state.config?.local_connected && !!window.projectSnowVoice")
    panel = voices(me)
    tile = panel.locator(f'[data-cast="{FENNI}"]')
    assert "已选好" in tile.inner_text() and "未抽取" not in tile.inner_text()
    assert panel.get_by_text("还没有填写", exact=True).is_visible()
    assert not me.run("return window.projectSnowVoice.expects(value)", FENNI)
    assert len(site.vendor.calls) == calls
    assert panel.get_by_role("button",name="授权并核对已有音色").count()==1
    assert not panel.get_by_role("button",name="抽一个",exact=True).count()
    shot(me,"old-voice-" + ("bound" if binding else "guest"))
    synthetic_key(me)
    assert "已选好" in tile.inner_text()
    assert not me.run("return (await import('/ui/voices.js')).keptVoice(host,value)", FENNI)
    panel.get_by_label("选择复刻角色").select_option(LIFU)
    click(panel, "抽一个")
    panel.get_by_text("第 1 个", exact=True).wait_for()
    assert "已选好" in tile.inner_text()
    assert me.run("""const s=host.state.featurePreferences;
        return Object.values(s.voiceArchives||{}).some(row=>row.voices[value]?.kept==='fixture-old');""", FENNI)
    assert not site.spent


def test_two_synthetic_draws_expose_results_and_individual_action(visitor, site):
    me = visitor(phone=True)
    preview(me)
    panel = synthetic_key(me)
    click(panel.locator(".cast-nav"),"批量抽取")
    # Default to empty voices, then verify manual selection still works.
    assert panel.locator('.cast-grid button[aria-pressed=true]').count() == 3
    click(panel, "清空选择")
    for cid in [LIFU, FENNI]:
        panel.locator(f'[data-cast="{cid}"]').click()
    click(panel, "抽取所选 · 2")
    click(me.page.locator("dialog[open]"), "开始抽取")
    panel.get_by_text("本轮完成", exact=True).wait_for()
    assert "已抽取 2" in panel.locator(".voice-progress").inner_text()
    click(panel.locator(".cast-nav"), "查看抽取结果")
    assert panel.locator(".cast-pending button").count() == 2
    shot(me,"batch-ready")
    panel.locator(".cast-pending button").filter(has_text="芬妮").click()
    assert panel.get_by_label("选择复刻角色").input_value() == FENNI
    click(panel,"就是她了")
    panel.get_by_text("现在的声音", exact=True).wait_for()
    assert panel.locator(".cast-pending button").count() == 1
    assert not site.spent


def test_one_voice_in_three_greetings_then_no_charge_in_memory(visitor,site):
    me = visitor(phone=True)
    p = preview(me)
    choose(me)
    assert me.run("return window.projectSnowVoice.automatic() && (await host.logic()).reading.autoEnabled()")
    me.run("host.go('home')")
    p.locator(".home-tiles").get_by_text("发起小聚").click()
    box=p.locator("dialog[open]")
    for cid in [FENNI,LIFU,MIYA]:
        box.locator(f'.pick[data-id="{cid}"]').click()
    sent = []
    p.on("request",lambda req:sent.append(req.post_data_json["character_id"]) if req.url.endswith("/voices/speak") else None)
    click(box,"开始小聚")
    rows=settled(me,3)
    observed = me.until("""const speaker=document.querySelector("#stage-speaker");
        window.greetingOrder ||= [];
        if(document.querySelector("#stage-speech").innerText.includes("大家好呀") && window.greetingOrder.at(-1)!==speaker.innerText)
          window.greetingOrder.push(speaker.innerText);
        return window.greetingOrder.length===3 && window.greetingOrder;""",seconds=13)
    assert observed==["芬妮","里芙","米娅"]
    assert [r["who"] for r in rows if r["role"]=="character"]==[FENNI,LIFU,MIYA]
    assert sent==[FENNI] and site.count("voice")==1
    assert not p.locator("dialog[open]").count()
    shot(me,"one-voice-three")
    click(p,"结束小聚")
    memory = p.locator(".meeting-memories[open]")
    me.run("""window.replays=0; const start=AudioBufferSourceNode.prototype.start;
        AudioBufferSourceNode.prototype.start=function(...args){++window.replays;return start.apply(this,args)}""")
    memory.get_by_role("button", name="回放声音").click()
    me.until("return window.replays === 1")
    assert memory.locator(".replay-speech").count() == 1
    click(memory,"看完了")
    assert site.count("voice")==1


def test_voice_cards_keep_their_words_on_one_line_beside_or_above_the_buttons(visitor, site):
    me = visitor(phone=True)
    page = preview(me)
    choose(me)
    click(page.locator(".pbody"), "再抽一个")
    me.until("return document.querySelectorAll('.vcard').length === 2")
    for width in (320, 390, 430, 700):
        page.set_viewport_size({"width": width, "height": 900})
        for size in ("standard", "larger"):
            assert not me.run("""host.state.featurePreferences.viewPreferences = {textSize: value}; host.syncReadingSize(); await wait(80);
                const wrong = [];
                for (const card of document.querySelectorAll('.vcard')) {
                  const edge = card.getBoundingClientRect(), name = card.querySelector('b'), line = parseFloat(getComputedStyle(name).fontSize);
                  if (name.getBoundingClientRect().height > line * 2) wrong.push(name.textContent + ' is broken over lines');
                  for (const button of card.querySelectorAll('button')) if (button.getBoundingClientRect().right > edge.right) wrong.push(button.textContent + ' sticks out');
                }
                return wrong;""", size), (width, size)


def test_requested_group_audio_finishes_off_screen_and_never_autoplays_in_another_room(visitor, site):
    me = visitor(phone=True)
    p = preview(me)
    choose(me)
    me.run("""window.plays=0;
        const start=AudioBufferSourceNode.prototype.start;
        AudioBufferSourceNode.prototype.start=function(...args){plays++;return start.apply(this,args)};
        host.go('home');""")
    start_group(me, FENNI, LIFU)
    group = me.run("return host.groups().selectedId")
    delayed, recording = [], []
    p.route("**/public/v2/group/chat/stream", lambda route: delayed.append(route))
    p.route("**/public/v2/voices/speak", lambda route: recording.append(route))
    p.locator(".group-composer").get_by_role("button", name="本轮用语音回复").click()
    say(me, "@芬妮 要一起看雪吗？")
    for _ in range(60):
        if delayed:
            break
        p.wait_for_timeout(25)
    assert len(delayed) == 1
    me.run("host.go('home')")
    p.locator(".home-tiles").wait_for()
    with p.expect_request("**/public/v2/voices/speak"):
        delayed[0].continue_()
    rows = settled(me, 1)
    assert any(row["who"] == FENNI and row["proof"] for row in rows)
    me.run("await host.openGroup(value)", group)
    p.locator(".group-surface .voice-note.recording").filter(has_text="正在说话中").wait_for()
    assert len(recording) == 1 and me.run("return window.plays") == 0
    p.unroute("**/public/v2/voices/speak")
    recording[0].continue_()
    bubble = p.locator(".group-surface .voice-note[data-hear]").first
    bubble.wait_for()
    assert site.count("voice") == 1 and me.run("return window.plays") == 0
    bubble.click()
    me.until("return window.plays === 1 && !document.querySelector('.voice-note.on')")
    assert site.count("voice") == 1


def test_transcript_busy_repeat_retry_and_no_upload(visitor,site):
    me=visitor(phone=True)
    p=preview(me)
    choose(me)
    me.run("return host.openCharacter(value)",FENNI)
    p.locator("#toggle-voice-ask").click()
    assert "已选语音" in p.locator("#toggle-voice-ask").inner_text()
    me.say("纸飞机呢")
    note=p.locator("#timeline [data-transcript]").last
    note.wait_for()
    me.until("return !host.busy()")
    sent=[]
    p.on("request",lambda req:sent.append(True) if req.method=="POST" else None)
    me.run("""const get=host.storeGet;window.readCount=0;host.storeGet=async(...args)=>{
      if(args[0]==='messages'&&!window.readCount++){throw Error('temporary');}
      return get(...args);};""")
    note.click()
    assert note.is_disabled() and note.inner_text() == "识别中…"
    note.evaluate("el=>el.click()")
    shot(me,"transcript-pending")
    p.get_by_text("读取失败，重试",exact=True).click()
    p.locator(".voice-text").get_by_text("我听见了：纸飞机呢").wait_for()
    assert me.run("return window.readCount") == 2
    assert not sent and site.count("voice")==1
    note.click()
    assert not p.locator(".voice-text").count()
@pytest.mark.parametrize("mode", ["opt-out", "suspended"])
def test_greetings_respect_old_auto_choice_and_browser_without_starting_a_microphone(visitor, site, mode):
    me=visitor(phone=True)
    p=preview(me)
    choose(me)
    me.run("""if(value==='opt-out'){
          sessionStorage.setItem('project-snow-public:reading:auto','false');
          localStorage.setItem('project-snow-public:voice-auto','off');
        }""",mode)
    p.add_init_script("""window.micRequests=0;
        if (navigator.mediaDevices) navigator.mediaDevices.getUserMedia=async()=>{
          window.micRequests++;throw Error('never requested');
        };""")
    if mode=="suspended":
        p.add_init_script("""window.AudioContext=class {
          constructor(){ this.state="suspended"; }
          async resume(){throw Error("user gesture blocked");}
        };""")
    me.until("return !host.busy()")
    p.reload()
    me.until("return host?.state.config?.local_connected && window.projectSnowVoice?.offered(value)",FENNI)
    assert me.run("return window.projectSnowVoice.automatic()") == (mode!="opt-out")
    assert me.run("return (await host.logic()).reading.autoEnabled()") == (mode!="opt-out")
    if mode=="opt-out":
        assert me.run("return localStorage.getItem('project-snow-public:reading:auto')")== "false"
    me.run("host.go('home')")
    p.locator(".home-tiles").get_by_text("发起小聚").click()
    box=p.locator("dialog[open]")
    for cid in (FENNI,LIFU,MIYA):
        box.locator(f'.pick[data-id="{cid}"]').click()
    click(box,"开始小聚")
    settled(me,3)
    p.locator("#stage-speech").get_by_text("大家好呀。").wait_for()
    assert not me.run("return window.projectSnowVoice.expects(value)",FENNI)
    if mode=="opt-out":
        p.wait_for_timeout(1700)
        assert p.locator("#stage-speaker").inner_text()=="芬妮"
        p.locator("#stage-speech").click()
        p.locator("#stage-speaker").get_by_text("里芙").wait_for()
    click(p,"结束小聚")
    assert site.count("voice")==0 and me.run("return window.micRequests")==0


def test_hosted_selection_summary_survives_absent_line_without_leaking_to_other_owner(visitor,site):
    from tests.browser.test_account import register

    me=visitor()
    register(me)
    me.until("return !!window.projectSnowVoice && !host.state.changingAccount")
    p=me.page
    owner=me.run("return host.state.account.records.owner_tag")
    assert owner
    hosted={"credential":"fixture-only","linked":False,"revision":1,"expires_ms":4102444800000,
            "voices":{FENNI:{"kept":"old-selection","paused":False,"pending":False,"hand":[]}}}
    p.route("**/public/v2/voices/collection",lambda r:r.fulfill(json={"collection":hosted}))
    me.run("await (await import('/ui/voices.js')).restoreVoiceLink(host)")
    status=me.until("return await host.storeGet('app_state','voice_status_v1:'+value)",owner)
    assert status=={"key":"voice_status_v1:"+owner,"entries":{FENNI:"已选好"}}
    hosted=None
    p.reload()
    me.until("return host?.state.account?.signed_in && !!window.projectSnowVoice")
    panel=voices(me)
    tile=panel.locator(f'[data-cast="{FENNI}"]')
    assert "已选好" in tile.inner_text() and "未抽取" not in tile.inner_text()
    assert not me.run("return window.projectSnowVoice.offered(value)",FENNI)
    me.run("""host.state.account={...host.state.account,session_id:'another-fixture',
        records:{...host.state.account.records,owner_tag:'another-owner'}};
        host.emit("account-changed",{}); host.emit("voices-changed",{});""")
    tile.get_by_text("未抽取",exact=True).wait_for()
    assert not site.spent
@pytest.mark.parametrize("present", [False,True])
def test_authorized_old_voice_lookup_alone_cannot_draw_play_or_erase(visitor, site, monkeypatch, present):
    from tests.test_voice_draw import MODEL
    me=visitor(phone=True)
    p=preview(me)
    old=f"{MODEL}-xj{FENNI[:8]}-004321"
    monkeypatch.setattr(site.vendor,"voices",{old:{"left":0,"model":MODEL}} if present else {})
    me.run("""await host.saveUiPreferences({voices:{[value.id]:{kept:value.old,paused:false,pending:false,hand:[]}},
        voiceBinding:"a".repeat(64)},true);""",{"id":FENNI,"old":old})
    panel=voices(me)
    panel.get_by_label("选择复刻角色").select_option(FENNI)
    calls=len(site.vendor.calls)
    click(panel,"授权并核对已有音色")
    box=p.locator("dialog[open]")
    box.get_by_label("百炼 API Key").fill(VOICE_KEY)
    box.locator("select").select_option("tab")
    click(box,"保存")
    if present:
        click(box,"放回候选")
        panel.get_by_text("第 1 个",exact=True).wait_for()
        assert not me.run("return window.projectSnowVoice.offered(value)",FENNI)
        click(panel,"就是她了")
        panel.get_by_text("现在的声音",exact=True).wait_for()
        assert me.run("return window.projectSnowVoice.offered(value)",FENNI)
        assert me.run("""const prefs=host.state.featurePreferences;
            return prefs.voices[value.id].kept===value.old &&
             Object.values(prefs.voiceArchives).some(item=>item.voices[value.id]?.kept===value.old);""",{"old":old,"id":FENNI})
    else:
        p.get_by_text("当前百炼账号没有找到可恢复的候选",exact=False).wait_for()
        assert not me.run("return window.projectSnowVoice.offered(value)",FENNI)
        assert me.run("return host.state.featurePreferences.voices[value.id].kept===value.old",{"id":FENNI,"old":old})
    assert site.vendor.calls[calls:]==["list_voice"] and site.count("voice")==0


def test_next_voice_choice_stays_with_the_tapped_author(visitor, site):
    me=visitor(phone=True)
    p=preview(me)
    choose(me)
    panel=p.locator(".pbody")
    panel.get_by_label("选择复刻角色").select_option(LIFU)
    click(panel,"抽一个")
    click(panel,"就是她了")
    panel.get_by_text("现在的声音",exact=True).wait_for()
    me.run("return host.openCharacter(value)",FENNI)
    toggle=p.locator("#toggle-voice-ask")
    for _ in range(2):
        toggle.tap()
        assert toggle.get_attribute("aria-pressed") == "true" and "已选语音" in toggle.inner_text()
        toggle.tap()
        assert toggle.get_attribute("aria-pressed") == "false" and "语音回复" in toggle.inner_text()
    assert site.count("voice") == 0
    toggle.tap()
    assert toggle.get_attribute("aria-pressed")=="true"
    me.run("return host.openCharacter(value)",LIFU)
    assert toggle.is_visible() and toggle.get_attribute("aria-pressed")=="false"
    me.say("这个周末打算做什么呀？")
    p.locator("#timeline .message.assistant").first.wait_for()
    assert not site.replies_as[-1] and not site.count("voice")
def test_gathering_activity_preselects_in_order_and_pauses_auto_voice(visitor, site):
    me = visitor(phone=True)
    p = preview(me)
    choose(me)
    me.run("host.go('home')")
    p.locator(".home-tiles").get_by_text("发起小聚").tap()
    box = p.locator("dialog[open]")
    for cid in (MIYA, FENNI, LIFU):
        box.locator(f'.pick[data-id="{cid}"]').tap()
    click(box, "开始小聚")
    p.locator("#stage-speech").get_by_text("大家好呀。").wait_for()
    p.locator("#stage-activities").tap()
    box.locator("[data-kind=truth]").tap()
    assert box.locator(".play-order").inner_text() == "米娅 → 芬妮 → 里芙"
    assert box.locator(".play-people [aria-pressed=true]").count() == 3
    shot(me, "gathering-activity")
    p.wait_for_timeout(2000)  # Longer than the first line's 1.5 s reading time.
    assert site.count("voice") == 0 and p.locator("#stage-speaker").inner_text() == "米娅"
    click(box, "关闭")
    p.locator("#stage-speaker").get_by_text("芬妮", exact=True).wait_for()
    p.locator("#stage-speaker").get_by_text("里芙", exact=True).wait_for()
    assert site.count("voice") == 1 and site.count("group") == 3
    assert not me.run("return host.groups().rows().length")
    click(p, "结束小聚")
