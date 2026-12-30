"""Expression direction stays within the current face-to-face dialogue."""
import pytest
from pydantic import ValidationError

from backend.snow_app.expression_cues import expression_direction, recent_expressions
from backend.snow_app.mvp_policy import MVP_CHARACTERS
from backend.snow_app.mvp_service import MVPService
from backend.snow_app.public_contracts import HistoryTurn
from backend.snow_app.public_service import _history_turns


def spoken(role, **extra):
    return HistoryTurn(role=role, communication_channel="in_person", content="合成样例", **extra)


def test_replay_compatibility_and_contextual_expression_choice():
    model = MVPService.__new__(MVPService)
    tess = next(c for c in MVP_CHARACTERS if c.display_name == "苔丝")
    old = spoken("assistant")
    assert "expression_state" not in old.model_dump()
    history = [spoken("user"), old]
    for cue in ("gentle_smile", "relieved", "relieved"):
        history.extend([spoken("user"), spoken("assistant", expression_state=cue)])
    turns = _history_turns(history)
    card = model._continuity_card({"turns": turns}, "in_person")
    assert card["recent_expressions"] == ["gentle_smile", "relieved", "relieved"]
    for compact in (False, True):
        prompt = model._system_prompt(tess, None, communication_channel="in_person",
                                      continuity_card=card, dialogue_v2=compact)
        assert "gentle_smile → relieved → relieved" in expression_direction(card["recent_expressions"])
        assert "continuity_card.recent_expressions" in prompt
        assert prompt == model._system_prompt(tess, None, communication_channel="in_person",
                                              continuity_card={}, dialogue_v2=compact)
        assert "心情延续时可以保持" in prompt and "羞意可以用 embarrassed" in prompt
        assert "放下担忧才用 relieved" in prompt
        assert "动作结束时留在脸上的神态仍要单独判断" in prompt
        assert "amused" in prompt and "concerned" in prompt
    assert "刚才的表情" not in model._system_prompt(tess, None, communication_channel="text", continuity_card=card)
    assert not recent_expressions(turns, "text")
    assert not recent_expressions([*turns, {"communication_channel": "text"}], "in_person")
    assert not recent_expressions([*turns, {}], "in_person")


def test_no_free_text_or_analyst_stage_directions_in_history_cues():
    assert "injected" not in expression_direction(["injected", "relieved", {}])
    for role, channel, value in [("user", "in_person", "relieved"), ("assistant", "text", "happy"),
                                 ("assistant", "in_person", "injected")]:
        with pytest.raises(ValidationError):
            HistoryTurn(role=role, communication_channel=channel, content="合成样例", expression_state=value)
