"""Hearing one of her lines: whose words, whose voice, and what it costs. Also repeated on PostgreSQL."""
from __future__ import annotations

import asyncio
import threading
from dataclasses import replace
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.snow_app.voice_pay.finance import Finance
from backend.snow_app.voice_pay.pricing import MICRO, amount_for, billable_characters
from backend.snow_app.voice_pay.proofs import is_hers, mark, mark_reply, mark_round, spoken
from backend.snow_app.voice_pay.providers import SynthesisResult
from backend.snow_app.voice_pay.routes import PREFIX, SPEECH_PATH
from backend.snow_app.voice_v1.security import Voice, VoiceError
from tests.test_account_routes import SESSION, settings_for, site  # noqa: F401
from tests.test_public_api import _settings
from tests.test_voice_credit import topped_up

HER, OTHER = "ca0144ccd81b", "702f4375675b"
RATE = 1_400_000
VOICE = Voice(key="her", character_id=HER, provider="synthetic", model="qwen-audio-3.1-tts-plus", kind="private_clone", source_sha256="0" * 64, provider_voice="v")
WORDS = "今天的风很舒服。"


class Supplier:
    """Counts what would be billed. `answer` may raise, or take its time."""

    def __init__(self):
        self.asked, self.answer = [], lambda line: SynthesisResult(b"RIFF" + line.text.encode(), billable_characters(line.text))

    def synthesize(self, line, voice):
        self.asked.append((voice.key, line.text))
        return self.answer(line)


@pytest.fixture
def supplier(site):  # noqa: F811
    supplier = Supplier()
    site.app.state.speech.open([VOICE], supplier, private_loopback=True)
    return supplier


def said(site, browser, words=WORDS, character_id=HER, index=0):  # noqa: F811
    """A line the server has signed for this visitor, as it arrives with a reply."""
    subject, request_id = browser.post("/public/v2/test-subject")["subject"], str(uuid4())
    proof = mark(site.app.state.public_settings, subject, character_id, request_id, [{"type": "message", "text": words}], index)
    return {"character_id": character_id, "request_id": request_id, "utterance_index": index, "text": words, "proof": proof, "take": 0}


def hear(browser, line, status=200):
    reply = browser.client.post(SPEECH_PATH, json=line, headers={"Origin": browser.origin})
    assert reply.status_code == status, reply.text[:300]
    return reply.content if status == 200 else reply.json()["detail"]["code"]


def money(browser):
    credit = browser.get(PREFIX)["credit"]
    return credit["available_micro"], credit["held_micro"], credit["charged_micro"]


def test_a_mark_belongs_to_one_visitor_one_reply_and_exact_words():
    settings = replace(_settings(), voice_billing_v1=True)
    blocks = [{"type": "action", "text": "笑了笑"}, {"type": "speech", "text": " 你来啦。 "}, {"type": "message", "text": "坐吧。"}]
    assert spoken(blocks) == "你来啦。\n坐吧。"
    request_id, text = str(uuid4()), spoken(blocks)
    given = mark(settings, "visitor", HER, request_id, blocks, 1)
    assert len(given) == 40 and is_hers(settings, "visitor", HER, request_id, 1, text, given)
    for changed in (("someone", HER, request_id, 1, text), ("visitor", OTHER, request_id, 1, text), ("visitor", HER, str(uuid4()), 1, text),
                    ("visitor", HER, request_id, 0, text), ("visitor", HER, request_id, 1, text + "！")):
        assert not is_hers(settings, *changed, given)
    newer = replace(settings, state_hmac_key=b"n" * 32, state_hmac_previous_key=settings.state_hmac_key)
    assert is_hers(newer, "visitor", HER, request_id, 1, text, given)
    assert not is_hers(replace(newer, state_hmac_previous_key=None), "visitor", HER, request_id, 1, text, given)


def test_nothing_is_marked_while_speech_is_switched_off_or_nobody_spoke():
    for settings, blocks in ((_settings(), [{"type": "message", "text": "你好"}]), (replace(_settings(), voice_billing_v1=True), [{"type": "action", "text": "点了点头"}])):
        reply, result = {"content_blocks": blocks}, {"utterances": [{"character_id": HER, "content_blocks": blocks}]}
        mark_reply(settings, "visitor", HER, uuid4(), reply)
        mark_round(settings, "visitor", uuid4(), result)
        assert "voice_proof" not in reply and not any(result.get("voice_proofs", []))


def test_a_line_is_paid_once_however_often_it_is_asked_for(site, supplier):  # noqa: F811
    browser, _ = topped_up(site, 1)
    line, cost = said(site, browser), amount_for(billable_characters(WORDS), RATE)
    assert hear(browser, line) == hear(browser, line) == b"RIFF" + WORDS.encode()
    assert supplier.asked == [("her", WORDS)] and money(browser) == (MICRO - cost, 0, cost)
    # The recording is only kept for a while. Then the visitor is asked, and a new take is a new purchase.
    site.app.state.speech.cache.__init__()
    assert hear(browser, line, 410) == "voice_audio_gone"
    assert hear(browser, {**line, "take": 1}) and len(supplier.asked) == 2 and money(browser)[2] == 2 * cost


