"""Draw, try, keep and hear a voice. Every call carries the visitor's own Bailian credential and is billed there.

Voice names and keys are never logged. A voice is only touched when its name shows that this site made it for this
character, so nothing else in the visitor's account can be used or deleted through here.
"""
from __future__ import annotations

import asyncio
import logging
import secrets
import unicodedata
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import Field, StrictBool, StrictInt

from ..public_contracts import StrictModel
from ..voice_marks import verified_speech
from . import rounds
from .library import Character, Library, LibraryError
from .vendor import Bailian, VendorError, belongs, open_socket, prefix_of

PREFIX = "/public/v2/voices"
LOGGER = logging.getLogger("snow.voice_draw")
_UUID = r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$"
_VOICE = r"^[A-Za-z0-9_.-]{1,200}$"
_CHARACTER = r"^[0-9a-f]{12}$"
# How long a fresh clone is watched before the page takes over asking. Review usually ends within seconds.
WATCH_SECONDS = 8


class Keyed(StrictModel):
    credential: str = Field(min_length=20, max_length=8192)


class DrawRequest(Keyed):
    character_id: str = Field(pattern=_CHARACTER)
    round_id: str | None = Field(default=None, pattern=_UUID)
    # Clips already in the visitor's hand, so that the next draw tries another one while there is one.
    skip: list[str] = Field(default_factory=list, max_length=64)


class VoiceRequest(Keyed):
    character_id: str = Field(pattern=_CHARACTER)
    voice_id: str = Field(pattern=_VOICE)


class StateRequest(VoiceRequest):
    round_id: str | None = Field(default=None, pattern=_UUID)


class PreviewRequest(VoiceRequest):
    line: StrictInt = Field(default=0, ge=0, le=99)


class SpeakRequest(VoiceRequest):
    automatic: StrictBool = False
    manual_copy: StrictBool = False
    delivery_id: str = Field(default="", pattern=_UUID)
    reviewed_attempt: str = Field(default="", pattern=_UUID)
    request_id: str = Field(pattern=_UUID)
    utterance_index: StrictInt = Field(default=0, ge=0, le=21)
    text: str = Field(min_length=1, max_length=2000)
    proof: str = Field(pattern=r"^[0-9a-f]{40}$")
    style: Literal["neutral", "happy", "sad", "angry", "gentle", "serious"] = "neutral"


class Candidate(StrictModel):
    voice: str = Field(pattern=_VOICE)
    round_id: str | None = Field(default=None, pattern=_UUID)
    clip: str = Field(min_length=1, max_length=128)
    saved: StrictBool = False
    state: Literal["ready", "reviewing", "refused", "unknown"]
    at: StrictInt = Field(ge=0, le=2**53 - 1)


class Selection(StrictModel):
    kept: str = Field(default="", max_length=200)
    round_id: str | None = Field(default=None, pattern=_UUID)
    paused: bool = False
    pending: bool = False
    kept_clip: str = Field(default="", max_length=128)
    hand: list[Candidate] = Field(default_factory=list, max_length=12)


class CollectionChange(Keyed):
    action: Literal["link", "save", "remove"]
    character_id: str = Field(default="", max_length=12)
    revision: StrictInt = Field(default=0, ge=0, le=2**53 - 1)
    entry: Selection | None = None


class Choice(StrictModel):
    character_id: str = Field(pattern=_CHARACTER)
    voice_id: str = Field(pattern=_VOICE)
    previous: str = Field(default="", max_length=200)


class Adoption(Keyed):
    action: Literal["adopt"]
    revision: StrictInt = Field(ge=0, le=2**53 - 1)
    round_id: str = Field(pattern=_UUID)
    choices: list[Choice] = Field(min_length=1, max_length=22)


class DiscardRequest(Keyed):
    voice_ids: list[str] = Field(min_length=1, max_length=20)


def _problem(code: str, status: int) -> HTTPException:
    return HTTPException(status, detail={"code": code})


def _check_session(request: Request, *, required=False):
    session = getattr(request.state, "account", None)
    shown = request.headers.get("X-Snow-Record-Session")
    changed = (required or shown is not None) and (shown or "") != getattr(session, "session_id", "")
    if changed or (session and session.closing):
        raise _problem("voice_conflict", 409)


