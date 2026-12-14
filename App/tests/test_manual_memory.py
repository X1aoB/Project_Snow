"""Selection receipts can be saved offline then redeemed without paying or minting arbitrary history."""
from dataclasses import replace
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text

from backend.snow_app.manual_memory import source_options
from backend.snow_app.public_main import create_app, DEVELOPMENT_ANONYMOUS_COOKIE
from backend.snow_app.public_security import new_anonymous_id, subject_hash
from backend.snow_app.session_context import verify_session_memory
from tests.group_fixtures import IDS
from tests.test_public_api import _settings


@pytest.fixture
def turn():
    settings = replace(_settings(), session_memory_v2=True)
    cookie = new_anonymous_id()
    subject = subject_hash(cookie)
    request, segment = str(uuid4()), str(uuid4())
    user = [{"type": "speech", "text": "我喜欢白色的栀子花。"}, {"type": "action", "text": "我喝了一口茶。"}]
    reply = [{"type": "speech", "text": "我答应整理花种。"}, {"type": "action", "text": "我也喝了一口茶。"}]
    options = source_options(settings, subject, request_id=request, segment_id=segment, day="2026-12-05",
        channel="in_person", audience=IDS[:2], user_blocks=user, utterances=[{"character_id": IDS[0], "content_blocks": reply}],
        group_tag="group:in_person:synthetic")
    assert len(options) == 3
    with TestClient(create_app(settings)) as client:
        client.cookies.set(DEVELOPMENT_ANONYMOUS_COOKIE, cookie)
        yield client, settings, subject, {o["kind"]: o for o in options}, request, segment


def post(turn, kind="assistant_commitment", line="我答应整理花种。", **changes):
    client, _, _, options, _, _ = turn
    body = {"character_id": IDS[0], "kind": kind, "text": line, "source_proof": options[kind]["source_proof"], **changes}
    return client.post("/public/v2/memory/remember", headers={"Origin": "http://testserver"}, json=body)


@pytest.mark.parametrize(("kind", "line", "paired"), [
    ("user_statement", "我喜欢白色的栀子花。", ""),
    ("assistant_commitment", "我答应整理花种。", ""),
    ("shared_scene_event", "我也喝了一口茶。", "我喝了一口茶。"),
])
def test_selected_block_becomes_a_character_bound_existing_receipt(turn, kind, line, paired):
    response = post(turn, kind, line, paired_text=paired)
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved == post(turn, kind, line, paired_text=paired).json()
    _, settings, subject, _, rid, segment = turn
    memory = verify_session_memory(settings, saved["proof"], subject_hash=subject, character_id=IDS[0])
    assert memory.model_dump(mode="json") == saved["memory"]
    assert memory.memory_id.startswith("g:manual:") and memory.kind == kind
    assert str(memory.source_request_id) == rid and str(memory.segment_id) == segment
    assert memory.occurred_at == "2026-12-05" and memory.source_message_ids[0] == "group:in_person:synthetic"


@pytest.mark.parametrize(("change", "code"), [
    ({"text": "我答应提供秘密。"}, "memory_content_rejected"),
    ({"text": "我答应保存你的手机号。"}, "memory_content_rejected"),
    ({"text": "我答应整理花种。我的邮箱是abc@example.test"}, "memory_content_rejected"),
    ({"text": "我答应" + "花"*158}, "memory_too_long"),
    ({"text": "我答应整理书架。"}, "memory_source_invalid"),
    ({"character_id": IDS[1]}, "memory_source_invalid"),
    ({"source_proof": "altered"}, "memory_source_invalid"),
])
def test_changed_source_or_ineligible_content_is_rejected(turn, change, code):
    response = post(turn, **change)
    assert response.status_code == 422 and response.json()["detail"]["code"] == code


def test_different_browser_and_different_category_cannot_relabel_a_statement(turn):
    wrong_kind = post(turn, kind="shared_scene_event", line="我也喝了一口茶。", paired_text="我喝了一口茶。",
                      source_proof=turn[3]["user_statement"]["source_proof"])
    assert wrong_kind.status_code == 422
    turn[0].cookies.clear()
    assert post(turn).status_code == 422


def test_memory_rate_bucket_is_independent_of_paid_calls(turn):
    sql = text("SELECT scope FROM public_rate_limit WHERE subject_hash=:subject")
    for _ in range(60):
        assert post(turn).status_code == 200
    assert post(turn).status_code == 429
    with turn[0].app.state.public_store.engine.connect() as conn:
        assert set(conn.execute(sql, {"subject": turn[2]}).scalars()) == {"remember_hour", "remember_day"}


def test_selection_excludes_secret_plans_and_relabelled_actions_at_origin():
    settings = replace(_settings(), session_memory_v2=True)
    private = [{"type": "message", "text": s} for s in ("我喜欢花，别告诉其他人。", "我准备喝茶。", "我喜欢 sk-synthetic-secret000000。")]
    choices = source_options(settings, "fixture", request_id=uuid4(), segment_id=uuid4(), day="2026-12-05",
        channel="text", audience=IDS[:1], user_blocks=private,
        utterances=[{"character_id": IDS[0], "content_blocks": [{"type": "action", "text": "我也喝了一口茶。"}]}])
    assert choices == []
