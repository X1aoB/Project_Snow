"""Stop only the conversation that went away. Local database and synthetic sound only."""
import pytest

from tests.browser.site import FENNI, LIFU, MIYA
from tests.browser.test_device_navigation import BACK, SHELL
from tests.browser.test_gathering_dialogue import invite, two_voices
from tests.browser.test_groups import say, settled, start_group
from tests.browser.test_preview_feedback import preview
from tests.browser.test_preview_voices import choose, running_site  # noqa: F401
from tests.test_voice_draw import tone


@pytest.fixture(params=[True, False], ids=["mobile", "desktop"])
def room(visitor, request):
    me = visitor(phone=request.param)
    me.page.add_init_script(SHELL)
    preview(me)
    me.until("return window.deviceReady && !!window.projectSnowVoice")
    return me


def listen(me, *, go_home=True):
    # Lengthen decoded fake WAVs, keeping the native playback graph and clock.
    # Save the original onended to inject an already queued callback after stop.
    if go_home:
        me.run("host.go('home')")
    me.run("""window.probe = { starts: [], mouths: [], hold: false };
        const decode = AudioContext.prototype.decodeAudioData, start = AudioBufferSourceNode.prototype.start;
        AudioContext.prototype.decodeAudioData = async function(...args) {
          await decode.apply(this, args);
          if (probe.hold) {
            probe.hold = false;
            await new Promise(resolve => probe.release = resolve);
          }
          const clip = this.createBuffer(1, this.sampleRate * 8, this.sampleRate);
          const data = clip.getChannelData(0);
          for (let i = 0; i < data.length; i++) data[i] = .025 * Math.sin(2 * Math.PI * 220 * i / this.sampleRate);
          return clip;
        };
        AudioBufferSourceNode.prototype.start = function(...args) {
          const record = {stopped:false, disconnected:false, ended:this.onended};
          probe.starts.push(record);
          for (const [name, flag] of [['stop','stopped'], ['disconnect','disconnected']]) {
            const native = this[name];
            this[name] = (...args) => { record[flag] = true; return native.apply(this, args); };
          }
          return start.apply(this, args);
        };
        const set = host.setMouth;
        host.setMouth = (id, level) => { probe.mouths.push(level); set(id, level); };
        const other = probe.other = new AudioContext(), tone = other.createOscillator(), gain = other.createGain();
        gain.gain.value = 0;
        tone.connect(gain).connect(other.destination);
        tone.start(); await other.resume();
        """)


def note(me, group):
    choose(me)
    listen(me)
    if group:
        start_group(me, FENNI, LIFU)
        me.page.locator(".group-composer").get_by_role("button", name="本轮用语音回复").click()
        say(me, "@芬妮 看雪吗？")
        settled(me, 1)
        root = ".group-surface"
    else:
        me.run("await host.openCharacter(value)", FENNI)
        me.page.locator("#toggle-voice-ask").click()
        me.say("看雪吗？")
        root = "#timeline"
    bubble = me.page.locator(root + " .voice-note[data-hear]").last
    bubble.wait_for()
    me.until("return !host.busy()")
    return bubble


def quiet_visit(me, actor):
    # These probes follow the reply, not the welcome. Use the same successful
    # greeting without a playback proof as the visual stage fixture.
    from tests.browser.test_dialogue_visits import arrivals

    calls, _ = arrivals(me)
    assert me.run("return host.visitCharacter(value)", actor)
    me.page.locator("#arrival-curtain").wait_for(state="hidden")
    me.until("return !host.busy()")
    assert len(calls) == 1 and me.run("return !probe.starts.length")


def face(me):
    choose(me)
    listen(me)
    quiet_visit(me, FENNI)


STOPPED = "return probe.starts[0].stopped && probe.starts[0].disconnected && probe.other.state === 'running'"


@pytest.mark.parametrize("group", [False, True], ids=["single", "group"])
def test_device_back_stops_note_but_not_a_drawer_or_the_next_play(room, site, group):
    me = room
    bubble = note(me, group)
    bubble.click()
    me.until("return probe.starts.length === 1")
    if group:
        me.run("await host.openGroup(host.groups().selectedId)")
    else:
        me.run("await host.openCharacter(value)", FENNI)
    me.run("host.openDrawer('info-panel')")
    assert me.run(BACK)
    assert me.run("return location.hash === '#chat' && !probe.starts[0].stopped")
    assert me.run(BACK)
    assert me.run("return location.hash === '#home'")
    assert me.run(STOPPED)
    me.run("host.go('chat')")
    bubble.click()
    me.until("return probe.starts.length === 2")
    assert me.run("""probe.starts[0].ended(); await wait(100);
        return !probe.starts[1].stopped && probe.other.currentTime > 0;""")
    me.run("await host.openCharacter(value)", LIFU)
    assert me.run("return probe.starts[1].stopped && probe.starts.length === 2")
    assert site.count("voice") == 1


