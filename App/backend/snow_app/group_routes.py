"""Optional group routes, installed by the coordination-owned public entrypoint."""
from __future__ import annotations

import asyncio
from copy import deepcopy
import json
import time
from uuid import UUID

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from . import speech_time
from .dialogue_core import GenerationBudget, GenerationBusy
from .group_contracts import GROUP_V2_MAX_BYTES, GroupError, request_hash, validate_envelope
from .group_delivery import (GroupGenerationBudget, GroupProgress, GroupDeliveryJournal, GroupRoundStopped,
                             durable_document, empty_group_document, packet, public_result)
from .group_generation import GroupService, usage_receipt
from .group_conversation import greeting
from .group_memory import attach_group_memories, prepare_group_memories, private_echo
from .group_protocol_v2 import apply_continuity, required_features, round_segment, site_now
from .group_logging import LOGGER
from .openai_completion import NON_RETRYABLE
from .public_providers import ProviderRequestError, provider_spec
from .public_security import PublicSecurityError
from .public_usage import group_usage
from .public_store import PublicStoreUnavailable, RateLimitExceeded
from .public_subscription import PROVIDER as SUBSCRIPTION_PROVIDER, SubscriptionError


def group_config(settings):
    return {"enabled": bool(getattr(settings, "group_chat_v1", False)),
            "dialogue_history": True,
            "gathering_enabled": bool(getattr(settings, "gathering_v1", False)),
            "day_continuity": bool(getattr(settings, "group_features", ())),
            "proactive_default_enabled": bool(getattr(settings, "group_chat_v1", False)
                                             and "proactive" in getattr(settings, "group_features", ())),
            "protocol": "public-group-chat-v1", "summary_protocol": "public-group-summary-v1",
            **({"versions": [1, 2]} if getattr(settings, "group_features", ()) else {}),
            "warn_members_over": 5, "max_utterances": 22 if getattr(settings, "group_features", ()) else 3,
            "max_gathering_utterances": 3, "max_proactive_utterances": 3, "max_speakers_on_stage": 3}


def failure(code, status=409, stage="idempotency_store", request_id=""):
    return {"terminal_error": code, "_http_status": status,
            "error": {"code": code, "stage": stage, "retryable": False, "request_id": request_id}}


def throw(document):
    retry = document["error"].get("retry_after_seconds")
    detail=document["error"]
    if "usage" in document and (document.get("delivery_version")==2 or document["usage"].get("kind")=="group_summary"):
        detail={**detail,"usage":document["usage"]}
    raise HTTPException(document.get("_http_status", 409), detail=detail, headers={"Retry-After": str(retry)} if retry else None)


