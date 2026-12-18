"""Character-bound session memory receipts shared by the two conversation surfaces."""
from __future__ import annotations

from datetime import UTC, datetime
import hashlib
import re

from .dialogue_turn import parse_turn_frame
from .dialogue_v2_service import DialogueV2Service
from .mvp_policy import MVP_CHARACTERS
from .public_contracts import SessionMemory
from .public_security import PublicSecurityError
from .session_context import sign_session_memory, verify_session_memory
from .voice_marks import speaking
from .dialogue_history import sensitive


def _enabled(settings):
    return "shared_memory" in getattr(settings, "group_features", ()) and settings.session_memory_v2


def _audience(data):
    return data.get("participants") or data["members"]


def _scope_tag(data):
    digest = hashlib.sha256(",".join(sorted(_audience(data))).encode("ascii")).hexdigest()[:24]
    return "group:" + data["communication_channel"] + ":" + digest


def _sentences(text):
    return (match.group().strip() for match in re.finditer(r"[^。！？!?\n]+[。！？!?]*", text))


def _eligible_statement(sentence, *, commitment=False):
    frame = parse_turn_frame(sentence)
    if (not frame.clauses or re.search(r"[？?]|(?:吗|么|呢)[。！!，,；;]?$", sentence)
            or any(not c.ordinary_memory_scope for c in frame.clauses)):
        return False
    if commitment:
        # The undertaking is made now; its explicit performance date may be in the future.
        return bool(re.match(r"^(?:好[的啊呀]?[，,]\s*)?我(?:答应|保证|承诺|会记得|来负责).+", sentence)
                    and not re.search(r"秘密|身份|戒指|恒约",sentence)
                    and all(c.time_scope != "hypothetical" for c in frame.clauses))
    return (not DialogueV2Service._TOPIC_BLOCK.search(sentence) and any(c.completed_ordinary for c in frame.clauses)
            and all(c.time_scope == "now" for c in frame.clauses))


def _observations(data, utterances):
    channel = data["communication_channel"]
    label = "聚会中" if channel == "in_person" else "群聊中"
    audience = set(_audience(data))
    names = {c.character_id: c.display_name for c in MVP_CHARACTERS}
    user = data.get("content_blocks", []) if data.get("trigger","user") == "user" else []
    for line in utterances:
        speaker = line["character_id"]
        if speaker not in audience:
            continue
        for block in line["content_blocks"]:
            for sentence in _sentences(block.get("text", "")):
                if block["type"] in {"message","speech"} and _eligible_statement(sentence, commitment=True):
                    yield speaker, "assistant_commitment", label + names.get(speaker,speaker) + "说：" + sentence
                if channel == "in_person" and block["type"] == "action":
                    for u in user:
                        if u["type"] != "action":
                            continue
                        for action in _sentences(u["text"]):
                            if (not re.search(r"[？?]", action + sentence)
                                    and DialogueV2Service.ordinary_action_pair(action, sentence)):
                                value = label + "分析员：" + action + " " + names.get(speaker,speaker) + "：" + sentence
                                yield None, "shared_scene_event", value
    for block in user:
        if block["type"] not in {"message","speech"}:
            continue
        for sentence in _sentences(block["text"]):
            if _eligible_statement(sentence):
                yield None, "user_statement", label + "分析员说：" + sentence
            if channel == "text":
                topic = DialogueV2Service.communicator_topic_value(parse_turn_frame(sentence))
                if topic:
                    yield None, "communicator_topic", label + "分析员聊到：" + sentence


def attach_group_memories(settings, subject, data, result):
    if speaking(settings) and not result.get("terminal_error"):
        from .voice_marks import mark_round

        mark_round(settings, subject, data["request_id"], result)
    if not _enabled(settings) or result.get("terminal_error") or not result.get("utterances"):
        return
    if (data.get("quote") or sensitive(data.get("topic", "")) or
            any(sensitive(block.get("text", "")) for block in data["content_blocks"])):
        return
    # The checkpoint stores the best observation supported by this exact
    # prefix, so even an expired worker can deliver it. Publish proofs only
    # once the prefix is terminal; a later personal promise can outrank a topic.
    request_id = data["request_id"]
    tag = _scope_tag(data)
    from .manual_memory import source_options

    result["remember_sources"] = source_options(settings, subject, request_id=request_id, segment_id=data["group_id"],
        day=result.get("site_day") or data.get("local_day_key") or datetime.now(UTC).date().isoformat(), channel=data["communication_channel"],
        audience=_audience(data), user_blocks=data.get("content_blocks", []) if data.get("trigger", "user") == "user" else [],
        utterances=result["utterances"], group_tag=tag)
    receipts = {}
    candidates = [(speaker, kind, value) for speaker,kind,value in _observations(data, result["utterances"])
                  if 0 < len(value) <= 160 and not sensitive(value)]
    if not candidates and data.get("turn_style") == "natural":
        # A witnessed remark can be recalled as a remark, never as an accomplished deed.
        # Do not promote private votes, quoted material or unspoken game outcomes.
        names = {c.character_id: c.display_name for c in MVP_CHARACTERS}
        meeting = data["communication_channel"] == "in_person"
        for line in result["utterances"]:
            cid = line["character_id"]
            if cid not in _audience(data):
                continue
            for block in line["content_blocks"]:
                text = block.get("text", "").strip()
                if block["type"] not in {"speech", "message"} or not text or sensitive(text):
                    continue
                value = ("小聚时" if meeting else "群聊中") + names.get(cid, "群友") + "说过：" + text
                if len(value) <= 160:
                    candidates.append((cid, "shared_scene_event" if meeting else "communicator_topic", value))
                break
    if not candidates:
        return
    for owner in _audience(data):
        previous = {m.value for m in _verified(settings, subject, data, owner)}
        def priority(row):
            speaker, kind, _ = row
            return (speaker == owner, kind == "shared_scene_event", kind == "assistant_commitment")
        for speaker,kind,value in sorted(candidates, key=priority, reverse=True):
            if value in previous:
                continue
            if speaker and speaker != owner and kind == "assistant_commitment":
                kind = "shared_scene_event"  # Witnessed words, attributed to the person making the promise.
            memory = SessionMemory(memory_id=f"g:{request_id}:{owner}:0", kind=kind, value=value,
                segment_id=data["group_id"], source_request_id=request_id,
                occurred_at=data.get("local_day_key", ""), source_message_ids=[tag, request_id])
            try:
                proof = sign_session_memory(settings,memory,subject_hash=subject,character_id=owner)
            except PublicSecurityError:
                # The portable signed proof has its own byte budget. An
                # oversize observation must never truncate a sentence or a chat.
                continue
            receipts[owner] = [{"memory":memory.model_dump(mode="json"),"proof":proof}]
            break
    if receipts:
        result["member_memories"] = receipts


