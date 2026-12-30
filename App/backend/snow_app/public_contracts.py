"""Typed wire contracts for the public, registration-free API."""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictBool, StringConstraints, field_validator, model_validator

from .wardrobe_release import LOOK_ID

LookId = Annotated[str, StringConstraints(strict=True, strip_whitespace=False, pattern=LOOK_ID)]


def _supplied_look(value):
    if value is None:
        raise ValueError("Omit look_id when no outfit is selected")
    return value


# Optional by absence only. Omission keeps the legacy request digest exact.
SelectedLook = Annotated[LookId | None, BeforeValidator(_supplied_look), Field(exclude_if=lambda v: v is None)]

ReasoningEffort = Literal["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ByokSessionRequest(StrictModel):
    provider: str = Field(min_length=1, max_length=24)
    api_key: str = Field(min_length=8, max_length=4096)
    # Required iff provider == "relay" (a user-entered third-party transit
    # station); must be empty for every official vendor. The server validates
    # and normalises it (relay_url.normalise_relay_base_url) and seals the
    # result into the credential — it is never echoed back verbatim.
    base_url: str = Field(default="", max_length=255)
    turnstile_token: str = Field(default="", max_length=4096)
    accepted_transit_notice: bool
    accepted_cost_notice: bool
    accepted_local_history_notice: bool
    retention: Literal["tab", "2h", "24h", "3d", "7d", "30d"] = "tab"
    retention_notice_version: str = Field(default="", max_length=64)
    accepted_retention_notice: StrictBool = False
    # Where a signed-in visitor asked to keep the key. "account" needs the hosting agreement.
    store: Literal["browser", "account"] = "browser"
    purpose: Literal["chat", "voice"] = "chat"
    accepted_key_hosting: str = Field(default="", max_length=32)

    @model_validator(mode="after")
    def validate_relay_base_url(self) -> "ByokSessionRequest":
        if self.provider.strip().casefold() == "relay":
            if not self.base_url.strip():
                raise ValueError("base_url is required for the relay provider")
        elif self.base_url.strip():
            raise ValueError("base_url is only allowed for the relay provider")
        return self


class ModelDiscoveryRequest(StrictModel):
    provider: str = Field(min_length=1, max_length=24)
    credential: str = Field(min_length=20, max_length=8192)
    request_id: UUID


class ContentBlock(StrictModel):
    """A renderable public message block.

    Stickers deliberately carry an opaque manifest id rather than a client
    supplied URL or filename.  The server resolves the id against the signed
    media release before it is rendered or passed to a model.
    """

    type: Literal["message", "speech", "action", "sticker"]
    text: str = Field(default="", max_length=2000)
    asset_id: str = Field(default="", max_length=64)
    caption: str = Field(default="", max_length=120)

    @model_validator(mode="after")
    def validate_shape(self) -> "ContentBlock":
        if self.type == "sticker":
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{5,63}", self.asset_id or ""):
                raise ValueError("sticker asset_id is invalid")
            self.text = ""
            return self
        if not self.text.strip():
            raise ValueError("text is required for non-sticker blocks")
        self.asset_id = ""
        self.caption = ""
        return self


def _normalize_blocks(
    communication_channel: Literal["text", "in_person"],
    blocks: list[ContentBlock],
    fallback_text: str,
) -> tuple[list[ContentBlock], str]:
    if not blocks:
        if not fallback_text.strip():
            raise ValueError("message or content_blocks is required")
        default_type = "message" if communication_channel == "text" else "speech"
        blocks = [ContentBlock(type=default_type, text=fallback_text)]
    allowed = {"message", "sticker"} if communication_channel == "text" else {"speech", "action"}
    if any(block.type not in allowed for block in blocks):
        raise ValueError("content block type does not match communication_channel")
    if sum(1 for block in blocks if block.type == "sticker") > 1:
        raise ValueError("a message may contain at most one sticker")
    sticker_indexes = [index for index, block in enumerate(blocks) if block.type == "sticker"]
    if sticker_indexes and sticker_indexes[-1] != len(blocks) - 1:
        raise ValueError("sticker must follow the message text")
    rendered = "\n".join(block.text.strip() for block in blocks if block.text.strip()).strip()
    if not rendered and not any(block.type == "sticker" for block in blocks):
        raise ValueError("content_blocks must contain text")
    if len(rendered) > 2000:
        raise ValueError("content_blocks may contain at most 2000 characters")
    return blocks, rendered


class HistoryTurn(StrictModel):
    role: Literal["user", "assistant"]
    origin: Literal["letter", "proactive_reminder", "presence_arrival", "encounter", "activity"] | None = Field(
        default=None, exclude_if=lambda value: value is None)
    content: str = Field(default="", max_length=2000)
    communication_channel: Literal["text", "in_person"] = "text"
    content_blocks: list[ContentBlock] = Field(default_factory=list, max_length=8)
    created_at: str = Field(default="", max_length=64)
    # Omit absent metadata so pre-upgrade replay hashes remain stable.
    expression_state: str | None = Field(default=None, max_length=32, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def normalize_content(self) -> "HistoryTurn":
        if self.origin and (self.role != "assistant" or
                (self.origin in {"letter", "proactive_reminder"}) != (self.communication_channel == "text")):
            raise ValueError("invalid history origin")
        if self.expression_state is not None:
            from .public_media import EXPRESSION_STATES
            if (self.role != "assistant" or self.communication_channel != "in_person"
                    or self.expression_state not in EXPRESSION_STATES):
                raise ValueError("invalid face-to-face expression")
        blocks, rendered = _normalize_blocks(
            self.communication_channel,
            self.content_blocks,
            self.content,
        )
        self.content_blocks = blocks
        self.content = rendered
        return self


class ChatRequest(StrictModel):
    request_id: UUID
    provider: str = Field(min_length=1, max_length=24)
    credential: str = Field(min_length=20, max_length=8192)
    model: str = Field(min_length=1, max_length=200)
    reasoning_effort: ReasoningEffort | None = None
    character_id: str = Field(min_length=12, max_length=32)
    message: str = Field(default="", max_length=2000)
    communication_channel: Literal["text", "in_person"] = "text"
    content_blocks: list[ContentBlock] = Field(default_factory=list, max_length=8)
    recent_history: list[HistoryTurn] = Field(default_factory=list, max_length=24)
    history_summary: str = Field(default="", max_length=6000)
    state_package: str = Field(default="", max_length=32768)
    movement_location_id: str = Field(
        default="",
        max_length=64,
        pattern=r"^$|^[a-z][a-z0-9_]{1,63}$",
    )
    continuity_decision: Literal["", "continue_previous", "start_today"] = ""
    local_day_key: str = Field(default="", max_length=32)
    # The visitor asked her for a voice message. Only the words to be spoken come back; the page reads them out.
    reply_as: Literal["", "voice"] = ""

    @field_validator("recent_history")
    @classmethod
    def bounded_twelve_rounds(cls, value: list[HistoryTurn]) -> list[HistoryTurn]:
        if len(value) > 24:
            raise ValueError("recent_history may contain at most 12 rounds")
        return value

    @model_validator(mode="after")
    def normalize_message(self) -> "ChatRequest":
        blocks, rendered = _normalize_blocks(
            self.communication_channel,
            self.content_blocks,
            self.message,
        )
        self.content_blocks = blocks
        self.message = rendered
        return self


class SummarizeRequest(StrictModel):
    request_id: UUID
    provider: str = Field(min_length=1, max_length=24)
    credential: str = Field(min_length=20, max_length=8192)
    model: str = Field(min_length=1, max_length=200)
    reasoning_effort: ReasoningEffort | None = None
    character_id: str = Field(min_length=12, max_length=32)
    turns: list[HistoryTurn] = Field(min_length=2, max_length=24)
    previous_summary: str = Field(default="", max_length=6000)


class FeedbackRequest(StrictModel):
    request_id: UUID
    chat_request_id: UUID | None = None
    body: str = Field(min_length=1, max_length=1000)
    turnstile_token: str = Field(default="", max_length=4096)
    qq: str = Field(default="", max_length=12, pattern=r"^$|^[0-9]{5,12}$")
    character_id: str = Field(default="", max_length=32)
    provider: str = Field(default="", max_length=24)
    model: str = Field(default="", max_length=200)
    user_message: str = Field(default="", max_length=2000)
    assistant_answer: str = Field(default="", max_length=1200)
    user_content_blocks: list[ContentBlock] = Field(default_factory=list, max_length=8)
    assistant_content_blocks: list[ContentBlock] = Field(default_factory=list, max_length=8)
    request_stage: str = Field(default="", max_length=80)
    error_code: str = Field(default="", max_length=80)
    error_stage: str = Field(default="", max_length=40)
    degraded_services: list[str] = Field(default_factory=list, max_length=8)
    ui_surface: str = Field(default="immersive-web", max_length=80)
    include_conversation_context: bool = True

    @model_validator(mode="after")
    def bound_feedback_blocks(self) -> "FeedbackRequest":
        if not self.include_conversation_context:
            self.chat_request_id = None
            self.character_id = ""
            self.provider = ""
            self.model = ""
            self.user_message = ""
            self.assistant_answer = ""
            self.user_content_blocks = []
            self.assistant_content_blocks = []
            self.request_stage = ""
            self.error_code = ""
            self.error_stage = ""
            self.degraded_services = []
        user_length = sum(len(block.text) for block in self.user_content_blocks)
        assistant_length = sum(len(block.text) for block in self.assistant_content_blocks)
        if user_length > 2000:
            raise ValueError("user_content_blocks may contain at most 2000 characters")
        if assistant_length > 1200:
            raise ValueError("assistant_content_blocks may contain at most 1200 characters")
        return self


class PresenceResolveRequest(StrictModel):
    request_id: UUID
    character_id: str = Field(min_length=12, max_length=32)
    state_package: str = Field(default="", max_length=32768)


class PresenceTransitionRequest(StrictModel):
    request_id: UUID
    character_id: str = Field(min_length=12, max_length=32)
    target_channel: Literal["text", "in_person"]
    action: Literal["join_character", "open_communicator"]
    state_package: str = Field(default="", max_length=32768)

    @model_validator(mode="after")
    def validate_action(self) -> "PresenceTransitionRequest":
        expected = "join_character" if self.target_channel == "in_person" else "open_communicator"
        if self.action != expected:
            raise ValueError("presence action does not match target channel")
        return self


class PresenceArrivalRequest(StrictModel):
    arrival_id: UUID
    provider: str = Field(min_length=1, max_length=24)
    credential: str = Field(min_length=20, max_length=8192)
    model: str = Field(min_length=1, max_length=200)
    reasoning_effort: ReasoningEffort | None = None
    character_id: str = Field(min_length=12, max_length=32)
    recent_history: list[HistoryTurn] = Field(default_factory=list, max_length=24)
    history_summary: str = Field(default="", max_length=6000)
    state_package: str = Field(default="", max_length=32768)

    @field_validator("recent_history")
    @classmethod
    def bounded_twelve_rounds(cls, value: list[HistoryTurn]) -> list[HistoryTurn]:
        if len(value) > 24:
            raise ValueError("recent_history may contain at most 12 rounds")
        return value


class PresenceArrivalV2Request(PresenceArrivalRequest):
    """A paid reaction to one signed, already completed model-free join."""

    protocol: Literal["public-presence-arrival-v2"] = "public-presence-arrival-v2"
    look_id: SelectedLook = None
    # Recovery does not need a live BYOK envelope. New generation still opens
    # and validates it before admission; credentials are never business hashes.
    credential: str = Field(default="", max_length=8192)
    arrival_ticket: str = Field(min_length=1, max_length=2048)
    # Absent in existing snapshots. Only a verified join can request the
    # improvised opening, with the same admission, ticket and one-call budget.
    arrival_mode: Literal["encounter"] | None = Field(default=None, exclude_if=lambda value: value is None)
    segment_id: UUID
    session_context_package: str = Field(min_length=1, max_length=8192)


class PresenceState(StrictModel):
    character_id: str = Field(min_length=12, max_length=32)
    character_name: str = Field(min_length=1, max_length=80)
    location: str = Field(min_length=1, max_length=120)
    activity: str = Field(min_length=1, max_length=240)
    state_scope: Literal[
        "session_simulation",
        "conversation_confirmed",
        "shared_daily",
        "subject_daily",
    ] = "session_simulation"


class PendingRendezvous(StrictModel):
    """A character who accepted a text invitation and is waiting to meet."""

    rendezvous_id: str = Field(min_length=8, max_length=160)
    character_id: str = Field(min_length=12, max_length=32)
    location_id: str = Field(min_length=1, max_length=64)
    location_name: str = Field(min_length=1, max_length=120)
    activity_id: str = Field(min_length=1, max_length=64)
    waiting_activity: str = Field(min_length=1, max_length=240)
    joined_activity: str = Field(min_length=1, max_length=240)
    created_at: str = Field(default="", max_length=64)
    schedule_date: str = Field(default="", max_length=16)


class StateEvent(StrictModel):
    event_id: str = Field(min_length=8, max_length=160)
    event_type: Literal[
        "presence_transition",
        "arrival",
        "communication",
        "joint_movement",
        "rendezvous_waiting",
    ]
    character_id: str = Field(min_length=12, max_length=32)
    communication_channel: Literal["text", "in_person"]
    location: str | None = Field(default=None, max_length=120)
    arrival_decision: Literal["noticed", "unnoticed"] | None = None
    location_id: str | None = Field(default=None, max_length=64)
    activity_id: str | None = Field(default=None, max_length=64)
    target_character_id: str | None = Field(default=None, min_length=12, max_length=32)


class StateUpdateProposal(StrictModel):
    """Model-produced state intent; validated before it can touch a package."""

    type: Literal["joint_move"]
    location_id: str = Field(min_length=1, max_length=64)
    activity_id: str = Field(min_length=1, max_length=64)
    commit: Literal["now"] = "now"


class StatePayload(StrictModel):
    schema_version: Literal["public-state-2"] = "public-state-2"
    data_version: str
    revision: int = Field(default=0, ge=0)
    analyst_location: str | None = Field(default=None, max_length=120)
    presence: dict[str, PresenceState] = Field(default_factory=dict)
    relationships: dict[str, Any] = Field(default_factory=dict)
    pending_rendezvous: dict[str, PendingRendezvous] = Field(default_factory=dict)
    recent_events: list[StateEvent] = Field(default_factory=list, max_length=4)
    schedule_date: str = Field(default="", max_length=16)
    schedule_revision: int = Field(default=0, ge=0)
    generated_at: str = Field(default="", max_length=64)
    expires_at: str = Field(default="", max_length=64)
    subject_binding: str = Field(default="", max_length=64)
    state_key_id: str = Field(default="", max_length=32)

    @field_validator("pending_rendezvous")
    @classmethod
    def validate_pending_rendezvous(
        cls,
        value: dict[str, PendingRendezvous],
    ) -> dict[str, PendingRendezvous]:
        if len(value) > 22:
            raise ValueError("pending_rendezvous may contain at most 22 characters")
        if any(character_id != item.character_id for character_id, item in value.items()):
            raise ValueError("pending_rendezvous key must match character_id")
        return value


class SessionMemory(StrictModel):
    """A bounded session observation; its source never becomes canon evidence."""

    memory_id: str = Field(min_length=8, max_length=80)
    kind: Literal["user_statement", "assistant_commitment", "shared_scene_event", "communicator_topic"]
    value: str = Field(min_length=1, max_length=160)
    source_request_id: UUID
    segment_id: UUID
    occurred_at: str = Field(default="", max_length=64)
    location_id: str = Field(default="", max_length=64)
    scene_epoch: int = Field(default=0, ge=0)
    source_message_ids: list[str] = Field(default_factory=list, max_length=2)


class SceneInvitation(StrictModel):
    invitation_id: str = Field(min_length=8, max_length=160)
    location_id: str = Field(min_length=1, max_length=64)
    activity_id: str = Field(min_length=1, max_length=64)
    status: Literal["proposed", "accepted", "declined", "deferred", "clarify"] = "proposed"
    time_scope: Literal["now", "future"] = "now"


class SceneOverlay(StrictModel):
    """Only a verified conversation scene can outlive the daily schedule."""

    scene_id: str = Field(min_length=8, max_length=80)
    scene_epoch: int = Field(default=0, ge=0)
    world_revision: int = Field(default=0, ge=0)
    schedule_date: str = Field(default="", max_length=16)
    communication_channel: Literal["text", "in_person"] = "text"
    analyst_location: str | None = Field(default=None, max_length=120)
    character_location: str | None = Field(default=None, max_length=120)
    character_activity: str = Field(default="", max_length=240)
    location_id: str = Field(default="", max_length=64)
    activity_id: str = Field(default="", max_length=64)
    source_event_id: str = Field(default="", max_length=160)
    pending_rendezvous: PendingRendezvous | None = None


class SessionContext(StrictModel):
    schema_version: Literal["public-session-context-1"] = "public-session-context-1"
    subject_binding: str = Field(min_length=1, max_length=64)
    character_id: str = Field(min_length=12, max_length=32)
    segment_id: UUID
    revision: int = Field(default=0, ge=0)
    scene_epoch: int = Field(default=0, ge=0)
    data_version: str = Field(min_length=1, max_length=160)
    catalog_version: str = Field(min_length=1, max_length=160)
    local_day_key: str = Field(default="", max_length=32)
    issued_at: str = Field(default="", max_length=64)
    state_key_id: str = Field(default="", max_length=32)
    scene_overlay: SceneOverlay | None = None
    memories: list[SessionMemory] = Field(default_factory=list, max_length=12)
    active_invitation: SceneInvitation | None = None

    @model_validator(mode="after")
    def validate_scopes(self) -> "SessionContext":
        if len({memory.memory_id for memory in self.memories}) != len(self.memories):
            raise ValueError("session memory ids must be unique")
        if self.scene_overlay and self.scene_overlay.scene_epoch != self.scene_epoch:
            raise ValueError("scene overlay epoch must match context")
        if (
            self.scene_overlay
            and self.scene_overlay.pending_rendezvous
            and self.scene_overlay.pending_rendezvous.character_id != self.character_id
        ):
            raise ValueError("scene rendezvous belongs to another character")
        return self


class SessionMemoryCandidate(StrictModel):
    memory: SessionMemory
    proof: str = Field(default="", max_length=1536)


class DialogueV2ChatRequest(StrictModel):
    """Coarse caps remain replay-compatible; fresh routes check total UTF-8 context bytes."""

    protocol: Literal["public-dialogue-v2"] = "public-dialogue-v2"
    chat: ChatRequest
    look_id: SelectedLook = None
    session_context_package: str = Field(default="", max_length=8192)
    segment_id: UUID
    memory_candidates: list[SessionMemoryCandidate] = Field(default_factory=list, max_length=12)


class SceneActionRequest(StrictModel):
    """Use the same context budget as chat, without rewriting old recovery envelopes."""

    protocol: Literal["public-scene-action-v2"] = "public-scene-action-v2"
    request_id: UUID
    character_id: str = Field(min_length=12, max_length=32)
    action: Literal[
        "resolve", "join_character", "open_communicator", "join_rendezvous", "cancel_rendezvous"
    ]
    state_package: str = Field(default="", max_length=32768)
    session_context_package: str = Field(default="", max_length=8192)
    segment_id: UUID
    continuity_decision: Literal["", "continue_previous", "start_today"] = ""
    local_day_key: str = Field(default="", max_length=32)
    rendezvous_id: str = Field(default="", max_length=160)
    memory_candidates: list[SessionMemoryCandidate] = Field(default_factory=list, max_length=12)


class VoiceSurveySubmit(StrictModel):
    """Every answer is an enumeration except the short optional comment."""

    survey_version: Literal["voice-survey-1"]
    use_voice: Literal["often", "sometimes", "never"]
    use_scenes: list[Literal["direct", "group", "party"]] = Field(default_factory=list, max_length=3)
    pass_through_acceptance: int = Field(strict=True, ge=1, le=5)
    payment_method: Literal["site_topup", "own_key", "free_only"]
    monthly_budget: Literal["0", "1_5", "6_20", "21_50", "over_50"]
    priorities: list[Literal["price", "likeness", "latency", "privacy", "transparency"]] = Field(
        default_factory=list, max_length=5
    )
    characters: list[str] = Field(default_factory=list, max_length=22)
    hosted_interest: Literal["paid", "free_only", "own_key"]
    account_willingness: Literal["yes", "depends", "no"]
    account_methods: list[Literal["email", "phone", "qq", "wechat", "username"]] = Field(
        default_factory=list, max_length=5
    )
    account_concerns: list[Literal["privacy", "lockout", "real_name", "password", "none"]] = Field(
        default_factory=list, max_length=5
    )
    hosted_models: list[Literal["vendors", "thinking", "auto"]] = Field(default_factory=list, max_length=3)
    hosted_budget: Literal["0", "1_10", "11_30", "31_60", "over_60"]
    history_hosting: Literal["accept", "with_controls", "encrypted_only", "local_only"]
    sync_importance: int = Field(strict=True, ge=1, le=5)
    app_platforms: list[Literal["android", "ios", "windows", "mac", "web_only"]] = Field(
        default_factory=list, max_length=5
    )
    adult: Literal["", "yes", "no", "skip"] = ""
    comment: str = Field(default="", max_length=200)

    @field_validator("use_scenes", "priorities", "characters", "account_methods", "account_concerns", "hosted_models", "app_platforms")
    @classmethod
    def choices_are_distinct(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("a choice may be selected only once")
        return value


class ProactivePreferenceRequest(StrictModel):
    channel: Literal["single", "letter", "group"]
    enabled: bool = Field(strict=True)


class ProactiveConsentRequest(StrictModel):
    provider: str = Field(min_length=1, max_length=24)
    model: str = Field(min_length=1, max_length=200)
    reasoning_effort: ReasoningEffort | None = None
    credential: str = Field(min_length=20, max_length=8192)
    model_session_id: UUID
    # Version 2 describes reminders only, version 3 letters as well.
    notice_version: Literal["proactive-cost-2", "proactive-cost-3", "phone-local-cost-1"]
    accepted_cost_notice: bool = Field(strict=True)
    duration: Literal["tab", "2h", "24h", "3d", "7d", "30d"] = "tab"
    local_nonce: str | None = Field(default=None, min_length=1, max_length=1024, repr=False)

    @model_validator(mode="after")
    def check_cost_duration(self):
        if self.notice_version == "phone-local-cost-1":
            if self.duration == "tab" or not self.local_nonce:
                raise ValueError("A local phone letter requires a retained line")
        elif self.duration == "30d" or self.local_nonce is not None:
            raise ValueError("Ordinary proactive consent lasts at most seven days")
        return self


class ProactiveMessageRequest(StrictModel):
    look_id: SelectedLook = None
    request_id: UUID
    character_id: str = Field(min_length=12, max_length=32)
    rendezvous_id: str = Field(min_length=8, max_length=160)
    segment_id: UUID
    state_package: str = Field(min_length=1, max_length=32768)
    session_context_package: str = Field(min_length=1, max_length=8192)
    provider: str = Field(min_length=1, max_length=24)
    model: str = Field(min_length=1, max_length=200)
    reasoning_effort: ReasoningEffort | None = None
    model_session_id: UUID
    notice_version: Literal["proactive-cost-2", "proactive-cost-3"]
    # Authentication can expire while the exact original business request is
    # recovered. Neither bearer token is part of that immutable body hash.
    credential: str = Field(default="", max_length=8192)
    consent_token: str = Field(default="", max_length=2048)


class LetterRequest(StrictModel):
    look_id: SelectedLook = None
    request_id: UUID
    character_id: str = Field(min_length=12, max_length=32)
    state_package: str = Field(min_length=1, max_length=32768)
    # The end of the last conversation with her, so the letter can pick it up.
    recent_history: list[HistoryTurn] = Field(default_factory=list, max_length=6)
    # The visitor's own clock: the page shows their sky, so she must not say good night at noon.
    local_hour: int | None = Field(default=None, ge=0, le=23, strict=True)
    provider: str = Field(min_length=1, max_length=24)
    model: str = Field(min_length=1, max_length=200)
    reasoning_effort: ReasoningEffort | None = None
    model_session_id: UUID
    notice_version: Literal["proactive-cost-3", "phone-local-cost-1"]
    credential: str = Field(default="", max_length=8192)
    consent_token: str = Field(default="", max_length=2048)
