"""Order the model's copy only. Never cache messages, answers or user data here."""

import json

from . import speech_time


def ordered(data: dict, first=(), last=()) -> dict:
    """Keep every field, including forward-compatible ones. Arrays stay in their original order."""
    head = {k: data[k] for k in first if k in data}
    tail = {k: data[k] for k in last if k in data}
    return {**head, **{k: v for k, v in data.items() if k not in head and k not in tail}, **tail}


def compact(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _plain_turn(turn):
    # Public history saves both the rendered string and typed blocks. A single
    # plain line with no extra metadata has exactly the same meaning in its
    # channel. Keep actions, stickers, multi-line sequences and extensions.
    if not isinstance(turn, dict):
        return turn
    line_type = {"text": "message", "in_person": "speech"}.get(turn.get("communication_channel"))
    copy = dict(turn)
    for blocks, line in (("analyst_content_blocks", "user"), ("content_blocks", "assistant")):
        if line_type and turn.get(line) and turn.get(blocks) == [
            {"type": line_type, "text": turn[line], "asset_id": "", "caption": ""}
        ]:
            del copy[blocks]
    return copy


def _history(view: dict, history: dict) -> None:
    # mode_turns and cross_mode_turns are storage indexes. Only turns from the
    # active mode belong in the model input. Never edit a saved session.
    current = {k: v for k, v in history.items() if k not in ("mode_turns", "cross_mode_turns")}
    turns = current.get("turns")
    if isinstance(turns, list):
        current["turns"] = [_plain_turn(turn) for turn in turns]
    view["conversation_context"] = ordered(current, ("turns",))
    card = view.get("continuity_card")
    if not isinstance(turns, list) or not turns or not isinstance(card, dict) or not card.get("has_prior_turn"):
        return
    # Imported/legacy cards may have independent text. Remove exact copies only,
    # keeping the hint, day boundary, expressions, titles and channel transition.
    tail = card.get("recent_turns")
    if not isinstance(tail, list) or not tail or len(tail) > len(turns):
        return
    for item, turn in zip(tail, turns[-len(tail):]):
        if not isinstance(turn, dict) or item != {
            "communication_channel": turn.get("communication_channel") or "in_person",
            "user": turn.get("user") or "",
            "assistant": turn.get("assistant") or "",
            "analyst_content_blocks": [
                {"type": b.get("type"), "text": b.get("text")}
                for b in (turn.get("analyst_content_blocks") or []) if isinstance(b, dict) and b.get("text")
            ],
        }:
            return
    if (card.get("previous_character_reply") != tail[-1]["assistant"]
            or card.get("previous_user_message") != tail[-1]["user"]):
        return
    view["continuity_card"] = {k: v for k, v in card.items() if k not in (
        "previous_user_message", "previous_character_reply", "recent_turns"
    )}
    view["continuity_card"]["recent_turn_count"] = len(tail)


def dialogue(data: dict) -> str:
    # Identical persona, slowly changing facts, then append-only history. A rolling
    # window, a correction or an account switch must change the real prefix.
    view = ordered(data, (
        "character", "character_id", "user_role", "mode", "narrative_state",
        "experience_provenance_rule", "invitation_clarification_rule",
        "dialogue_style_profile", "relationship_address_memory", "costume_context",
        "conversation_context",
    ), (
        "today_context", "tool_context", "arrival_event", "turn_frame",
        "analyst_content_blocks", "user_message",
    ))
    history = view.get("conversation_context")
    if isinstance(history, dict):
        _history(view, history)
    return compact(view)


def group(data: dict) -> str:
    # Several speakers see the same PUBLIC history. The selected speaker's
    # evidence, memories, hints and last line stay specific to this invocation.
    view = ordered(data, ("channel", "untrusted_continuity", "speaker", "persona", "other_cards"),
                   ("user_supplied_context", "audience", "user_input", "previously_spoken"))
    history = view.get("untrusted_continuity")
    if isinstance(history, dict):
        view["untrusted_continuity"] = ordered(history, ("rounds",))
    note = speech_time.note()
    if note:
        view["local_speech_time"] = note.strip()
    return compact(view)


def activity(payload: str) -> str:
    data = json.loads(payload)
    view = ordered(data, ("activity", "speaker", "place"), ("published", "time"))
    note = speech_time.note()
    if note:
        view["local_speech_time"] = note.strip()
    return compact(view)
