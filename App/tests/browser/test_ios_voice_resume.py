"""An interrupted iOS session keeps one local clip. No real device or speech provider is used."""
from pathlib import Path

import pytest

from tests.browser.site import FENNI, LIFU
from tests.browser.test_chat_voice_exit import STOPPED, face, listen, note
from tests.browser.test_gathering_dialogue import invite, two_voices
from tests.browser.test_phone_lifecycle import app, phone_loopback, phone_visitor  # noqa: F401
from tests.browser.test_preview_feedback import click
from tests.browser.test_preview_voices import running_site  # noqa: F401

# The page fixture serves only loopback responses. Keep the real document-start
# bridge, origin checks, player, source nodes, audio clock and message history.
PORT = """
window.iosTest = {
  sessions: [], allow: true,
  event(type, state) {
    const detail = state ? {type, state} : {type};
    dispatchEvent(new CustomEvent("projectsnow:ios", {detail}));
  },
};
window.webkit = {messageHandlers:{projectSnowIOS:{async postMessage({action,args}){
  if (action !== "audio") return null;
  iosTest.sessions.push(args.active);
  if (args.active && iosTest.hold) return new Promise(ok => iosTest.allowPlayback = ok);
  return !args.active || iosTest.allow;
}}}};
""" + (Path(__file__).resolve().parents[2] / "ios/Resources/WebBridge.js").read_text("utf8")


@pytest.fixture
def phone(visitor):
    me = app(visitor, bridge=PORT)
    # Secure builds expose this feature at startup. Route the virtual origin
    # back to the fixture before inspecting or changing a synthetic response.
    def activities(route):
        reply = phone_loopback(route, me.site.origin, "/public/v1/config", "")
        config = reply.json()
        config["group_chat"]["features"]["activities"] = True
        route.fulfill(response=reply, json=config)

    me.scene_settled()
    me.page.route("**/public/v1/config", activities)
    me.page.reload()
    me.scene_settled()
    me.until("return host.hasActivities()")
    me.connect()
    me.until("return !!window.projectSnowVoice && !host.busy()")
    return me


def observe(me):
    me.run("""const start = AudioBufferSourceNode.prototype.start;
        probe.offsets = [];
        AudioBufferSourceNode.prototype.start = function(at, offset = 0, ...rest) {
          probe.offsets.push(offset);
          probe.last = {device: this.context, at, offset};
          return start.call(this, at, offset, ...rest);
        }""")


def pause(me, reason):
    me.until("return probe.last && probe.last.device.currentTime > probe.last.at + .16")
    me.run("""const {device,at,offset} = probe.last;
        probe.pauseAt = offset + device.currentTime - at;
        if (value === "background") iosTest.event("pause");
        else iosTest.event("audio",value);""", reason)
    me.until("return probe.starts.at(-1).stopped && probe.starts.at(-1).disconnected")
    assert me.run("""const {device,at,offset}=probe.last;
        probe.stopAt=offset+device.currentTime-at;
        return probe.stopAt >= probe.pauseAt && probe.other.state==="running" """)
    me.run("""iosTest.event("audio","resumeAvailable");
        if (value === "background") iosTest.event("resume");
        await wait(300)""", reason)


def check_offset(me, count):
    me.until("return probe.starts.length===value", count)
    assert me.run("""const offset = probe.offsets.at(-1);
        return offset >= probe.pauseAt - .03 && offset <= probe.stopAt + .03 &&
          offset > probe.offsets.at(-2) && !probe.starts.at(-1).stopped""")


@pytest.mark.parametrize("reason", ["background", "interrupted", "routeLost"])
def test_ios_requires_a_gesture_and_keeps_the_same_spoken_position(phone, site, reason):
    me = phone
    face(me)
    observe(me)
    me.page.set_viewport_size({"width": 320, "height": 704})
    me.say("来电之前听到哪里了")
    me.until("return probe.starts.length===1 && probe.mouths.includes(true)")
    pause(me, reason)
    assert me.run(STOPPED)
    assert me.run("""return probe.starts.length===1 && probe.mouths.at(-1)===false &&
        document.querySelector(".speaking-now").hidden && iosTest.sessions.at(-1)===false""")
    resume = me.page.get_by_role("button", name="从中断处继续播放这句语音")
    assert resume.count() == 1
    assert resume.evaluate("""b=>{const r=b.getBoundingClientRect();
      return b.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));}""")
    me.run("""probe.text=document.querySelector("#stage-speech").textContent;
        iosTest.allow=false""")
    resume.tap()
    me.until("return iosTest.sessions.filter(Boolean).length===2 && !iosTest.sessions.at(-1)")
    assert me.run("""await wait(180);
        return document.querySelector("#stage-speech").textContent===probe.text && probe.starts.length===1""")
    me.run("iosTest.allow=true")
    resume.tap()
    check_offset(me, 2)
    me.run("probe.starts[0].ended()")
    assert me.run("return !probe.starts[1].stopped && !document.querySelector('.speech-continue')")
    pause(me, "routeLost")
    resume.tap()
    check_offset(me, 3)
    me.run("host.go('home')")
    assert me.run("return probe.starts.at(-1).stopped")
    assert site.count("voice") == 1