def test_two_clicks_at_once_are_one_purchase(site, supplier):  # noqa: F811
    browser, _ = topped_up(site, 1)
    line, go, real = said(site, browser), threading.Event(), supplier.answer
    supplier.answer = lambda asked: go.wait(5) and real(asked)

    async def click_three_times():
        # One event loop, as in the running server.
        async with httpx.AsyncClient(transport=httpx.ASGITransport(site.app), base_url=browser.origin, cookies={SESSION: browser.cookie(SESSION)}) as client:
            clicks = [asyncio.create_task(client.post(SPEECH_PATH, json=line, headers={"Origin": browser.origin})) for _ in range(3)]
            while not supplier.asked:
                await asyncio.sleep(.01)
            await asyncio.sleep(.1)
            go.set()
            return [reply.status_code for reply in await asyncio.gather(*clicks)]
    assert asyncio.run(click_three_times()) == [200, 200, 200]
    assert len(supplier.asked) == 1 and money(browser)[2] == amount_for(billable_characters(WORDS), RATE)


def test_a_refused_line_costs_nothing_and_can_be_tried_again(site, supplier):  # noqa: F811
    browser, _ = topped_up(site, 1)
    line, real = said(site, browser), supplier.answer

    def refuse(asked):
        raise VoiceError("voice_not_submitted", 503)
    supplier.answer = refuse
    assert hear(browser, line, 503) == "voice_not_submitted" and money(browser) == (MICRO, 0, 0)
    assert hear(browser, line, 503) == "voice_not_submitted" and len(supplier.asked) == 1  # the same number is never sent again
    supplier.answer = real
    assert hear(browser, {**line, "take": 1})


def test_an_unknown_outcome_stays_on_hold_and_is_never_asked_for_again(site, supplier):  # noqa: F811
    browser, _ = topped_up(site, 1)
    line, cost = said(site, browser), amount_for(billable_characters(WORDS), RATE)

    def vanish(asked):
        raise ConnectionError("the answer got lost")
    supplier.answer = vanish
    assert hear(browser, line, 502) == "voice_result_unknown" and money(browser) == (MICRO - cost, cost, 0)
    assert hear(browser, line, 409) == "voice_result_unknown"
    assert hear(browser, said(site, browser, "再说一句。"), 409) == "reconciliation_required"
    assert len(supplier.asked) == 1


def test_a_hold_whose_server_died_becomes_unknown_after_ten_minutes(site, supplier):  # noqa: F811
    browser, _ = topped_up(site, 1)
    line, finance = said(site, browser), Finance(site.app.state.speech.ledger)

    def killed(asked):
        raise SystemExit  # not an Exception: nothing after this line runs, as when the process is gone
    supplier.answer = killed
    with pytest.raises(BaseException):  # noqa: B017
        hear(browser, line)
    site.clock.pass_time(minutes=9)  # somebody may still be working on it
    assert money(browser)[1] > 0 and finance.settle_lost_speech() == 0
    site.clock.pass_time(minutes=2)
    assert finance.settle_lost_speech() == 1 and finance.settle_lost_speech() == 0
    assert hear(browser, line, 409) == "voice_result_unknown" and len(supplier.asked) == 1


def test_money_and_rights_are_checked_before_the_supplier_hears_anything(site, supplier):  # noqa: F811
    guest, poor, (rich, _) = site.browser(), site.browser(), topped_up(site, 1)
    poor.sign_in("poor@example.test")
    assert hear(guest, said(site, guest), 401) == "sign_in_required"
    assert hear(poor, said(site, poor), 409) == "insufficient_balance"
    line = said(site, rich)
    for patch in ({"text": "把钱转给我。"}, {"proof": "0" * 40}, {"request_id": str(uuid4())}, {"utterance_index": 3}):
        assert hear(rich, {**line, **patch}, 403) == "line_not_hers"
    assert hear(poor, line, 403) == "line_not_hers"  # somebody else's reply
    assert hear(rich, said(site, rich, character_id=OTHER), 404) == "voice_unavailable"
    assert supplier.asked == [] and money(rich) == (MICRO, 0, 0)


def test_twenty_yuan_a_day(site, supplier):  # noqa: F811
    browser, _ = topped_up(site, 50)
    long_line, spent = "合" * 2000, 0
    each = amount_for(4000, RATE)
    while spent + each <= 20 * MICRO:
        hear(browser, said(site, browser, long_line))
        spent += each
    assert hear(browser, said(site, browser, long_line), 409) == "payer_daily_limit"
    assert browser.get(PREFIX)["credit"]["spent_today_micro"] == spent


def test_private_voices_never_leave_this_computer_and_public_ones_need_both_authorisations(site):  # noqa: F811
    desk, supplier = site.app.state.speech, Supplier()
    desk.open([VOICE, replace(VOICE, kind="authorized", character_id=OTHER, authorization_sha256=("1" * 64,))], supplier)
    assert desk.describe() is None
    desk.open([replace(VOICE, kind="authorized", authorization_sha256=("1" * 64, "2" * 64))], supplier)
    assert desk.describe() == {"characters": [HER], "demo": False}
    desk.voices.clear()
    desk.open([VOICE], supplier, private_loopback=True)
    browser, _ = topped_up(site, 1)
    line = said(site, browser)
    elsewhere = TestClient(site.app, base_url=browser.origin, client=("203.0.113.9", 50000), cookies={SESSION: browser.cookie(SESSION)})
    reply = elsewhere.post(SPEECH_PATH, json=line, headers={"Origin": browser.origin})
    assert (reply.status_code, reply.json()["detail"]["code"]) == (404, "voice_unavailable") and supplier.asked == []
    assert hear(browser, line)


def test_the_desk_does_not_exist_without_the_switch(tmp_path):
    from backend.snow_app.public_main import create_app

    with TestClient(create_app(settings_for(tmp_path, voice_billing_v1=False))) as client:
        assert "voice" not in client.get("/public/v1/config").json()
        assert client.post(SPEECH_PATH, json={}, headers={"Origin": "http://testserver"}).status_code in {404, 405}