async def reserve_speech(request: Request, gate, payload: SpeakRequest, *, served: bool = False) -> None:
    session = getattr(request.state, "account", None)
    if not gate or not session:
        return
    if served:
        if payload.delivery_id:
            await gate.runtime.run(gate.accounts.finish_speech, session.account_id, payload)
        return
    previous = await gate.runtime.run(gate.accounts.reserve_speech, session.account_id, payload)
    if previous:
        raise HTTPException(409, detail={"code": "voice_receipt_unknown", "attempt": previous})


def voice_audio(data: bytes, words: str, *, private: bool = False) -> Response:
    # Both shelves currently send plain text to qwen-audio-3.1-tts-plus.
    # Bailian counts Han ideographs twice. The WAV is not a billing receipt.
    han = sum(
        c == "〇" or unicodedata.name(c, "").startswith(("CJK UNIFIED IDEOGRAPH-", "CJK COMPATIBILITY IDEOGRAPH-"))
        for c in words
    )
    return Response(data, media_type="audio/wav", headers={
        "Cache-Control": "private, no-store" if private else "no-store",
        "X-Snow-Voice-Characters": str(len(words)),
        "X-Snow-Voice-Estimated-Characters": str(len(words) + han),
    })


def install_voice_draw_routes(app: FastAPI, settings, library: Library, async_store, provider_http, open_credential) -> None:
    # Speech goes over a WebSocket. Looked up per call, so tests and the offline demo can stand in for Bailian.
    vendor = Bailian(provider_http, settings.voice_draw_base, library.model,
                     sockets=lambda url, headers: (getattr(app.state, "voice_sockets", None) or open_socket)(url, headers))

    @app.exception_handler(VendorError)
    async def vendor_error(request: Request, exc: VendorError):
        LOGGER.warning("voice_draw_%s", exc.code)
        return await app.exception_handlers[HTTPException](request, _problem(exc.code, exc.status))

    gate = app.state.account_gate

    async def key_of(request: Request, credential: str, selection=None) -> str:
        _check_session(request)
        if gate and credential.startswith("vkey1."):
            from ..accounts.routes import signed_in
            return await gate.runtime.run(gate.accounts.voice_key, signed_in(request).account_id,
                                          credential, selection=selection)
        claims = await open_credential(request, credential, "dashscope")
        return str(claims["api_key"])

    async def limit(request: Request, scope: str, hourly: int) -> None:
        await async_store.call("consume_limits", request.state.subject_hash, [(scope, "hour", hourly)])

    def character(identifier: str) -> Character:
        found = library.characters.get(identifier)
        if found is None:
            raise _problem("voice_unavailable", 404)
        return found

    def hers(found: Character, voice: str) -> str:
        if not belongs(voice, library.model, found.prefix):
            raise _problem("voice_not_yours", 403)
        return voice

    if gate:
        from ..accounts.routes import signed_in

        @app.get(PREFIX + "/collection")
        async def collection(request: Request):
            _check_session(request)
            account = signed_in(request).account_id
            return {"collection": await gate.runtime.run(rounds.collection, gate.accounts, account)}

        @app.post(PREFIX + "/collection")
        async def change(request: Request, payload: CollectionChange | Adoption):
            _check_session(request, required=payload.action == "adopt")
            account = signed_in(request).account_id
            if payload.action == "link":
                # Only an already hosted Bailian line can be linked. Never store its resolved secret.
                if not payload.credential.startswith("acct1."):
                    raise _problem("line_expired", 401)
                await gate.open_line(request, payload.credential, "dashscope")
                return {"collection": await gate.runtime.run(
                    gate.accounts.put_voice, account, linked_line=payload.credential.removeprefix("acct1."))}
            if payload.action == "remove":
                return {"collection": await gate.runtime.run(
                    gate.accounts.change_voice, account, payload.credential, payload.revision, payload.character_id, None)}
            entry = None
            if payload.action == "adopt":
                for choice in payload.choices:
                    found = character(choice.character_id)
                    hers(found, choice.voice_id)
                    if choice.previous:
                        hers(found, choice.previous)
            else:
                found = character(payload.character_id)
                if payload.entry is None:
                    raise _problem("voice_unavailable", 422)
                entry = payload.entry.model_dump(exclude_none=True)
                ids = [card["voice"] for card in entry["hand"]]
                if entry["kept"]:
                    ids.append(entry["kept"])
                if len(set(ids)) != len(ids):
                    raise _problem("voice_not_yours", 422)
                for voice in ids:
                    hers(found, voice)
                if entry["pending"]:
                    entry["paused"] = True
            return {"collection": await gate.runtime.run(
                rounds.update_collection, gate.accounts, account, request.state.subject_hash, payload, entry)}

    @app.post(PREFIX + "/draw")
    async def draw(request: Request, payload: DrawRequest) -> dict:
        """One clip, cloned in the visitor's account. Free at Alibaba; the try-out line is what costs."""
        found = character(payload.character_id)
        _check_session(request, required=bool(payload.round_id))
        if not payload.round_id:
            await limit(request, "voice_draw_hour", 30)
        key = await key_of(request, payload.credential)
        clip = secrets.choice([item for item in found.clips if item.clip_id not in payload.skip] or list(found.clips))
        try:
            data = await asyncio.to_thread(clip.read)
        except (LibraryError, OSError):
            LOGGER.warning("voice_draw_clip_unreadable")
            raise _problem("voice_unavailable", 503) from None
        if payload.round_id and not await async_store.run(
                rounds.reserve_draw, async_store.store, request.state.subject_hash, payload):
            raise _problem("voice_receipt_unknown", 409)
        voice = await vendor.clone(key, data, clip.media_type, found.prefix)
        state = "reviewing"
        for _ in range(WATCH_SECONDS):
            try:
                state = await vendor.state(key, voice)
            except VendorError:
                # Creation already succeeded. Keep its handle and let the UI poll; do not draw again.
                break
            if state != "reviewing":
                break
            await asyncio.sleep(1)
        if payload.round_id:
            await async_store.run(rounds.record_draw, async_store.store, request.state.subject_hash, payload, voice, state)
        return {"voice_id": voice, "clip": clip.clip_id, "state": state}

    @app.post(PREFIX + "/state")
    async def state(request: Request, payload: StateRequest) -> dict:
        await limit(request, "voice_state_hour", 600)
        voice = hers(character(payload.character_id), payload.voice_id)
        status = await vendor.state(await key_of(request, payload.credential), voice)
        if payload.round_id:
            await async_store.run(rounds.record_draw, async_store.store, request.state.subject_hash,
                                  payload, voice, status, poll=True)
        return {"state": status}

    @app.post(PREFIX + "/preview")
    async def preview(request: Request, payload: PreviewRequest) -> Response:
        """One of her written lines in the new voice. Billed to the visitor's account like any other line."""
        found = character(payload.character_id)
        voice = hers(found, payload.voice_id)
        await limit(request, "voice_preview_hour", 120)
        key = await key_of(request, payload.credential)
        words = found.lines[payload.line % len(found.lines)]
        return voice_audio(await vendor.speak(key, voice, words, found.tone("gentle")), words)

    @app.post(PREFIX + "/speak")
    async def speak(request: Request, payload: SpeakRequest) -> Response:
        """Only words the server marked as hers, for this visitor, are read out."""
        found = character(payload.character_id)
        voice = hers(found, payload.voice_id)
        if not await verified_speech(settings, async_store, request.state.subject_hash, payload):
            raise _problem("line_not_hers", 403)
        await limit(request, "voice_speak_hour", 600)
        key = await key_of(request, payload.credential, (payload.character_id, voice))
        await reserve_speech(request, gate, payload)
        data = await vendor.speak(key, voice, payload.text, found.tone(payload.style))
        await reserve_speech(request, gate, payload, served=True)
        return voice_audio(data, payload.text)

    @app.post(PREFIX + "/mine")
    async def mine(request: Request, payload: Keyed) -> dict:
        """What this site has made in the visitor's account, so that leftovers can be cleared."""
        await limit(request, "voice_state_hour", 600)
        by_prefix = {item.prefix: item.character_id for item in library.characters.values()}
        voices = await vendor.mine(await key_of(request, payload.credential))
        return {"voices": [{**item, "character_id": by_prefix.get(prefix_of(item["voice_id"], library.model), "")} for item in voices]}

    @app.post(PREFIX + "/discard")
    async def discard(request: Request, payload: DiscardRequest) -> dict:
        """Delete voices this site made. A voice of a character who has left the library can still be deleted."""
        await limit(request, "voice_discard_hour", 300)
        if not all(prefix_of(voice, library.model) and belongs(voice, library.model, prefix_of(voice, library.model))
                   for voice in payload.voice_ids):
            raise _problem("voice_not_yours", 403)
        key = await key_of(request, payload.credential)
        for voice in dict.fromkeys(payload.voice_ids):
            await vendor.delete(key, voice)
        return {"deleted": len(set(payload.voice_ids))}