def test_late_decode_and_browser_back_do_not_restart_the_previous_note(room, site):
    me = room
    bubble = note(me, False)
    me.run("probe.hold = true")
    bubble.click()
    me.until("return !!probe.release")
    me.page.go_back()
    me.until("return location.hash !== '#chat'")
    me.run("await host.openCharacter(value); probe.release(); await wait(200)", FENNI)
    assert me.run("return !probe.starts.length")
    bubble.click()
    me.until("return probe.starts.length === 1")
    me.run("host.go('page','me')")
    assert me.run(STOPPED)
    assert site.count("voice") == 1


def test_face_audio_and_mouth_end_together_on_route_change(room, site):
    me = room
    face(me)
    me.say("试音")
    me.until("return probe.starts.length === 1 && probe.mouths.includes(true)")
    me.run("host.go('home')")
    assert me.run(STOPPED)
    assert me.run("return probe.mouths.at(-1) === false")
    me.run("await host.openCharacter(value); await wait(200)", FENNI)
    assert me.run("return probe.starts.length === 1 && probe.mouths.at(-1) === false")
    assert site.count("voice") == 1


def test_late_face_reply_is_saved_without_speaking_after_immediate_reentry(room, site):
    me = room
    face(me)
    before = len(me.messages(FENNI))
    site.hold.clear()
    try:
        me.say("稍后")
        me.until("return host.state.chatRequestByCharacter.size === 1 && host.state.typingByCharacter.size === 1")
        assert me.run(BACK)
        me.run("await host.openCharacter(value)", FENNI)
    finally:
        site.hold.set()
    me.until("return !host.busy() && !host.state.typingByCharacter.size && host.currentThread().messages.at(-1).status === 'sent'")
    assert len(me.messages(FENNI)) == before + 2
    assert me.run("return probe.starts.length === 0") and site.count("voice") == 0
    me.say("现在")
    me.until("return probe.starts.length === 1 && probe.mouths.includes(true)")
    assert site.count("voice") == 1


def test_spoken_welcome_stops_and_late_reply_cannot_charge_again(room, site):
    me = room
    choose(me)
    listen(me)
    assert me.run("return host.visitCharacter(value)", FENNI)
    me.until("return !host.busy() && probe.starts.length === 1 && probe.mouths.at(-1)")
    assert me.run("return host.currentThread().messages.some(m => m.source === 'presence_arrival' && !!m.voiceProof)")
    assert site.count("arrival") == site.count("voice") == 1
    before = len(me.messages(FENNI))
    site.hold.clear()
    try:
        me.say("稍后")
        me.until("return host.state.chatRequestByCharacter.size === 1 && host.state.typingByCharacter.size === 1")
        assert me.run(BACK)
        assert me.run(STOPPED)
        me.run("await host.openCharacter(value)", FENNI)
    finally:
        site.hold.set()
    me.until("return !host.busy() && !host.state.typingByCharacter.size && host.currentThread().messages.at(-1).status === 'sent'")
    assert len(me.messages(FENNI)) == before + 2
    assert me.run("return probe.starts.length === 1 && !probe.mouths.at(-1)")
    assert site.count("arrival") == site.count("chat") == site.count("voice") == 1
    me.say("现在")
    me.until("return probe.starts.length === 2 && probe.mouths.at(-1)")
    assert site.count("arrival") == 1 and site.count("chat") == site.count("voice") == 2


def test_gathering_drops_queued_speakers_on_page_switch(room, site):
    me = room
    two_voices(me)
    me.run("await (await host.logic()).reading.setPreferences({autoDelay:'short'})")
    listen(me)
    invite(me)
    settled(me, 3)
    me.until("return probe.starts.length === 1")
    me.run("host.go('page','me')")
    assert me.run(STOPPED)
    me.run("host.go('chat'); probe.starts[0].ended(); await wait(1800)")
    assert me.run("return probe.starts.length === 1") and site.count("voice") == 1
    assert len([r for r in settled(me, 3) if r["role"] == "character"]) == 3


def test_old_meeting_mount_cannot_dispose_a_new_face_or_its_speech(room, site):
    me = room
    choose(me)
    listen(me)
    # Let a meeting lose its stage during a lazy import, then finish the import
    # over a different, already speaking, conversation.
    me.run("""const logic = host.logic;
        host.logic = async (...args) => {
          const result = await logic(...args);
          if (host.groups()?.gathering && !probe.finishMount) {
            await new Promise(resolve => probe.finishMount = resolve);
            probe.resumed = true;
          }
          return result;
        };""")
    invite(me)
    me.until("return !!probe.finishMount")
    quiet_visit(me, FENNI)
    me.say("测试")
    me.until("return probe.starts.length === 1 && probe.mouths.includes(true)")
    me.run("probe.finishMount(); await wait(300)")
    assert me.run("""return probe.resumed && probe.starts.length === 1 &&
        !probe.starts[0].stopped && probe.mouths.at(-1) && !host.groups().visible""")
    assert site.count("voice") == 1


