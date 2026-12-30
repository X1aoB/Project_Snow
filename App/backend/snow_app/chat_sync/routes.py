"""The signed-in visitor's own records. Every call names the account from the session, never from the request."""
from __future__ import annotations

import hashlib
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request
from pydantic import Field

from ..accounts.routes import AccountGate, problem, signed_in
from ..public_contracts import StrictModel
from .notifications import PAGE_LIMIT, NotificationWindow, valid_cursor
from .records import MAX_RECORDS, SyncError
from .store import SyncStore

PREFIX = "/public/v2/records"
PUSH_PATH = PREFIX + "/push"
_STATUS = {"session_expired": 401, "sync_off": 409, "stream_cleared": 409, "block_conflict": 409,
           "account_closing": 403, "quota_exceeded": 413, "sync_full": 503, "sync_retry": 503,
           "block_damaged": 500, "record_space_changed": 409}


class PushRequest(StrictModel):
    block_id: str = Field(min_length=36, max_length=36)
    stream_id: str = Field(min_length=1, max_length=64)
    epoch: int = Field(ge=0, le=2**31 - 1)
    records: list[dict[str, Any]] = Field(min_length=1, max_length=MAX_RECORDS)


class StreamRequest(StrictModel):
    stream_id: str = Field(min_length=1, max_length=64)
    expected_epoch: int | None = Field(default=None, ge=0, le=2**31 - 1, strict=True)
    cursor: str = Field(default="", max_length=64)


class BoundedThreadClear(StreamRequest):
    # Missing is the legacy contract. Explicit null must never select it.
    letter_through: int = Field(ge=0, le=2**53 - 1, strict=True)


class EmptyRequest(StrictModel):
    pass


class ChatOnlyDisable(StrictModel):
    scope: Literal["chat"]
    timeline: str = Field(pattern=r"^[0-9a-f]{12}$")


def install_record_routes(app: FastAPI, gate: AccountGate, records: SyncStore, async_store) -> None:
    run = gate.runtime.run

    def record_session(request: Request, *, confirmed: bool = False):
        # Another tab can replace the session cookie while a device is synchronising.
        # The header is a precondition, never an alternative to the signed-in cookie.
        session = signed_in(request, confirmed=confirmed)
        expected = request.headers.get("X-Snow-Record-Session")
        if expected is not None and expected != session.session_id:
            raise problem("record_session_changed", 409)
        return session

    @app.exception_handler(SyncError)
    async def sync_error(request: Request, exc: SyncError):
        return await app.exception_handlers[HTTPException](request, problem(exc.code, _STATUS.get(exc.code, 422)))

    def describe(account_id: str) -> dict:
        try:
            # Account IDs are random UUIDs. Use a scope-specific marker instead of a creation timestamp.
            owner = hashlib.sha256(f"project-snow-record-owner-1\x1f{account_id}".encode()).hexdigest()
            return {"records": {"enabled": True, "owner_tag": owner, "chat_only_disable": True,
                                "letter_clear_through": True, **records.usage(account_id)}}
        except SyncError:
            return {"records": {"enabled": False}}

    app.state.account_details.append(describe)

    async def allowance(request: Request, scope: str, hourly: int) -> None:
        await async_store.call("consume_limits", request.state.subject_hash, [(scope, "hour", hourly)])

    @app.post(PREFIX + "/enable")
    async def enable(request: Request, payload: EmptyRequest) -> dict:
        session = record_session(request)
        await run(records.enable, session.account_id)
        return await run(describe, session.account_id)

    @app.post(PREFIX + "/disable")
    async def disable(request: Request, payload: ChatOnlyDisable | EmptyRequest) -> dict:
        """Delete the confirmed cloud copy. Only the explicit chat scope preserves account mail."""
        session = record_session(request, confirmed=True)
        if isinstance(payload, ChatOnlyDisable):
            if not request.headers.get("X-Snow-Record-Session"):
                raise problem("record_session_changed", 409)
            await run(records.disable, session.account_id, chat_timeline=payload.timeline)
        else:
            await run(records.disable, session.account_id)
        return {"records": {"enabled": False}}

    @app.post(PUSH_PATH)
    async def push(request: Request, payload: PushRequest) -> dict:
        session = record_session(request)
        await allowance(request, "records_push", 1200)
        return await run(records.push, session.account_id, session.session_id, payload.block_id, payload.stream_id,
                         payload.epoch, payload.records)

    @app.get(PREFIX)
    async def pull(request: Request, cursor: str = "") -> dict:
        session = record_session(request)
        await allowance(request, "records_pull", 2400)
        return await run(records.pull, session.account_id, cursor[:64])

    @app.get(PREFIX + "/notifications")
    async def notifications(request: Request, cursor: str = "") -> dict:
        session = record_session(request)
        if request.headers.getlist("X-Snow-Record-Session") != [session.session_id]:
            raise problem("record_session_changed", 409)
        if session.closing:
            raise problem("account_closing", 403)
        if (len(request.scope["query_string"]) > 64
                or request.query_params.multi_items() != [("cursor", cursor)]
                or not valid_cursor(cursor) or request.headers.get("content-length", "0") != "0"
                or "transfer-encoding" in request.headers):
            raise problem("record_cursor_invalid", 422)
        window = NotificationWindow(cursor, session.session_id)
        for _ in range(PAGE_LIMIT):
            await allowance(request, "records_pull", 2400)
            reset, more = await run(window.read, records, session.account_id)
            if reset or not more:
                break
        items = [] if reset or more else await run(window.items, records.now_ms())
        head = await run(records.notification_head, session.account_id, session.session_id,
                         gate.accounts.now_ms())
        reset = reset or head.partition(".")[0] != cursor.partition(".")[0]
        more = not reset and (more or head != window.cursor or items is None)
        if reset or more:
            # Never acknowledge a partial read. Wait for a real foreground sync.
            return {"cursor": cursor, "reset": reset, "more": more, "items": []}
        return {"cursor": window.cursor, "reset": False, "more": False, "items": items}

    @app.post(PREFIX + "/clear")
    async def clear(request: Request, payload: BoundedThreadClear | StreamRequest) -> dict:
        session = record_session(request)
        through = None
        if isinstance(payload, BoundedThreadClear):
            if not request.headers.get("X-Snow-Record-Session"):
                raise problem("record_session_changed", 409)
            through = payload.letter_through
        await allowance(request, "records_clear", 120)
        epoch = await run(records.clear, session.account_id, payload.stream_id, payload.expected_epoch,
                          payload.cursor, letter_through=through)
        return {"stream_id": payload.stream_id, "epoch": epoch}