def install_group_routes(app, settings, store, public, broker, *, open_credential, relay_spec,
                         acquire_subject, release_subject, claim, complete, release,
                         chat_jobs, background_summaries, service=None):
    service = service or GroupService(public)
    app.state.group_service = service
    admission_lock = asyncio.Lock()

    async def group_interval(subject, room, account_id, requested):
        if speech_time.quiet_now():
            raise GroupError("proactive_quiet", 409)
        if not await store.call("proactive_allowed", subject, "group"):
            raise GroupError("proactive_messages_disabled", 403)
        if not account_id:
            return requested
        gate = app.state.account_gate
        choices = await gate.runtime.run(gate.accounts.group_speech, account_id, room)
        choice = choices.get(room, {})
        if (not choices.get("all", {}).get("enabled", True) or choice.get("muted")
                or not choice.get("enabled", True) or choice.get("minutes", 0) != requested):
            raise GroupError("proactive_messages_disabled", 403)
        if requested and int(site_now().timestamp() * 1000) < choice["changed_ms"] + requested * 60_000:
            raise GroupError("proactive_quiet", 409)
        return requested

    async def run(data, operation, prepared, spec, claims, subject, digest, cache_id, admitted, account_id, requested):
        progress=prepared.get("progress")
        if progress:
            speakers=len(prepared["candidates"])
            limited=data["communication_channel"]=="in_person" or data.get("trigger")=="proactive"
            budget=GroupGenerationBudget(4 if data.get("turn_style") == "natural" and data.get("trigger") != "proactive"
                                         else max(1,min(3,speakers)+1 if limited else speakers+2))
        else:
            budget=GenerationBudget(max_provider_calls=min(2, settings.max_provider_calls_per_action))
        owned = reserved = claimed = False
        summary_control = None
        started = time.monotonic()
        try:
            owned = await acquire_subject(subject, cache_id)
            status, cached = await claim(cache_id, subject, digest)
            if status != "claimed":
                if status == "completed":
                    if owned:
                        await release_subject(subject, cache_id)
                        owned = False
                    admitted.set_result(None)
                    return cached
                raise GroupError("request_id_conflict" if status == "conflict" else "request_in_progress", 409, "idempotency_store")
            claimed = True
            if operation == "summary":
                summary_control = {"operation_id": cache_id, "cancel": asyncio.Event(), "task": asyncio.current_task()}
                background_summaries[subject] = summary_control
            await public.gate.acquire()
            reserved = True
            if data.get("expected_site_day") and data["expected_site_day"] != site_now().date().isoformat():
                raise GroupError("group_day_changed", 409)
            if operation == "chat":
                await store.call("consume_limits", subject, [("chat_hour", "hour", 120)])
            if data.get("trigger") == "proactive":
                room = str(UUID(data["group_id"]))
                minutes = await group_interval(subject, room, account_id, requested)
                await store.call("reserve_group_round", subject, room, minutes, now=site_now())
            admitted.set_result(None)

            async def charge(purpose=None,character_id=None):
                # Only queued summaries are cancelable by foreground chat.
                # Once the HTTP boundary is reserved, preserve/reconcile it.
                if summary_control and background_summaries.get(subject) is summary_control:
                    background_summaries.pop(subject, None)
                if data.get("trigger") == "proactive":
                    await group_interval(subject, room, account_id, requested)
                if progress:
                    await progress.reserve(purpose,character_id)
                else:
                    await store.call("consume_limits", subject, [("chat_day", "day", 600)])

            generated = await service.generate(data, operation, prepared, spec, str(claims["api_key"]), budget, charge)
            if prepared.get("v2"):
                generated.update(prepared["round_segment"])
                generated["protocol"] = "public-group-" + operation + "-v2"
                if progress:
                    generated=progress.finish(generated)
            if prepared.get("v2"):
                generated["usage"] = group_usage(generated.get("usage"), data, operation)
            document = durable_document(generated)
        except GroupRoundStopped as stop:
            document = stop.document
            if not admitted.done():
                admitted.set_result(None)
        except (Exception, asyncio.CancelledError) as exc:
            if isinstance(exc, GroupError):
                document = failure(exc.code, exc.status, exc.stage, data["request_id"])
            elif isinstance(exc, HTTPException):
                # Only a safe projection of the existing shared gate/quota error.
                code = (exc.detail or {}).get("code", "request_failed") if isinstance(exc.detail, dict) else "request_failed"
                document = failure(code, exc.status_code, "generation_queue", data["request_id"])
            elif isinstance(exc, GenerationBusy):
                document = failure("generation_queue_full", 429, "generation_queue", data["request_id"])
                document["error"]["retry_after_seconds"] = 2
            elif isinstance(exc, RateLimitExceeded):
                document = failure("rate_limit_exceeded", 429, "generation_queue", data["request_id"])
                document["error"]["retry_after_seconds"] = 60
            elif isinstance(exc, (ProviderRequestError, SubscriptionError)):
                # Transport failures can have incurred cost. Retain this UUID;
                # never release it for a second generation after an attempt.
                document = failure(exc.code, exc.status_code, "provider", data["request_id"])
            elif isinstance(exc, PublicStoreUnavailable):
                document = failure("public_database_unavailable", 503, "idempotency_store", data["request_id"])
            else:
                document = failure("generation_interrupted", 409, "provider", data["request_id"])
            document["usage"] = usage_receipt(budget, [], unknown=not isinstance(exc, GroupError)
                and not (isinstance(exc, ProviderRequestError) and exc.code in NON_RETRYABLE))
            if progress:
                if progress.document["utterances"]:
                    document=progress.document
                else:
                    document.update(usage=progress.document["usage"],delivery_version=2)
            if prepared.get("v2"):
                document["usage"] = group_usage(document["usage"], data, operation)
            if not budget.provider_calls:
                if claimed:
                    try:
                        await release(cache_id)
                    except Exception:
                        document = failure("public_database_unavailable", 503, "idempotency_store", data["request_id"])
                    claimed = False
                    if progress:
                        status, saved = await store.call("lookup_request", cache_id, subject, digest)
                        if saved and saved.get("disposition") == "stopped":
                            document = saved
                            claimed = status == "processing"
                if not admitted.done():
                    admitted.set_result(document if document.get("terminal_error") else None)
        finally:
            if summary_control and background_summaries.get(subject) is summary_control:
                background_summaries.pop(subject, None)
            if reserved:
                public.gate.release()

        try:
            if claimed:
                try:
                    await complete(cache_id, document)
                    if progress:
                        # A remote stop can win the final commit race after local
                        # generation finished. The original stream returns its stored outcome.
                        status, saved = await store.call("lookup_request", cache_id, subject, digest)
                        if status == "completed" and saved:
                            document = saved
                except (Exception, asyncio.CancelledError):
                    # An ACK can be lost after COMMIT. Resolve by exact subject
                    # and hash, never retry the provider or overwrite its result.
                    try:
                        status, cached = await store.call("lookup_request", cache_id, subject, digest)
                    except Exception:
                        status, cached = "processing", None
                    if status == "completed" and cached:
                        document = cached
                    elif status == "processing" and cached and cached.get("delivery_version") == 2:
                        # The final transaction did not land. Retry only that database
                        # write while this worker owns the lease, never generation.
                        try:
                            await complete(cache_id, document)
                        except (Exception, asyncio.CancelledError):
                            try:
                                status, latest = await store.call("lookup_request", cache_id, subject, digest)
                            except Exception:
                                status, latest = "processing", None
                            document = latest if status == "completed" and latest else {
                                **(latest or cached), "in_progress": True}
                    else:
                        document = failure("generation_interrupted", 409, "idempotency_store", data["request_id"])
            return document
        finally:
            if not admitted.done():
                admitted.set_result(document)
            if owned:
                await release_subject(subject, cache_id)
            LOGGER.info("group_generation_complete", extra={"provider_calls": budget.provider_calls,
                "utterances": len(document.get("utterances", [])), "members": len(data["members"]),
                "elapsed_ms": int((time.monotonic() - started) * 1000)})

    async def handle(request, operation, *, stop=False):
        raw = await request.body()
        if len(raw) > GROUP_V2_MAX_BYTES:
            throw(failure("request_too_large", 413, "content_validation"))
        try:
            def invalid_constant(_):
                raise ValueError()
            envelope = json.loads(raw, parse_constant=invalid_constant)
            data = validate_envelope(envelope, operation, wire_bytes=len(raw))
        except (ValueError, UnicodeDecodeError) as exc:
            error = exc if isinstance(exc, GroupError) else GroupError("invalid_request")
            throw(failure(error.code, error.status, error.stage))
        rid, subject = data["request_id"], request.state.subject_hash
        request.state.public_request_id = rid
        cache_id, digest = "group-" + operation + ":" + rid, request_hash(envelope)
        if stop:
            if envelope["protocol"] != "public-group-chat-v2":
                throw(failure("invalid_request",422,"content_validation",rid))
            try:
                status, saved = await store.call("stop_group", cache_id, subject, digest, {**empty_group_document(data), **round_segment(data, site_now())})
            except PublicStoreUnavailable:
                throw(failure("public_database_unavailable",503,"idempotency_store",rid))
            if status == "conflict":
                throw(failure("request_id_conflict",request_id=rid))
            if saved.get("terminal_error"):
                throw(saved)
            state = public_result({**saved, **({"in_progress":True} if status=="processing" else {})}, True)
            return JSONResponse(state, headers={"Cache-Control":"no-store"})
        header = request.headers.get("X-Snow-Recovery-Only")
        if header not in (None, "1"):
            throw(failure("invalid_request", 422, "content_validation", rid))
        status, cached = await store.call("lookup_request", cache_id, subject, digest)
        replay, job = status == "completed", None
        if status == "conflict":
            throw(failure("request_id_conflict", request_id=rid))
        if (status=="processing" and header=="1" and operation=="chat"
                and envelope["protocol"]=="public-group-chat-v2"):
            snapshot={**(cached or empty_group_document(data)),"in_progress":True}
            return StreamingResponse(iter(GroupDeliveryJournal(snapshot,True).packets()),media_type="text/event-stream",
                                     headers={"Cache-Control":"no-store","X-Accel-Buffering":"no"})
        if status == "processing":
            throw(failure("request_in_progress", request_id=rid))
        if status != "completed":
            if header == "1":
                throw(failure("request_result_unavailable", 410, request_id=rid))
            capability = group_config(settings)
            disabled = ("group_summary_disabled" if not (capability["enabled"] or capability["gathering_enabled"]) else "") if operation == "summary" else (
                "group_chat_disabled" if data["communication_channel"] == "text" and not capability["enabled"] else
                "group_gathering_disabled" if data["communication_channel"] == "in_person" and not capability["gathering_enabled"] else "")
            if disabled:
                throw(failure(disabled, 503, "content_validation", rid))
            try:
                v2 = envelope["protocol"].endswith("-v2")
                features = getattr(settings, "group_features", ())
                if v2 and (not features or (operation == "chat" and not set(required_features(data)) <= set(features))):
                    raise GroupError("group_feature_disabled", 503)
                account_id, requested = "", 0
                if data.get("trigger") == "proactive":
                    session = getattr(request.state, "account", None)
                    stamp = request.headers.get("X-Snow-Record-Session")
                    if stamp is not None and stamp != (session.session_id if session else "guest"):
                        raise GroupError("record_session_changed", 409)
                    if session:
                        if session.closing:
                            raise GroupError("proactive_messages_disabled", 403)
                        account_id = session.account_id
                    interval = request.headers.get("X-Snow-Group-Interval", "0")
                    if interval not in {"0", "120", "240", "360", "720"}:
                        raise GroupError("invalid_request", 422)
                    requested = int(interval)
                execution = deepcopy(data)
                metadata = apply_continuity(execution, operation, site_now()) if v2 else {}
                if v2:
                    if operation == "chat" and greeting(execution):
                        # Old clients may attach personal letters and past rounds
                        # to an empty greeting. Keep them out of the new scene.
                        execution.update(memories={}, recent_history=[], history_summary="", quote=None)
                    service.resolve_stickers(execution, operation)
                prepared = service.prepare(execution, operation, subject, v2=v2)
                if v2:
                    prepared["round_segment"] = metadata
                    prepared["v2"] = True
                    if operation == "chat":
                        if data.get("location"):
                            current = prepared["world"].get("analyst_location") or ""
                            if data["location"] not in {current, "当前位置"}:
                                if "gathering_tools" not in features:
                                    raise GroupError("group_feature_disabled", 503)
                                if data["location"] not in {row["display_name"] for row in public.movement_catalog()}:
                                    raise GroupError("invalid_group_participants")
                            prepared["gathering_location"] = current if data["location"] == "当前位置" else data["location"]
                        prepared["allow_stickers"] = "stickers" in features
                        prepared["shared_memories"] = prepare_group_memories(settings, subject, execution)
                        if execution.get("speaker_links"):
                            from .dialogue_history import speaker_links
                            prepared["speaker_links"] = speaker_links(settings, subject, execution, metadata["site_day"])
                        if data.get("memories"):
                            prepared["private_echo"] = lambda speaker, text: private_echo(settings, subject, data, speaker, text)
                spec = provider_spec(data["provider"], settings.enabled_providers)
                if spec.provider_id != SUBSCRIPTION_PROVIDER and data.get("reasoning_effort") is not None:
                    throw(failure("reasoning_effort_not_supported", 422, "content_validation", rid))
                credential = data.get("credential", "")
                if not 20 <= len(credential) <= 8192:
                    throw(failure("credential_invalid", 401, "credential_open", rid))
                claims = await open_credential(request, credential, spec.provider_id)
                spec = relay_spec(spec, claims)
                if spec.provider_id == SUBSCRIPTION_PROVIDER:
                    execution["reasoning_effort"] = broker.preflight(str(claims["api_key"]), data["model"], data.get("reasoning_effort"))
            except GroupError as exc:
                throw(failure(exc.code, exc.status, exc.stage, rid))
            async with admission_lock:
                # Covers the gap before the durable claim reaches PostgreSQL.
                if cache_id in chat_jobs:
                    throw(failure("request_in_progress", request_id=rid))
                if v2 and operation=="chat":
                    async def checkpoint(document,charge):
                        try:
                            return await store.call("checkpoint_group",cache_id,subject,digest,document,charge=charge)
                        except (PublicStoreUnavailable,asyncio.CancelledError):
                            # A lost ACK must never be converted into a repeated paid action.
                            status,saved=await store.call("lookup_request",cache_id,subject,digest)
                            if saved and saved.get("disposition")=="stopped":
                                if charge and status == "processing" and saved["usage"] == document["usage"]:
                                    # The reservation reached the ledger, but HTTP has not
                                    # started. Withdraw only this worker's unsent reservation.
                                    return await store.call("checkpoint_group",cache_id,subject,digest,progress.document,
                                                            withdraw_revision=document["_group_revision"])
                                return saved
                            if status not in ("processing","completed") or saved!=document:
                                raise
                    progress=GroupProgress(execution,prepared["unavailable"],checkpoint,
                                           lambda document:attach_group_memories(settings,subject,execution,document))
                    progress.document.update(metadata)
                    prepared.update(progress=progress,on_utterance=progress.append,on_call=progress.settle,
                                    on_unavailable=progress.mark_unavailable)
                else:
                    progress=None
                admitted = asyncio.get_running_loop().create_future()
                job = asyncio.create_task(run(execution, operation, prepared, spec, claims, subject, digest, cache_id, admitted, account_id, requested))
                chat_jobs[cache_id] = job
                def forget(completed):
                    if progress:
                        progress.changed.set()
                    if chat_jobs.get(cache_id) is completed:
                        chat_jobs.pop(cache_id, None)
                    if not completed.cancelled():
                        completed.exception()  # Never expose exception text.
                job.add_done_callback(forget)
            admission_error = await asyncio.shield(admitted)
            if admission_error:
                throw(admission_error)
        if cached and cached.get("terminal_error"):
            # Old workers can fence a crashed new worker into this safe shape.
            if "error" not in cached:
                cached = failure("generation_interrupted", request_id=rid)
            throw(cached)
        if operation == "summary":
            document = cached if replay else await asyncio.shield(job)
            if document.get("terminal_error"):
                throw(document)
            return public_result(document, replay)

        async def stream():
            if not replay:
                yield packet("progress", {"request_id": rid, "group_id": data["group_id"], "phase": "generating", "elapsed_ms": 0})
            if not replay and progress:
                async for event in progress.packets(job):
                    yield event
                return
            document = cached if replay else await asyncio.shield(job)
            if document.get("terminal_error"):
                detail = document.get("error", failure("generation_interrupted", request_id=rid)["error"])
                if envelope["protocol"].endswith("-v2"):
                    detail = {**detail, "usage": group_usage(document.get("usage"), data, operation)}
                yield packet("error", detail)
            else:
                for item in GroupDeliveryJournal(document, replay).packets():
                    yield item
        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.post("/public/v2/group/chat/stream")
    async def group_chat(request: Request):
        return await handle(request, "chat")

    @app.post("/public/v2/group/chat/summarize")
    async def group_summary(request: Request):
        return await handle(request, "summary")

    @app.post("/public/v2/group/chat/stop")
    async def stop_group_chat(request: Request):
        return await handle(request, "chat", stop=True)
