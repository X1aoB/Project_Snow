"""Unavailable Web Audio must not consume a synthesis request."""

import pytest

from tests.browser.site import FENNI
from tests.browser.test_preview_voices import choose, preview, running_site  # noqa: F401


@pytest.mark.parametrize("fault", ["missing", "refused", "incomplete"])
def test_voice_reply_stays_readable_without_buying_unplayable_audio(visitor, site, fault):
    me = visitor(phone=True)
    audio = (
        "undefined"
        if fault == "missing"
        else """class {
        constructor() { throw new DOMException('audio unavailable', 'NotSupportedError'); }
    }"""
    )
    if fault == "incomplete":
        audio = "class { async resume(){} async close(){} }"
    me.page.add_init_script(
        f"""Object.defineProperty(window, 'AudioContext', {{value: {audio}, configurable: true}});
        Object.defineProperty(window, 'webkitAudioContext', {{value: undefined, configurable: true}});"""
    )
    page = preview(me)
    choose(me)
    me.run("await host.openCharacter(value)", FENNI)
    speak = []
    page.on(
        "request", lambda req: speak.append(True) if req.url.endswith("/public/v2/voices/speak") else None
    )
    page.locator("#toggle-voice-ask").click()
    me.say("纸飞机呢")
    transcript = page.locator("#timeline [data-transcript]").last
    transcript.wait_for()
    me.until("return !host.busy()")
    page.locator(".voice-note-foot").get_by_text("暂时无法播放 · 可转文字", exact=True).wait_for()
    # It does not look like a recording that is ready to play.
    assert page.locator(".voice-note.silent use[href='#i-soundoff']").count() == 1
    # A gesture can repair a suspended player but cannot create a missing one.
    page.locator("#timeline [data-hear]").last.click()
    me.until("return !document.querySelector('#timeline .voice-note.loading')")
    transcript.click()
    page.locator(".voice-text").get_by_text("我听见了：纸飞机呢").wait_for()
    assert site.count("chat") == 1
    assert (len(speak), site.count("voice")) == (0, 0)