def test_ios_interrupt_before_first_sample_waits_for_a_real_gesture(phone, site):
    """The provider has returned. Its watchdog must not skip a long interruption."""
    me = phone
    face(me)
    observe(me)
    me.run("iosTest.hold=true")
    me.say("我接个电话")
    me.until("return !!iosTest.allowPlayback")
    me.run("""iosTest.event('audio','routeLost'); iosTest.event('pause');
        iosTest.allowPlayback(true); iosTest.hold=false;
        iosTest.event('resume'); iosTest.event('audio','resumeAvailable');""")
    resume = me.page.locator("button.speech-continue")
    resume.wait_for()
    # This exceeds both the native confirmation and the slow synthesis timers.
    assert me.run("""await wait(4350); return !probe.starts.length &&
        !document.querySelector('.speech-text-now') && !probe.mouths.includes(true)""")
    resume.tap()
    me.until("return probe.starts.length===1 && probe.mouths.includes(true)")
    assert me.run("return probe.offsets[0]===0 && iosTest.sessions.filter(Boolean).length===2")
    me.run("host.go('home')")
    assert me.run(STOPPED)
    assert site.count("voice") == 1


def test_ios_does_not_resume_an_old_session_after_an_account_change(phone, site):
    me = phone
    bubble = note(me, False)
    observe(me)
    bubble.tap()
    me.until("return probe.starts.length===1")
    pause(me, "interrupted")
    assert me.run("""const back = host.state.account;
        host.state.account = {...back, session_id:'new-synthetic-session'};
        document.querySelector('#timeline .voice-note[data-hear]').click();
        await wait(100);
        const settled = !document.querySelector('#timeline .voice-note[aria-label^="从中断处"]');
        host.state.account = back;
        return settled && probe.starts.length === 1 && iosTest.sessions.filter(Boolean).length===1""")
    assert site.count("voice") == 1


@pytest.mark.parametrize("interrupt_early", [False, True], ids=["clock", "before-clock"])
def test_ios_gathering_can_skip_one_speaker_and_replay_locally(phone, site, interrupt_early):
    me = phone
    two_voices(me)
    listen(me)
    observe(me)
    me.run("""await (await host.logic()).reading.setPreferences({autoDelay:'short'});
        iosTest.hold=value""", interrupt_early)
    invite(me)
    resume = me.page.locator("button.speech-continue")
    if interrupt_early:
        me.until("return !!iosTest.allowPlayback")
        me.run("""iosTest.event('audio','interrupted');
            iosTest.hold=false; iosTest.allowPlayback(true); iosTest.event('audio','resumeAvailable');""")
        resume.wait_for()
        assert me.run("return !probe.starts.length")
    else:
        me.until("return probe.starts.length===1")
        pause(me, "interrupted")
        resume.tap()
        check_offset(me, 2)
        # A route can deliver an early end before the interruption event.
        me.run("probe.starts.at(-1).ended();iosTest.event('audio','routeLost')")
        resume.wait_for()
        assert me.run("return probe.starts.at(-1).stopped && probe.starts.length===2")
    assert me.run("return document.querySelector('#stage-dialogue').dataset.snowCharacter===value", FENNI)
    skip = me.page.locator(
        'button[data-stage-quick="skip"]:visible, button[aria-label="只看文字，跳过这句声音"]:visible'
    )
    assert skip.count() == 1
    skip.tap()
    me.until("return document.querySelector('#stage-dialogue').dataset.snowCharacter===value", LIFU)
    me.until("return probe.starts.length===value", 1 if interrupt_early else 3)
    me.until("return document.querySelector('.round-meter').textContent.includes('本轮发言结束')", seconds=21)
    assert site.count("voice") == 2
    click(me.page, "结束小聚")
    memory = me.page.locator(".meeting-memories[open]")
    memory.get_by_role("button", name="回放声音").first.tap()
    played = 2 if interrupt_early else 4
    me.until("return probe.starts.length===value", played)
    pause(me, "routeLost")
    memory.get_by_role("button", name="继续回放").tap()
    check_offset(me, played + 1)
    click(memory, "看完了")
    me.until("return probe.starts.at(-1).stopped")
    assert site.count("voice") == 2


@pytest.mark.parametrize("group", [False, True], ids=["single", "group"])
def test_ios_voice_bubble_resumes_once_and_disposes_a_late_session(phone, site, group):
    me = phone
    bubble = note(me, group)
    observe(me)
    bubble.tap()
    me.until("return probe.starts.length===1")
    pause(me, "routeLost")
    assert "继续" in bubble.get_attribute("aria-label")
    assert me.run("return probe.starts.length===1")
    bubble.tap()
    check_offset(me, 2)
    pause(me, "interrupted")
    me.run("iosTest.hold=true")
    bubble.evaluate("b=>{b.click();b.click()}")
    me.until("return !!iosTest.allowPlayback")
    me.run("""host.go('home');
        iosTest.allowPlayback(true);
        iosTest.event("audio","resumeAvailable");
        await wait(220)""")
    assert me.run("""return probe.starts.length===2 && iosTest.sessions.filter(Boolean).length===3
        && iosTest.sessions.at(-1)===false""")
    assert site.count("voice") == 1


def test_ios_switching_to_another_person_discards_interrupted_speech(phone, site):
    me = phone
    face(me)
    observe(me)
    me.say("等我一下")
    me.until("return probe.starts.length===1")
    pause(me, "interrupted")
    me.run("""probe.old=document.querySelector(".speech-continue");
        await host.openCharacter(value)""", LIFU)
    assert me.run("""if (!probe.old || probe.old.isConnected) return false;
        probe.old.click(); iosTest.event("audio","resumeAvailable"); await wait(220);
        return probe.starts.length===1 && !document.querySelector(".speech-continue")""")
    assert site.count("voice") == 1
