"""A visit and its communicator share a route but have separate voice playback."""
from tests.browser.site import FENNI
from tests.browser.test_chat_voice_exit import STOPPED, face, listen, note, room  # noqa: F401
from tests.browser.test_game_speech import running_site  # noqa: F401
from tests.browser.test_inline_rounds import open_truth
from tests.browser.test_preview_feedback import click
from tests.browser.test_preview_voices import choose


def change(me, channel):
    page = me.page
    if channel == "text":
        page.locator("#stage-more").click()
        page.get_by_text("离开芬妮身边，用通讯器聊", exact=True).click()
    else:
        page.locator("#go-in-person").click()
        page.locator("#arrival-curtain").wait_for(state="hidden")
    me.until("""return !host.busy() && host.currentThread().channel === value &&
        document.getElementById('chat-app').dataset.channel === value && location.hash === '#chat'""", channel)


def test_leave_after_recording_an_inline_game_stops_manual_playback(room, site):
    me = room
    choose(me)
    assert me.run("return host.visitCharacter(value)", FENNI)
    me.page.locator("#arrival-curtain").wait_for(state="hidden")
    me.until("return !host.busy()")
    me.say("演示")
    # The arrival greeting already has a voice proof. While the send is
    # awaiting local storage the host can still be idle with just that greeting.
    me.until("""const rows = host.currentThread().messages;
        const sent = rows.findLast(m => m.role === 'user');
        const reply = rows.findLast(m => m.role === 'assistant');
        if (!sent?.requestId || sent.status !== 'sent' || reply?.requestId !== sent.requestId ||
            reply.status !== 'sent' || !reply.voiceProof || host.busy()) return false;
        window.saved = reply;
        return true""")
    me.run("await projectSnowVoice.finished()")
    me.page.locator("#message-input").fill("保留")
    game = open_truth(me.page, face=True)
    game.locator("textarea").fill("测试")
    click(game, "回答")
    click(game, "记入手账")
    me.until("return !host.state.playingActivity")
    assert me.page.locator("#message-input").input_value() == "保留"
    me.page.locator("#message-input").fill("")
    listen(me, go_home=False)
    before = site.count("voice")
    me.run("projectSnowVoice.toggle(saved)")
    me.until("return probe.starts.length === 1")
    change(me, "text")
    assert me.run(STOPPED)
    assert site.count("voice") == before


def test_switch_from_live_face_to_text_and_return_does_not_revive_old_audio(room, site):
    me = room
    face(me)
    me.say("第一段")
    me.until("return !host.busy() && probe.starts.length === 1 && probe.mouths.includes(true)")
    change(me, "text")
    assert me.run(STOPPED)
    assert me.run("return probe.mouths.at(-1) === false")
    change(me, "in_person")
    me.say("第二段")
    me.until("return probe.starts.length === 2 && probe.mouths.at(-1)")
    assert me.run("""probe.starts[0].ended(); await wait(160);
        return probe.starts.length === 2 && !probe.starts[1].stopped && probe.mouths.at(-1)""")
    assert site.count("voice") == 2


def test_visit_stops_a_communicator_note_without_interrupting_the_greeting(room):
    me = room
    bubble = note(me, False)
    bubble.click()
    me.until("return probe.starts.length === 1")
    change(me, "in_person")
    assert me.run(STOPPED)


def test_old_decode_cannot_start_after_a_channel_round_trip(room):
    from tests.browser.test_dialogue_visits import arrivals

    me = room
    bubble = note(me, False)
    calls, _ = arrivals(me)  # No playback proof; the only possible source is the held note.
    me.run("probe.hold = true")
    bubble.click()
    me.until("return !!probe.release")
    change(me, "in_person")
    change(me, "text")
    me.run("probe.release(); await wait(200)")
    assert len(calls) == 1
    assert me.run("return !probe.starts.length")
    bubble.click()
    me.until("return probe.starts.length === 1")


def test_held_note_cannot_interrupt_the_first_spoken_greeting(room, site):
    me = room
    bubble = note(me, False)
    me.run("probe.hold = true")
    bubble.click()
    me.until("return !!probe.release")
    assert me.run("return !probe.starts.length") and site.count("voice") == 1
    change(me, "in_person")
    me.until("return probe.starts.length === 1 && probe.mouths.at(-1)")
    assert me.run("return host.currentThread().messages.some(m => m.source === 'presence_arrival' && !!m.voiceProof)")
    assert site.count("arrival") == 1 and site.count("voice") == 2
    assert me.run("""probe.release(); await wait(200);
        return probe.starts.length === 1 && !probe.starts[0].stopped && probe.mouths.at(-1)""")
    change(me, "text")
    assert me.run(STOPPED)
    bubble.click()
    me.until("return probe.starts.length === 2")
    assert site.count("arrival") == 1 and site.count("voice") == 2


def saved_face_line(me):
    face(me)
    me.say("已保存")
    me.until("return probe.starts.length === 1 && !host.busy() && probe.mouths.includes(true)")
    me.run("""window.saved = host.currentThread().messages.findLast(m => m.role === 'assistant' && m.voiceProof);
        projectSnowVoice.skipSpeech();""")
    me.until("return !host.state.typingByCharacter.size && !host.busy()")
    assert me.run(STOPPED)


def test_leave_before_typing_is_registered_keeps_the_new_manual_replay(room, site):
    me = room
    saved_face_line(me)
    assert me.run("""const pending = host.submitUserBlocks([{type:'speech', text:'稍后'}]);
        const beforeTyping = !host.state.typingByCharacter.size;
        host.go('list');
        host.go('chat');
        projectSnowVoice.toggle(saved);
        return beforeTyping && await pending;""")
    me.until("return !host.busy() && !host.state.typingByCharacter.size && probe.starts.length === 2")
    assert me.run("""const row = host.currentThread().messages.at(-1);
        return !probe.starts[1].stopped && (await host.storeGet('messages', row.id)).status === 'sent'""")
    assert site.count("voice") == 1


def test_delayed_face_replay_cannot_touch_new_source_after_same_actor_return(room, site):
    me = room
    saved_face_line(me)
    me.run("probe.hold = true; projectSnowVoice.toggle(saved)")
    me.until("return !!probe.release")
    change(me, "text")
    change(me, "in_person")
    me.run("projectSnowVoice.toggle(saved)")
    me.until("return probe.starts.length === 2")
    me.run("probe.release(); probe.starts[0].ended(); await wait(200)")
    assert me.run("return probe.starts.length === 2 && !probe.starts[1].stopped")
    assert site.count("voice") == 1
