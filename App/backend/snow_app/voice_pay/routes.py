"""A signed-in visitor's prepaid voice credit. No payment channel exists yet, so only a loopback preview can pay."""
from __future__ import annotations

import secrets

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import Field, StrictInt
from sqlalchemy.exc import SQLAlchemyError

from ..accounts.routes import DOCUMENTS, AccountGate, EmptyRequest, check_documents, local_preview, problem, signed_in
from ..public_contracts import StrictModel
from ..public_store import PublicStoreUnavailable
from ..voice_v1.security import VoiceError
from .desk import SpeechDesk, Wish
from .finance import Finance
from .ledger import AccountOwner, Ledger
from .office import install_office_routes
from .payments import FakePayments
from .pricing import MICRO, LedgerError

PREFIX = "/public/v2/credit"
SPEECH_PATH = "/public/v2/voice/speak"
PAGE = 50
_INVALID = {"below_minimum_topup", "above_maximum_topup", "invalid_amount", "invalid_reference"}


class OrderRequest(StrictModel):
    order_id: str = Field(pattern=r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")


class TopUpRequest(OrderRequest):
    yuan: StrictInt = Field(ge=1, le=1_000_000)
    accepted: dict[str, str] = Field(default_factory=dict, max_length=4)


class SpeakRequest(StrictModel):
    character_id: str = Field(pattern=r"^[0-9a-f]{12}$")
    request_id: str = Field(pattern=r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
    utterance_index: StrictInt = Field(default=0, ge=0, le=21)
    text: str = Field(min_length=1, max_length=2000)
    proof: str = Field(pattern=r"^[0-9a-f]{40}$")
    take: StrictInt = Field(default=0, ge=0, le=99)


def install_credit_routes(app: FastAPI, settings, gate: AccountGate, async_store, *, client_ip) -> Finance:
    ledger = Ledger(gate.runtime.engine, clock=gate.accounts.now)
    finance, policy = Finance(ledger), ledger.policy
    payments = FakePayments(ledger, secrets.token_bytes(32)) if settings.allow_insecure_dev else None

    @app.exception_handler(LedgerError)
    async def ledger_error(request: Request, exc: LedgerError):
        code = str(exc)
        return await app.exception_handlers[HTTPException](request, problem(code, 422 if code in _INVALID else 409))

    async def run(function, *args, **kwargs):
        try:
            return await gate.runtime.run(function, *args, **kwargs)
        except SQLAlchemyError as exc:
            raise PublicStoreUnavailable("credit database operation failed") from exc

    def view(owner: AccountOwner) -> dict:
        try:
            balance = ledger.balance(owner)
            spent, refunds = ledger.spent_today(owner), finance.refunds_of(owner)
        except LedgerError:  # no wallet before the first top-up
            balance, spent, refunds = {"available_micro": 0, "held_micro": 0, "charged_micro": 0}, 0, []
        tariff = policy.current_tariff(ledger._now()[:10])
        return {**balance, "spent_today_micro": spent, "daily_limit_micro": policy.payer_daily_micro,
                "rate_micro_per_10000": tariff.rate_micro_per_10000, "rate_since": tariff.effective_date,
                "choices_yuan": policy.topup_choices_yuan, "minimum_yuan": policy.minimum_topup_micro // MICRO,
                "maximum_yuan": policy.maximum_topup_micro // MICRO, "refunds": refunds}

    app.state.account_details.append(lambda account_id: {"credit": view(AccountOwner(account_id))})
    app.state.before_account_close.append(finance.may_close)
    app.state.before_account_purge.append(finance.before_purge)

    def owner_of(request: Request, **needed) -> AccountOwner:
        return AccountOwner(signed_in(request, **needed).account_id, request.state.subject_hash)

    async def limit(request: Request, scope: str, hourly: int) -> None:
        await async_store.call("consume_limits", request.state.subject_hash, [(scope, "hour", hourly)])

    def channel(request: Request) -> FakePayments:
        if payments is None or not local_preview(settings, client_ip(request)):
            raise problem("payment_unavailable", 503)
        return payments

    @app.get(PREFIX)
    async def credit(request: Request, before: int = 2**63 - 1) -> dict:
        """The balance and one page of what changed it, newest first."""
        owner = owner_of(request)
        shown = await run(view, owner)
        try:
            rows = await run(ledger.details, owner, before=max(0, min(before, 2**63 - 1)), limit=PAGE)
        except LedgerError:
            rows = []
        return {"credit": shown, "entries": rows, "next": rows[-1]["seq"] if len(rows) == PAGE else None}

    @app.post(PREFIX + "/topup")
    async def topup(request: Request, payload: TopUpRequest) -> dict:
        owner = owner_of(request)
        channel(request)
        if request.state.account.closing:
            raise problem("account_closing", 403)
        consents = await run(gate.accounts.consents, owner.account_id)
        if DOCUMENTS["voice_credit"] not in consents["voice_credit"]:
            await run(gate.accounts.accept, owner.account_id, check_documents(payload.accepted, ("voice_credit",)))
        await limit(request, "credit_topup", 20)
        await run(ledger.open_account_wallet, owner)
        return {"order": await run(ledger.order, owner, payload.yuan * MICRO, payload.order_id, channel="fake")}

    @app.post(PREFIX + "/preview-pay")
    async def preview_pay(request: Request, payload: OrderRequest) -> dict:
        owner = owner_of(request)
        await run(channel(request).pay, owner, payload.order_id)
        return {"credit": await run(view, owner)}

    @app.post(PREFIX + "/refund")
    async def refund(request: Request, payload: EmptyRequest) -> dict:
        owner = owner_of(request, confirmed=True)
        await limit(request, "credit_refund", 10)
        await run(finance.request_refund, owner)
        return {"credit": await run(view, owner)}

    install_office_routes(app, finance, run)

    desk = app.state.speech = SpeechDesk(settings, ledger, run)
    if settings.voice_registry and settings.voice_secret:
        from ..voice_v1.registry import load_registry
        from .providers import BailianProvider

        desk.open(load_registry(settings.voice_registry),
                  BailianProvider(registry_path=settings.voice_registry, secret_path=settings.voice_secret))

    @app.exception_handler(VoiceError)
    async def voice_error(request: Request, exc: VoiceError):
        return await app.exception_handlers[HTTPException](request, problem(exc.code, exc.status))

    @app.post(SPEECH_PATH)
    async def speak(request: Request, payload: SpeakRequest) -> Response:
        owner = owner_of(request)
        if desk.private_loopback and not local_preview(settings, client_ip(request)):
            raise VoiceError("voice_unavailable", 404)
        await limit(request, "voice_line", 300)
        audio = await desk.speak(owner, Wish(**payload.model_dump()))
        return Response(audio, media_type="audio/wav", headers={"Cache-Control": "no-store",
                                                                 "X-Snow-Voice-Characters": str(len(payload.text))})

    return finance