def test_old_meeting_decode_does_not_overwrite_the_next_speaker(room, site):
    me = room
    two_voices(me)
    listen(me)
    me.run("probe.hold = true")
    invite(me)
    settled(me, 3)
    me.until("return !!probe.release")
    assert me.run(BACK)
    me.page.locator(".meeting-memories[open]").get_by_role("button", name="看完了").click()
    quiet_visit(me, LIFU)
    me.say("新会话")
    me.until("return probe.starts.length === 1 && probe.mouths.includes(true)")
    me.run("probe.release(); await wait(300)")
    assert me.run("return !probe.starts[0].stopped && probe.starts.length === 1 && probe.mouths.at(-1)")
    assert site.count("voice") == 2


@pytest.mark.parametrize("action", ["home", "repeat", "reopen", "other", "account", "writer", "failure"])
def test_explicit_visit_during_meeting_memory_delivery(visitor, action):
    me = visitor(phone=True)
    me.page.add_init_script(SHELL)
    page = preview(me)
    me.scene_settled()
    # Hold only local delivery, after a real terminal response and IndexedDB commit.
    me.run("""const c=host.groups().client, deliver=c.deliverMemories.bind(c);
        window.handoff={};
        c.deliverMemories=async (...args)=>{
            c.deliverMemories=deliver;
            await new Promise(resolve=>handoff.release=resolve);
            if(value==='failure')throw Error('history_busy');
            return deliver(...args);
        }""", action)
    invite(me)
    settled(me, 3)
    me.until("return !!handoff.release && host.busy() && !host.groups().unresolved")
    assert me.run(BACK)
    page.locator(".meeting-memories[open]").get_by_role("button", name="看完了").click()
    joins, welcomes = [], []

    def observe(request):
        if request.url.endswith("/scene/action"):
            body = request.post_data_json
            if body.get("action") in ("join_character", "join_rendezvous"):
                joins.append(body["character_id"])

    def greet(route):
        data = route.request.post_data_json
        welcomes.append(data["character_id"])
        route.fulfill(json={"arrival_id": data["arrival_id"], "character_id": data["character_id"],
                            "reaction": {"content_blocks": [{"type":"speech", "text":"来了。"}],
                                         "expression_state":"neutral"}})

    page.on("request", observe)
    page.route("**/public/v2/presence/arrival", greet)
    owner = LIFU
    if action == "home":
        card = page.locator("section.spotlight:visible").first
        owner = card.get_attribute("data-snow-character")
        card.get_by_role("button", name="去见她", exact=True).click()
    else:
        me.run("handoff.visit = host.visitCharacter(value)", owner)
    me.until("""return host.state.selected===value && !host.groups().visible && !host.state.selectionController &&
        location.hash==='#chat' && host.currentThread()?.channel==='text'""", owner)
    if action == "repeat":
        me.run("handoff.again = host.visitCharacter(value)", owner)
    elif action == "reopen":
        me.run("host.go('home'); await host.openCharacter(value)", owner)
    elif action == "other":
        assert me.run("return await host.openCharacter(value)", MIYA)
    elif action == "account":
        me.run("host.state.account={...host.state.account,session_id:'another-synthetic-session'}")
    elif action == "writer":
        me.run("await host.groups().client.store.claimWriter()")
    assert not joins and not welcomes
    me.run("handoff.release()")
    if action != "home":
        assert me.run("return await handoff.visit") is False
    if action == "repeat":
        assert me.run("return await handoff.again") is True
    if action in ("home", "repeat"):
        me.until("return !host.busy() && host.currentThread().channel==='in_person'")
        assert joins == welcomes == [owner]
    else:
        me.until("return !host.busy()")
        assert not joins and not welcomes
        assert me.run("return host.currentThread().channel==='text'")


def test_uncommitted_group_work_cannot_queue_a_personal_visit(visitor):
    me = visitor(phone=True)
    page = preview(me)
    me.scene_settled()
    seen = []
    page.on("request", lambda req: seen.append(True) if req.url.endswith("/presence/arrival") else None)
    me.run("""window.busyWork=host.groups().client.host.withNetwork(
        () => new Promise(resolve=>window.unlock=resolve))""")
    assert me.run("return host.busy()")
    assert me.run("return host.visitCharacter(value)", LIFU) is False
    me.run("window.unlock(); await window.busyWork")
    assert me.run("return !host.busy() && host.currentThread().channel==='text'")
    assert not seen


