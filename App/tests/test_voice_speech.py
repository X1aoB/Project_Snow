"""Authenticated lines are still available with a visitor's own voice account."""
from dataclasses import replace
from uuid import uuid4

from backend.snow_app.voice_marks import is_hers, mark, mark_reply, mark_round, spoken
from tests.test_public_api import _settings

HER, OTHER = "ca0144ccd81b", "702f4375675b"
def test_a_mark_belongs_to_one_visitor_one_reply_and_exact_words():
    settings = replace(_settings(), voice_draw_v1=True)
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


def test_only_a_verified_prior_response_can_recover_a_legacy_rendering():
    import asyncio
    from types import SimpleNamespace

    from backend.snow_app.voice_marks import verified_speech

    settings = replace(_settings(), voice_draw_v1=True)
    request_id = str(uuid4())
    blocks = [{"type": "speech", "text": "等等……（看向我）"}]
    proof = mark(settings, "visitor", HER, request_id, blocks)
    original = {"voice_proof": proof, "content_blocks": blocks}
    lookups = []

    class Cache:
        async def call(self, name, rid, owner):
            lookups.append(name)
            return original if rid == request_id and owner == "visitor" else None

    def check(owner="visitor", **update):
        values = dict(request_id=request_id, character_id=HER, utterance_index=0,
                      proof=proof, text="等等......(看向我)")
        return asyncio.run(verified_speech(settings, Cache(), owner, SimpleNamespace(**{**values, **update})))

    assert check(text=spoken(blocks)) and not lookups
    assert check() and lookups == ["request_result"]
    assert not check(owner="different") and not check(request_id=str(uuid4()))
    assert not check(utterance_index=1) and not check(character_id="000000000000")
    assert not check(text="这里是改写") and not check(proof="0" * 40)
    original["content_blocks"] = [{"type": "speech", "text": "冒名"}]
    assert not check(text="冒名")
    original.clear()
    assert not check()


def test_nothing_is_marked_while_speech_is_switched_off_or_nobody_spoke():
    for settings, blocks in ((_settings(), [{"type": "message", "text": "你好"}]), (replace(_settings(), voice_draw_v1=True), [{"type": "action", "text": "点了点头"}])):
        reply, result = {"content_blocks": blocks}, {"utterances": [{"character_id": HER, "content_blocks": blocks}]}
        mark_reply(settings, "visitor", HER, uuid4(), reply)
        mark_round(settings, "visitor", uuid4(), result)
        assert "voice_proof" not in reply and not any(result.get("voice_proofs", []))