def _verified(settings, subject, data, owner):
    if not _enabled(settings) or owner not in _audience(data):
        return
    for item in data.get("memories", {}).get(owner, [])[:12]:
        if not isinstance(item, dict):
            continue
        try:
            memory = verify_session_memory(settings, item.get("proof", ""), subject_hash=subject, character_id=owner)
        except (PublicSecurityError, TypeError, ValueError):
            continue
        if memory and memory.model_dump(mode="json") == item.get("memory"):
            yield memory


def _common(memory, data):
    return (str(memory.segment_id) == data["group_id"] and memory.source_message_ids
            and memory.source_message_ids[0] == _scope_tag(data))


def _may_tell(memory, data):
    return bool(memory.memory_id.startswith("g:") and _common(memory, data) and not sensitive(memory.value))


def prepare_group_memories(settings, subject, data):
    """Only the signing owner may use a receipt. Preserve promise vs. past event."""
    return {
        owner: [
            {"kind": memory.kind, "value": memory.value,
             "source": "group" if memory.memory_id.startswith("g:") else "solo"}
            for memory in _verified(settings, subject, data, owner) if _may_tell(memory, data)
        ]
        for owner in _audience(data) if owner in data.get("memories", {})
    }


def _private_user_preference_conflict(memory, text):
    if memory.kind != "user_statement":
        return False
    preference = re.compile(r"(?:我|分析员)(不?喜欢|讨厌)([^。！？；，、\s]{1,24})")
    for match in preference.finditer(memory.value):
        verb, item = match.groups()
        opposite = r"(?:不喜欢|讨厌)" if verb == "喜欢" else "喜欢"
        if re.search(r"(?:分析员|你)(?:很|最|也|一直)?" + opposite + re.escape(item), text):
            return True
    return False


_PRIVATE_PREFIX = re.compile(
    r"^(?:(?:群聊中|聚会中)?分析员说|分析员|你|我|私下|单独|偷偷|只告诉你|跟你说|告诉你|"
    r"约好|提到|说过|聊到|的|喜欢|最爱|偏爱|不喜欢|讨厌|电话(?:号码)?是|手机号是|地址是|住在)+"
)


def _private_fragments(value):
    for clause in re.split(r"[。！？!?；;，,：:\n]", value):
        fragment = _PRIVATE_PREFIX.sub("", clause.strip())
        normalized = re.sub(r"\W", "", fragment).casefold()
        if len(normalized) >= 4:
            yield normalized
    # Punctuation, casting a telephone number as digits, or changing the
    # sentence prefix need not reproduce the source sentence to identify it.
    for token in re.findall(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}|[0-9](?:[0-9 -]{4,}[0-9])", value, re.ASCII):
        yield re.sub(r"\W", "", token).casefold()


def _discloses_short_detail(memory, text):
    # Two-character names and preferences are often ordinary words. A match
    # needs both the value and attribution to the analyst.
    patterns = (
        (r"(?:我|分析员)(?:的名字是|的姓名是|叫|姓)([^，。！？；、\s]{1,4})(?:[，。！？；\s]|$)",
         r"(?:分析员|你)(?:的名字是|的姓名是|叫|姓)"),
        (r"(?:我|你|分析员)(?:最|很)?(?:不喜欢|喜欢|讨厌|偏爱)([^，。！？；、\s]{1,3})(?:[，。！？；\s]|$)",
         r"(?:分析员|你)(?:最|很|一直|也)?(?:不喜欢|喜欢|讨厌|偏爱)"),
    )
    for source, attribution in patterns:
        for match in re.finditer(source, memory.value):
            if re.search(attribution + re.escape(match.group(1)), text):
                return True
    return False


def private_echo(settings, subject, data, speaker, text):
    normalized = re.sub(r"\W", "", text).casefold()
    for memory in _verified(settings, subject, data, speaker):
        if _may_tell(memory, data):
            continue
        if any(fragment in normalized for fragment in _private_fragments(memory.value)):
            return True
        if _private_user_preference_conflict(memory, text) or _discloses_short_detail(memory, text):
            return True
    return False