def test_direct_group_switch_stops_manual_voice_and_preserves_the_recording(room, site):
    me = room
    bubble = note(me, True)
    first = me.run("return host.groups().selectedId")
    start_group(me, LIFU, MIYA)
    second = me.run("return host.groups().selectedId")
    assert first != second
    me.run("await host.openGroup(value)", first)
    bubble.click()
    me.until("return probe.starts.length === 1")
    assert me.run("""const opened = host.openGroup(value);
        const immediate = probe.starts[0].stopped;
        return await opened && immediate && host.groups().selectedId === value""", second)
    assert me.run(STOPPED)
    me.run("await host.openGroup(value)", first)
    bubble.click()
    me.until("return probe.starts.length === 2")
    assert site.count("voice") == 1


@pytest.mark.parametrize("pending", [True, False], ids=["awaiting-arrival", "speaking"])
def test_unsolicited_arrival_with_two_speech_blocks_stays_with_the_visit(room, site, pending):
    me = room
    choose(me)
    listen(me)
    held, calls = [], []
    page = me.page

    def join(route):
        response = route.fetch()
        data = response.json()
        if data.get("scene_action", {}).get("status") == "joined":
            data["arrival_ticket"] = "fixture-only"
        route.fulfill(response=response, json=data)

    def greet(route):
        data = route.request.post_data_json
        answer = {"arrival_id": data["arrival_id"], "character_id": FENNI, "reaction": {
            "content_blocks": [{"type": "speech", "text": "甲。"}, {"type": "action", "text": "挥手"},
                               {"type": "speech", "text": "乙。"}],
            "expression_state": "happy", "stage_motion": "none", "voice_proof": "fixture-only"}}
        if pending:
            held.append(lambda: route.fulfill(json=answer))
        else:
            route.fulfill(json=answer)

    def speak(route):
        data = route.request.post_data_json
        calls.append(data["automatic"] and data["text"] == "甲。\n乙。")
        route.fulfill(body=tone(.3, 240), content_type="audio/wav")

    page.route("**/public/v2/scene/action", join)
    page.route("**/public/v2/presence/arrival", greet)
    page.route("**/public/v2/voices/speak", speak)
    with page.expect_request("**/public/v2/presence/arrival"):
        me.run("void host.visitCharacter(value)", FENNI)
    if pending:
        assert me.run(BACK)
        me.run("await host.openCharacter(value)", FENNI)
        held[0]()
    else:
        me.until("return probe.starts.length === 1 && probe.mouths.includes(true)")
        assert me.run(BACK)
        assert me.run(STOPPED)
        me.run("await host.openCharacter(value)", FENNI)
    me.until("return !host.busy() && !host.state.typingByCharacter.size")
    assert me.run("""const rows = host.currentThread().messages.filter(row => row.source === 'presence_arrival');
        return rows.length === 1 && rows[0].contentBlocks.filter(block => block.type === 'speech').length === 2""")
    assert calls == ([] if pending else [True])
    assert me.run("return probe.starts.length === value && !probe.mouths.at(-1)", 0 if pending else 1)
    assert site.count("chat") == 0


def test_proactive_letter_and_group_round_stay_text_without_any_user_turn(room, site):
    me = room
    choose(me)
    listen(me)
    me.page.unroute("**/public/v2/letters")
    me.run("""await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false}}},true);
        const {proactive} = await host.features();
        await proactive.enable({acceptedCostNotice:true, duration:'tab'});
        await proactive.letter(value);""", FENNI)
    assert site.count("letter") == 1
    assert me.run("""const messages = await host.messagesOf(value);
        return messages.some(m => m.source === 'letter' && m.communicationChannel === 'text')""", FENNI)
    me.run("await host.openCharacter(value)", FENNI)
    assert me.run(BACK)
    start_group(me, FENNI, LIFU)
    # Let the regular wake queue serialize the letter and group checks.
    # A direct groupInvitation() can legitimately be skipped while the line
    # change check is inside an IndexedDB transaction.
    selected = me.run("""const {client, selectedId} = host.groups();
        await host.saveFeatureState("letters_visit_v1", {nextAt: Date.now() + 30 * 60000});
        await client.store.updateLocal(selectedId, group => {
          group.createdAt = group.lastMessageAt = new Date(Date.now() - 36000000).toISOString();
          group.speechMinutes = 120;
        });
        await client.refresh();
        host.go('home');
        document.activeElement.blur();
        return selectedId;""")
    me.until("return !host.busy() && !host.editingComposer() && !host.groups().busy && !host.groups().typing")
    me.run("window.dispatchEvent(new Event('focus'))")
    settled(me, 2)
    me.run("await host.openGroup(value)", selected)
    assert me.run("""const chat=host.groups().client.lastState.records[0].snapshot.envelope.chat;
        return chat.trigger === 'proactive' && !chat.content_blocks.length && !probe.starts.length""")
    assert site.count("group") == 2 and site.count("chat") == site.count("voice") == 0
