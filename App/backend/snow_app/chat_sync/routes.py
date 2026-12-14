"""The signed-in visitor's own records. Every call names the account from the session, never from the request."""
from __future__ import annotations

import hashlib
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from pydantic import Field

from ..accounts.routes import AccountGate, problem, signed_in
from ..public_contracts import StrictModel
from .records import MAX_RECORDS, SyncError
from .store import SyncStore

PREFIX = "/public/v2/records"
PUSH_PATH = PREFIX + "/push"
_STATUS = {"sync_off": 409, "stream_cleared": 409, "block_conflict": 409, "account_closing": 403, "quota_exceeded": 413,
           "sync_full": 503, "sync_retry": 503, "block_damaged": 500, "record_space_changed": 409}


class PushRequest(StrictModel):
    block_id: str = Field(min_length=36, max_length=36)
    stream_id: str = Field(min_length=1, max_length=64)
    epoch: int = Field(ge=0, le=2**31 - 1)
    records: list[dict[str, Any]] = Field(min_length=1, max_length=MAX_RECORDS)


class StreamRequest(StrictModel):
    stream_id: str = Field(min_length=1, max_length=64)
    expected_epoch: int | None = Field(default=None, ge=0, le=2**31 - 1, strict=True)
    cursor: str = Field(default="", max_length=64)


class EmptyRequest(StrictModel):
    pass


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
            return {"records": {"enabled": True, "owner_tag": owner, **records.usage(account_id)}}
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
    async def disable(request: Request, payload: EmptyRequest) -> dict:
        """Deletes the server copy; the copy on each device stays."""
        session = record_session(request, confirmed=True)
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

    @app.post(PREFIX + "/clear")
    async def clear(request: Request, payload: StreamRequest) -> dict:
        session = record_session(request)
        await allowance(request, "records_clear", 120)
        epoch = await run(records.clear, session.account_id, payload.stream_id, payload.expected_epoch, payload.cursor)
        return {"stream_id": payload.stream_id, "epoch": epoch}
