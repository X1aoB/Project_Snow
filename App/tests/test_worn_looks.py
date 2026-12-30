"""Synthetic, isolated checks for user-chosen, character-bound clothing."""
import asyncio
import json

import pytest

from backend.snow_app.group_contracts import GroupError, validate_envelope
from backend.snow_app.mvp_service import MVPService
from backend.snow_app.wardrobe_release import WornLook
from tests.group_fixtures import Harness, IDS, envelope, events, output, utterance
from tests.test_group_extended_protocol import extended
from tests.worn_look_fixtures import selections


@pytest.mark.parametrize("gathering", [False, True])
def test_v2_shares_only_the_speakers_own_look_and_replays_after_release_change(gathering):
    async def scenario():
        h = Harness([output(utterance(cid, gathering=gathering)) for cid in IDS[:2]])
        try:
            extended(h, "gathering_tools", "mentions")
            request = envelope(gathering)
            request["protocol"] = "public-group-chat-v2"
            chat = request["chat"]
            if gathering:
                chat.update(participants=IDS[:2], mention=IDS[0])
            else:
                chat.update(members=IDS[:2], mention=IDS[0], mentions=IDS[:2])
            selected = {IDS[i]: f"look-test-{i}" for i in range(2)}
            chat["worn_looks"] = selected
            with pytest.raises(GroupError):
                validate_envelope({**request, "protocol": "public-group-chat-v1"}, "chat")
            assert (await h.post(request)).json()["detail"]["code"] == "invalid_look"
            h.app.state.wardrobe = selections(*IDS[:3])
            for invalid in [{IDS[2]: "look-test-2"}, {IDS[0]: "look-test-1"},
                            {IDS[0]: "look-old"}, {IDS[0]: {"armor": "自定义"}}, {}]:
                chat["worn_looks"] = invalid
                assert (await h.post(request)).status_code == 422
            assert not h.provider.calls
            chat["worn_looks"] = selected
            state = dict(events(await h.post(request)))["state"]
            assert state["disposition"] == "complete"
            assert len(h.provider.calls) == 2
            for i, call in enumerate(h.provider.calls):
                messages = call["messages"]
                assert f"合成时装{i}" in messages[0]["content"]
                assert f"合成装甲{i}" in messages[0]["content"]
                assert json.loads(messages[-1]["content"])["evidence"] == [
                    {"id": "doc-" + IDS[i], "text": "合成证据"}]
                assert f"合成时装{1-i}" not in json.dumps(messages, ensure_ascii=False)
                assert "look-test-" not in json.dumps(messages)
            h.app.state.wardrobe = None
            replay = dict(events(await h.post(request, recovery=True)))["state"]
            assert replay["idempotent_replay"] and replay["utterances"] == state["utterances"]
            chat.pop("worn_looks")
            assert (await h.post(request, recovery=True)).status_code == 409
            assert len(h.provider.calls) == 2
        finally:
            await h.close()
    asyncio.run(scenario())


def test_worn_style_requires_a_unique_mapping_for_source_documents():
    service = object.__new__(MVPService)
    owner, other = IDS[:2]
    look = WornLook(owner, "合成时装", "合成装甲")
    metadata = {"character_id": owner, "armor_id": "a", "armor_name": look.armor,
                "costume_name": look.title, "costume_id": "c", "requires_costume_context": True}
    row = dict(metadata, kind="costume", document_ids=["verified"])
    view = {"retrieval_document_ids": ["verified", "other"]}
    doc = {"document_id": "verified", "source_type": "character_costume", "metadata": metadata,
           "title": "合成时装"}
    service._style_index_cache = {owner: [row]}
    with pytest.raises(ValueError, match="invalid_look"):
        service._worn_style(other, look)
    context = service._worn_style(owner, look)
    assert service._allowed_document(doc, view, context, owner)
    assert not service._allowed_document(dict(doc, document_id="other"), view, context, owner)
    for change in ({"character_id": other}, {"armor_id": "different"}, {"costume_id": "different"}):
        assert not service._allowed_document(dict(doc, metadata={**metadata, **change}), view, context, owner)
    for candidates in ([], [row, dict(row, costume_id="ambiguous")], [dict(row, armor_name="其它装甲")]):
        service._style_index_cache = {owner: candidates}
        context = service._worn_style(owner, look)
        assert context["resolution"] == "wardrobe_only"
        assert not service._allowed_document(doc, view, context, owner)
