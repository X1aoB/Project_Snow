"""Private POSTs only. Neither an entry ID nor a display name is an authentication credential."""

from __future__ import annotations

import asyncio

from fastapi import Request
from sqlalchemy import inspect

from ..accounts.routes import problem, signed_in
from ..public_providers import provider_spec
from ..public_store import PublicStoreUnavailable
from ..public_subscription import PROVIDER as SUBSCRIPTION_PROVIDER
from . import NOTICE, PREFIX, receipts
from . import contracts as api
from .generation import contribute
from .store import Feed, transact


def _session(request: Request):
    session = signed_in(request)
    if session.closing or request.headers.getlist("X-Snow-Record-Session") != [session.session_id]:
        raise problem("record_session_changed", 409)
    if request.query_params:
        raise problem("invalid_request")
    return session


def _cost_only(feed: Feed, payload: api.Receipt):
    # An account-only installation may still be on the pre-circle schema.
    # A genuine DB failure must stay distinguishable from a missing receipt.
    if not inspect(feed.db).has_table("acct_heim_request"):
        raise problem("heim_receipt_missing", 404)
    return receipts.lookup(feed, payload, include_content=False)


def install(app, settings, gate, *, public_store, broker, open_credential, relay_spec, acquire, release):
    app.state.heim_circle = {
        "enabled": settings.heim_circle_v1, "notice_version": NOTICE,
        "auto_enabled": False, "worker_enabled": False, "weather_enabled": False,
    }
    run, accounts = gate.runtime.run, gate.accounts

    @app.post(PREFIX + "/receipt")
    async def receipt(request: Request, payload: api.Receipt):
        lookup = receipts.lookup if settings.heim_circle_v1 else _cost_only
        return await run(transact, accounts, _session(request), lookup, payload)

    if not settings.heim_circle_v1:
        return

    automation = None
    if settings.heim_auto_v1:
        from . import auto

        automation = auto.install(app, settings, gate, public_store, broker, open_credential,
                                  relay_spec, acquire, release, _session)

    async def execute(request, operation, payload):
        session = _session(request)
        if "X-Snow-Recovery-Only" in request.headers and operation not in (
            Feed.feed,
            Feed.detail,
            Feed.notifications,
        ):
            raise problem("invalid_request")
        if automation and operation == Feed.publish:
            return await run(transact, accounts, session, operation, payload, automation)
        return await run(transact, accounts, session, operation, payload)

    @app.post(PREFIX + "/feed")
    async def feed(request: Request, payload: api.Timeline):
        return await execute(request, Feed.feed, payload)

    @app.post(PREFIX + "/detail")
    async def detail(request: Request, payload: api.Detail):
        return await execute(request, Feed.detail, payload)

    @app.post(PREFIX + "/post")
    async def post(request: Request, payload: api.Post):
        return await execute(request, Feed.publish, payload)

    @app.post(PREFIX + "/comment")
    async def comment(request: Request, payload: api.Comment):
        return await execute(request, Feed.publish, payload)

    @app.post(PREFIX + "/like")
    async def like(request: Request, payload: api.Like):
        return await execute(request, Feed.like, payload)

    @app.post(PREFIX + "/favorite")
    async def favorite(request: Request, payload: api.Favorite):
        return await execute(request, Feed.favorite, payload)

    @app.post(PREFIX + "/delete")
    async def delete(request: Request, payload: api.Target):
        return await execute(request, Feed.delete, payload)

    @app.post(PREFIX + "/notifications")
    async def notifications(request: Request, payload: api.Page):
        return await execute(request, Feed.notifications, payload)

    @app.post(PREFIX + "/read")
    async def read(request: Request, payload: api.Read):
        return await execute(request, Feed.read, payload)

    @app.post(PREFIX + "/generate")
    async def generate(request: Request, payload: api.Generate):
        session = _session(request)
        markers = request.headers.getlist("X-Snow-Recovery-Only")
        if markers and markers != ["1"]:
            raise problem("invalid_request")
        recovery = bool(markers)
        if not payload.accepted_cost_notice or payload.notice_version != NOTICE:
            raise problem("heim_consent_required")
        request.state.public_request_id = payload.request_id
        check = receipts.lookup if recovery else receipts.preflight
        cached = await run(transact, accounts, session, check, payload)
        if cached:
            return cached
        if recovery:
            raise problem("heim_receipt_missing", 404)

        subject, operation = request.state.subject_hash, "heim:" + payload.request_id
        service = app.state.proactive_message_service
        chat = service.chat
        chat.ensure_character_available(payload.character_id)
        spec = provider_spec(payload.provider, settings.enabled_providers)
        if spec.provider_id != SUBSCRIPTION_PROVIDER and payload.reasoning_effort is not None:
            raise problem("reasoning_effort_not_supported")
        if not await acquire(subject, operation):
            raise problem("request_in_progress", 409)
        acquired = False
        try:
            await chat.gate.acquire()
            acquired = True
            # Only reviewed, stationary persona data is shared with letters.
            # There is no chat transcript, memory package or search input.
            tone = await asyncio.to_thread(service._tone_reference, payload.character_id)
            claims = await open_credential(request, payload.credential, spec.provider_id)
            spec = relay_spec(spec, claims)
            key = str(claims["api_key"])
            effort = (
                broker.preflight(key, payload.model, payload.reasoning_effort)
                if spec.provider_id == SUBSCRIPTION_PROVIDER
                else None
            )
            previous, context = await run(
                transact, accounts, session, receipts.reserve, payload, public_store
            )
            if previous:
                return previous
            result = await contribute(payload, context, tone, chat, service.http, spec, key, effort)
            try:
                return await run(receipts.finish, accounts, session, payload, result, automation)
            except PublicStoreUnavailable:
                # A lost commit acknowledgement may hide a durable result.
                # Only read the receipt. Never overwrite or regenerate it.
                return await run(
                    transact, accounts, session, receipts.lookup, api.Receipt(request_id=payload.request_id)
                )
        finally:
            if acquired:
                chat.gate.release()
            await release(subject, operation)
