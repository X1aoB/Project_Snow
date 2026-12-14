"""The owner's office: refunds, unclear speech, transfers and books.

Only the one admin account gets an answer, and only shortly after proving who is there. For everybody else these
paths do not exist. No row here names a person.
"""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi import Path as PathValue
from pydantic import Field, StrictInt
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..accounts.routes import problem
from ..accounts.store import Session
from ..public_contracts import StrictModel
from .finance import Finance
from .ledger import SITE_DAY
from .pricing import LedgerError

PREFIX = "/public/v2/office"
_PLAIN = r"^[^\x00-\x1f\x7f]*$"
_UUID = r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$"


class RefundDecision(StrictModel):
    outcome: Literal["paid_back", "declined"]
    channel_reference: str = Field(default="", max_length=120, pattern=_PLAIN)
    note: str = Field(default="", max_length=400, pattern=_PLAIN)


class Statement(StrictModel):
    wallet: str = Field(pattern=r"^[0-9a-f]{32}$")
    request_id: str = Field(pattern=_UUID)
    billed_characters: StrictInt = Field(ge=0, le=20_000)
    evidence: str = Field(min_length=8, max_length=4000)


class Transfer(StrictModel):
    transfer_id: str = Field(pattern=_UUID)
    kind: Literal["payout", "float", "provider"]
    # Fen, so that no amount passes through a floating point number. Negative corrects an earlier row.
    fen: StrictInt = Field(ge=-100_000_000, le=100_000_000)
    day: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    reference: str = Field(min_length=1, max_length=120, pattern=_PLAIN)
    note: str = Field(default="", max_length=400, pattern=_PLAIN)


def the_admin(request: Request) -> Session:
    session = getattr(request.state, "account", None)
    if session is None or not session.admin:
        # Word for word what an address that does not exist answers.
        raise StarletteHTTPException(404 if request.method in {"GET", "HEAD"} else 405)
    if not session.recently_confirmed:
        raise problem("confirmation_required", 403)
    return session


Admin = Annotated[Session, Depends(the_admin)]


def install_office_routes(app: FastAPI, finance: Finance, run) -> None:
    office = APIRouter(prefix=PREFIX, dependencies=[Depends(the_admin)])

    def overview() -> dict:
        today = datetime.fromisoformat(finance.ledger._now()).astimezone(SITE_DAY).date().isoformat()
        result = {"today": finance.totals(today), "cash": finance.cash(), "refunds": finance.open_refunds(),
                  "unresolved": finance.unresolved(), "transfers": finance.transfers(), "days": [], "problem": None}
        try:
            finance.check()
            result["days"] = finance.closed_days()[-31:]
        except LedgerError as exc:
            result["problem"] = str(exc)
        return result

    @office.get("")
    async def show() -> dict:
        return await run(overview)

    @office.post("/refunds/{request_id}")
    async def decide(admin: Admin, request_id: Annotated[str, PathValue(pattern=r"^refund-[0-9a-f]{32}$")],
                     payload: RefundDecision) -> dict:
        await run(finance.decide, request_id, approve=payload.outcome == "paid_back", operator=admin.account_id,
                  channel_reference=payload.channel_reference, note=payload.note)
        return await run(overview)

    @office.post("/statements")
    async def resolve(payload: Statement) -> dict:
        await run(finance.resolve, payload.wallet, payload.request_id, billed_characters=payload.billed_characters,
                  evidence=payload.evidence)
        return await run(overview)

    @office.post("/transfers")
    async def transfer(admin: Admin, payload: Transfer) -> dict:
        await run(finance.record_transfer, operator=admin.account_id, **payload.model_dump())
        return await run(overview)

    @office.get("/{month}.csv")
    async def export(month: Annotated[str, PathValue(pattern=r"^\d{4}-\d{2}$")]) -> Response:
        # The mark lets spreadsheet software recognise the Chinese headings.
        return Response("﻿" + await run(finance.month_csv, month), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="voice-{month}.csv"'})

    app.include_router(office)
