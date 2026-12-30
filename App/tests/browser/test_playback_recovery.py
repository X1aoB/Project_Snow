"""A completed recording and actual playback are two different events."""
import pytest

from tests.browser.site import FENNI
from tests.browser.test_chat_voice_exit import face
from tests.browser.test_preview_feedback import preview
from tests.browser.test_preview_voices import running_site  # noqa: F401


def arrive(visitor):
    me = visitor(phone=True)
    preview(me)
    me.until("return !!window.projectSnowVoice")
    face(me)
    return me


@pytest.mark.parametrize("fault", ["start", "no-clock"])
def test_a_cached_line_can_be_started_by_tap_without_purchasing_again(visitor, site, fault):
    me = arrive(visitor)
    me.page.set_viewport_size({"width": 320, "height": 704})
    me.run("""const start=AudioBufferSourceNode.prototype.start;
        window.probe.calls = 0;
        AudioBufferSourceNode.prototype.start = function(...args) {
          if (!probe.calls++) {
            if (value==='start') throw new DOMException('interrupted','NotAllowedError');
            const device=this.context;
            probe.recover=device.resume.bind(device);
            device.resume=()=>Promise.resolve();
            Object.defineProperty(device,'currentTime',{get:()=>0,configurable:true});
            probe.restore=()=>{ delete device.currentTime; device.resume=probe.recover; };
            return;
          }
          return start.apply(this,args);
        };""", fault)
    me.say("试一下这句")
    button = me.page.get_by_role("button", name="播放这句已生成的语音")
    button.wait_for()
    assert site.count("voice") == 1
    assert me.run("""return !probe.starts.length && !probe.mouths.includes(true)
        && document.querySelector('.speaking-now')?.hidden""")
    assert button.evaluate("""b=>{const r=b.getBoundingClientRect();
      return b.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));}""")
    me.run("probe.restore?.()")
    button.tap()
    me.until("return probe.starts.length===1 && probe.mouths.includes(true)")
    me.run("host.go('home')")
    assert me.run("return probe.starts[0].stopped && probe.starts[0].disconnected")
    me.run("await host.openCharacter(value);await wait(200)", FENNI)
    assert not button.count() and site.count("voice") == 1 and me.run("return probe.calls") == 2


def test_native_pause_without_a_dom_event_freezes_only_the_current_line(visitor, site):
    me = arrive(visitor)
    me.run("""const start=AudioBufferSourceNode.prototype.start;
        AudioBufferSourceNode.prototype.start=function(...args) {
          probe.device=this.context;
          return start.apply(this,args);
        };""")
    me.say("试试暂时离开")
    me.until("return probe.starts.length===1 && probe.mouths.includes(true)")
    # App lifecycle messages may precede or replace visibilitychange.
    me.run("""probe.foreground=host.foreground;
        host.foreground=()=>false;
        host.emit("phone-visibility")""")
    me.until("""return probe.device.state==="suspended" && probe.other.state==="running" &&
            !probe.starts[0].stopped && probe.mouths.at(-1)===false""")
    assert me.run("""probe.pausedAt=probe.device.currentTime;
        await wait(320);
        return probe.device.currentTime===probe.pausedAt && probe.mouths.at(-1)===false""")
    me.run("""host.foreground=probe.foreground;
        host.emit("phone-visibility")""")
    me.until("""return probe.device.currentTime>probe.pausedAt && probe.device.state==="running" &&
            probe.starts.length===1 && probe.mouths.at(-1)===true""")
    me.run("host.go('home')")
    assert site.count("voice") == 1


def test_a_warmed_greeting_uses_the_decoded_clip_without_a_second_decode(visitor, site):
    from tests.browser.test_chat_voice_exit import listen
    from tests.browser.test_preview_voices import choose

    me = visitor(phone=True)
    preview(me)
    me.until("return !!window.projectSnowVoice")
    choose(me)
    listen(me)
    me.run("""const decode=AudioContext.prototype.decodeAudioData;
        probe.decodes=0;
        AudioContext.prototype.decodeAudioData=async function(...args) {
          probe.decodes++;
          return decode.apply(this,args);
        };
        projectSnowVoice.prime();
        await host.openCharacter(value);
        await host.visitCharacter(value);""", FENNI)
    me.until("return probe.starts.length===1 && probe.mouths.includes(true)")
    assert site.count("voice") == 1
    assert me.run("return probe.decodes") == 1
    me.run("host.go('home')")


def test_audio_context_interrupted_after_generation_resumes_before_speaking(visitor, site):
    me = arrive(visitor)
    me.run("""const decode=AudioContext.prototype.decodeAudioData;
        AudioContext.prototype.decodeAudioData=async function(...args) {
          const clip=await decode.apply(this,args);
          const resume=this.resume.bind(this);
          await this.suspend();
          probe.wakes=0;
          this.resume=async()=>{ probe.wakes++; await wait(80); return resume(); };
          return clip;
        };""")
    me.say("这句能听清吗")
    me.until("return probe.starts.length===1 && probe.mouths.includes(true)")
    assert me.run("return probe.wakes") == 1
    assert site.count("voice") == 1
    me.run("host.go('home')")
    assert not me.page.locator(".speech-replay").count()
