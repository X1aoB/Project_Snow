"""Shared, no-retry foreground and hosted executor. Network work never holds a DB lock."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from functools import partial

from fastapi import HTTPException, Request

from ..accounts.hosted_letters import require_session
from ..accounts.keys import KeyRingError
from ..accounts.routes import problem
from ..accounts.store import AccountError
from ..openai_completion import CompletionRequest
from ..public_providers import ProviderRequestError, provider_spec, simple_completion
from ..public_security import PublicSecurityError, subject_hash
from ..public_store import PublicStoreUnavailable
from ..public_subscription import PROVIDER as SUBSCRIPTION
from ..public_subscription import SubscriptionError
from . import PREFIX, receipts, topics
from . import auto_grants as grants
from . import auto_queue as queue
from . import contracts as api
from .store import Feed, transact

PATH = PREFIX + "/auto"
_INVALID = (AccountError, PublicSecurityError, ProviderRequestError, KeyRingError)
_RETIRED = {"provider_credential_rejected", "provider_model_unavailable", "provider_not_enabled",
            "subscription_not_connected", "subscription_login_required", "subscription_model_unavailable",
            "subscription_connector_stopped", "credential_invalid", "credential_revoked"}


@dataclass(frozen=True, repr=False)
class Credential:
    spec: object
    key: str
    effort: str | None
    expires_ms: int


async def _generate(service, job, payload, credential, prompts):
    rejection = None

    async def observe(response):
        nonlocal rejection
        # Some compatible adapters expose only a generic failure to their
        # callers. Preserve the bounded, allowlisted refusal category in memory.
        if 400 <= response.status_code < 500:
            rejection = CompletionRequest.classify(response, 1, relay=credential.spec.kind == "relay")

    try:
        async with asyncio.timeout(125):
            content, raw = await simple_completion(
                credential.spec, credential.key, payload.model,
                system_prompt=prompts[0], user_prompt=prompts[1], max_tokens=450, timeout=120,
                client=service.http, reasoning_effort=credential.effort, max_provider_http_calls=1,
                on_provider_response=observe,
            )
    except ProviderRequestError as exc:
        failure = exc.failure or rejection
        status = failure.http_status if failure else exc.status_code
        code = failure.public_code if failure else exc.code
        subscription = isinstance(exc, SubscriptionError)
        sent = not subscription or exc.submitted
        unknown = sent and (subscription or status == 408 or not 400 <= status < 500)
        error = "heim_result_unknown" if unknown else "heim_provider_rejected"
        if code == queue.QUOTA or status == 402:
            error = queue.QUOTA
        elif code in _RETIRED or status in (401, 403):
            error = "line_expired"
        return receipts.Outcome("uncertain" if unknown else "failed",
                                receipts.cost(payload, exc.counts, int(sent)), error)
    except Exception:
        return receipts.Outcome("uncertain", receipts.cost(payload, calls=1), "heim_result_unknown")
    usage = receipts.cost(payload, raw, 1)
    try:
        prose = topics.parse(service.chat, content, job.task, **job.context)
        item = api.Contribution(text=prose)
    except Exception:
        return receipts.Outcome("failed", usage, "heim_output_rejected")
    return receipts.Outcome("completed", usage, contribution=item)


class Automation(queue.Queue):
    def __init__(self, settings, accounts, store, service, run):
        super().__init__(settings, accounts, store, service)
        self.run = run

    async def transaction(self, session, action, *args):
        return await self.run(transact, self.accounts, session, action, *args)

    async def state(self, session, **options):
        return await self.transaction(session, partial(self.status, **options))

    def _finish(self, session, job, result):
        with self.accounts._begin() as db:
            try:
                require_session(db, self.accounts, session)
                active = True
            except HTTPException:
                # A logout during HTTP stops publication, not cost reconciliation.
                active = False
            self.complete(Feed(db, self.accounts, session), job, result, active)

    async def execute(self, session, job, payload, open_line):
        try:
            self.service.chat.ensure_character_available(job.task["character_id"])
            prompts = await topics.prepare(
                self.service, subject_hash(session.subject_id), job.task,
                offset=job.grant["offset"], city=job.grant["city"],
                weather_enabled=self.settings.weather_v1, account_id=session.account_id, **job.context,
            )
        except (KeyError, TypeError, ValueError, OSError, RuntimeError):
            # A missing persona/scene is an unsuccessful local preparation,
            # never a reason to send a weaker prompt or keep retrying it.
            await self.transaction(session, self.preparation_failed, job)
            return False
        # Re-open after the wait for the chat gate, daily scene and weather.
        # The final transaction checks grant, clock, target, login, budget and ID.
        try:
            credential = await open_line()
        except _INVALID as exc:
            if getattr(exc, "code", "") == "subscription_busy":
                raise
            await self.transaction(session, self.retire, job)
            return False
        if not await self.transaction(session, self.reserve, job, payload):
            return False
        result = await _generate(self.service, job, payload, credential, prompts)
        try:
            await self.run(self._finish, session, job, result)
        except PublicStoreUnavailable:
            # Even an unacknowledged commit may be durable. Recovery is read-only.
            pass
        return True

    async def tick(self, request, session, payload, open_line, acquire, release):
        job, changed = await self.transaction(session, self.select, payload)
        receipt = None
        if job:
            subject, operation = request.state.subject_hash, "heim-auto:" + job.uid
            request.state.public_request_id = job.uid
            if await acquire(subject, operation):
                gate = self.service.chat.gate
                try:
                    await gate.acquire()
                    try:
                        charged = await self.execute(session, job, payload, open_line)
                    finally:
                        gate.release()
                finally:
                    await release(subject, operation)
                if charged:
                    receipt = await self.transaction(session, receipts.lookup,
                                                     api.Receipt(request_id=job.uid), False)
                    changed = changed or receipt["status"] == "completed"
        return {**await self.state(session), "changed": changed, "receipt": receipt}


def install(app, settings, gate, public_store, broker, open_credential, relay_spec,
            acquire, release, session_for):
    auto = Automation(settings, gate.accounts, public_store, app.state.proactive_message_service,
                      gate.runtime.run)
    app.state.heim_circle.update(auto_enabled=True, auto_notice_version=grants.NOTICE,
                                 weather_enabled=settings.weather_v1,
                                 worker_enabled=grants.worker_enabled(settings),
                                 cities=list(grants.CITIES) if settings.weather_v1 else [])
    app.state.heim_auto = auto

    def session(request):
        owner = session_for(request)
        if "X-Snow-Recovery-Only" in request.headers:
            raise problem("invalid_request")
        return owner

    async def opening(request, payload):
        spec = provider_spec(payload.provider, settings.enabled_providers)
        if spec.provider_id != SUBSCRIPTION and payload.reasoning_effort is not None:
            raise problem("reasoning_effort_not_supported")
        claims = await open_credential(request, payload.credential, spec.provider_id)
        spec = relay_spec(spec, claims)
        key = str(claims["api_key"])
        effort = (broker.preflight(key, payload.model, payload.reasoning_effort)
                  if spec.provider_id == SUBSCRIPTION else None)
        return Credential(spec, key, effort, int(claims["exp"]) * 1000)

    @app.post(PATH + "/status")
    async def status(request: Request, payload: api.Empty):
        return await auto.state(session(request))

    @app.post(PATH + "/enable")
    async def enable(request: Request, payload: api.AutoConsent):
        owner = session(request)
        if not payload.accepted_cost_notice or payload.notice_version != grants.NOTICE:
            raise problem("heim_auto_consent_required")
        credential = await opening(request, payload)
        return await auto.state(owner, action="enable", payload=payload, expires_ms=credential.expires_ms)

    @app.post(PATH + "/settings")
    async def change(request: Request, payload: api.Clock):
        return await auto.state(session(request), action="settings", payload=payload)

    @app.post(PATH + "/budget")
    async def budget(request: Request, payload: api.Budget):
        return await auto.state(session(request), action="budget", payload=payload)

    @app.post(PATH + "/disable")
    async def disable(request: Request, payload: api.Empty):
        return await auto.state(session(request), action="disable")

    @app.post(PATH + "/tick")
    async def tick(request: Request, payload: api.Line):
        return await auto.tick(request, session(request), payload, partial(opening, request, payload),
                               acquire, release)

    @app.post(PATH + "/usage")
    async def usage(request: Request, payload: api.Page):
        return await auto.transaction(session(request), queue.usage, payload)

    return auto
