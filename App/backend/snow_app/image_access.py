"""Exact-route image authorization and recoverable, opt-in visual checks."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import time
from uuid import UUID

from fastapi import HTTPException, Request
from pydantic import Field, StrictBool

from .chat_images import CHECK, ImageError, challenge
from .model_catalogue import image_capability
from .public_contracts import StrictModel
from .public_providers import provider_spec, simple_completion
from .public_store import PublicStoreUnavailable
from .public_usage import usage


class ImageCheckRequest(StrictModel):
    request_id: UUID
    provider: str = Field(min_length=1, max_length=24)
    model: str = Field(min_length=1, max_length=200)
    credential: str = Field(default="", max_length=8192)
    confirm_charge: StrictBool = False


def _mac(settings, *values):
    raw = json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode()
    return hmac.new(settings.credential_key, raw, hashlib.sha256).hexdigest()


def _session(request):
    session = getattr(request.state, "account", None)
    expected = session.session_id if session else "guest"
    if ((session and session.closing)
            or request.headers.getlist("X-Snow-Record-Session") not in ([], [expected])):
        raise ImageError("record_session_changed", 409)
    return expected


def upload_binding(settings, request, rid, digest, credential):
    image = getattr(request.state, "chat_image", None)
    if image is None:
        return None
    # The business digest includes channel, character/room, segment, full
    # participating roster and original request. Never put a file hash in it.
    return "image-input:" + rid, _mac(
        settings, "image-input-v1", request.state.subject_hash, _session(request),
        request.state.image_route, digest, credential, image.original_digest,
    )


def _selection(settings, provider, model):
    return _mac(settings, "image-check-v1", provider, model)


def _scopes(settings, request, spec, model, credential, api_key):
    # A charge follows the actual key even after a credential refresh. A grant
    # is narrower and never transfers to a different credential or session.
    line = "image-line:" + _mac(settings, "image-line-v1", request.state.subject_hash,
                                spec.provider_id, spec.kind, spec.base_url, model, api_key)
    scope = "image-scope:" + _mac(settings, "image-proof-v1", line, _session(request), credential)
    return scope, line


async def _proof(store, subject, scope, line, digest, *, for_chat=False):
    pointer = await store.call("request_result", line, subject)
    key = line if pointer else scope
    if not pointer:
        pointer = await store.call("request_result", scope, subject)
    if not pointer:
        return None
    source = pointer["source"]
    rid = source.removeprefix("image-check:")
    status, saved = await store.call("lookup_request", source, subject, digest,
                                     image_binding=(key, digest))
    if status == "processing":
        identity = {"check_request_id": rid} if for_chat else {"request_id": rid}
        raise HTTPException(409, {"code": "request_in_progress", **identity,
                                  "stage": "idempotency_store", "retryable": False})
    if status != "completed" or not saved or saved.get("_image_scope") != scope or key == line:
        # A worker may have died before saving a verdict, or a concurrent
        # completion just removed the line fence. Point to the original UUID.
        return {"terminal_error": "image_check_uncertain", "request_id": rid,
                "_usage": (saved or {}).get("_usage")}
    return saved


async def authorize_image(store, settings, request, spec, model, credential, api_key):
    capability = image_capability(spec, model)
    if capability == "official":
        return
    if capability == "unsupported":
        raise ImageError("image_input_unsupported")
    scope, line = _scopes(settings, request, spec, model, credential, api_key)
    saved = await _proof(store, request.state.subject_hash, scope, line,
                         _selection(settings, spec.provider_id, model), for_chat=True)
    if saved and saved.get("terminal_error") == "image_check_uncertain":
        raise HTTPException(409, {"code": "image_check_uncertain", "check_request_id": saved["request_id"],
                                  "stage": "idempotency_store", "retryable": False})
    if not saved or not saved.get("supported") or saved["_expires"] <= time.time():
        raise ImageError("image_input_unverified", 409)


def _public_check(payload, saved, replay):
    rid = saved.get("request_id", str(payload.request_id)).removeprefix("image-check:")
    known = saved.get("_usage")
    receipt = usage(known, provider=payload.provider, model=payload.model, kind="image_check")
    receipt["accounting_status"] = (known or {}).get("accounting_status", "unknown")
    result = {"request_id": rid, "supported": saved.get("supported") is True, "usage": receipt,
              "expires_in": max(0, int(saved.get("_expires", 0) - time.time())),
              "idempotent_replay": replay}
    if not result["supported"]:
        code = "image_check_failed" if saved.get("terminal_error") == "image_check_failed" else "image_check_uncertain"
        raise HTTPException(422 if code == "image_check_failed" else 409,
                            {"code": code, "stage": "provider", "retryable": False, **result})
    return result


async def _one_attempt(client, spec, key, payload, scope, generated, expected):
    # The answer never appears in a caption, prompt or filename. A relay that
    # accepts the request but ignores the image must not receive a user photo.
    raw_usage = {}
    status = "unknown"

    async def observed(response):
        nonlocal raw_usage, status
        if response.status_code in {400, 401, 402, 403, 404, 405, 413, 415, 422, 429}:
            status = "confirmed"
        try:
            reply = response.json()
        except (TypeError, ValueError, RecursionError):
            return
        if isinstance(reply, dict) and isinstance(reply.get("usage"), dict):
            raw_usage = reply["usage"]

    passed = False
    try:
        value, _ = await simple_completion(
            spec, key, payload.model, system_prompt="Read the synthetic test card. Return only the eight digits.",
            user_prompt="Read the row from left to right, keeping leading zeros. No spaces or punctuation.",
            max_tokens=128, max_provider_http_calls=1, timeout=45, client=client, image=generated,
            on_provider_response=observed,
        )
        passed = value == expected
        status = "confirmed"
    except (Exception, asyncio.CancelledError):
        # A timeout, malformed relay answer or loss of the connection may have
        # been charged. Nothing from the upstream exception enters the cache.
        pass
    counts = usage(raw_usage, provider="", model="", kind="image_check")
    counts = {k: v for k, v in counts.items() if "tokens" in k}
    counts.update(provider_calls=1, accounting_status=status)
    code = "" if passed else "image_check_failed" if status == "confirmed" else "image_check_uncertain"
    return {"request_id": str(payload.request_id), "supported": passed, "_usage": counts,
            "terminal_error": code, "_image_scope": scope,
            "_expires": time.time() + 600 if passed else 0}


def install_image_check(app, settings, store, public, *, open_credential, relay_spec, recovery_only,
                        acquire, release, claim, complete, drop):
    @app.post(CHECK)
    async def check_image(request: Request, payload: ImageCheckRequest):
        subject = request.state.subject_hash
        request.state.public_request_id = rid = str(payload.request_id)
        cache_id = "image-check:" + rid
        digest = _selection(settings, payload.provider, payload.model)
        recovery = recovery_only(request)
        if recovery:
            status, saved = await store.call("lookup_request", cache_id, subject, digest)
            if status == "completed":
                return _public_check(payload, saved, True)
            if status == "missing":
                raise ImageError("request_result_unavailable", 410)
            raise ImageError("request_id_conflict" if status == "conflict" else "request_in_progress", 409)

        # A switch may stop new charges without stranding a prior receipt.
        if not settings.image_check_enabled:
            raise ImageError("image_check_disabled", 403)
        if not payload.confirm_charge:
            raise ImageError("image_consent_required", 403)
        spec = provider_spec(payload.provider, settings.enabled_providers)
        if spec.provider_id != payload.provider:
            raise ImageError("image_input_unsupported")
        claims = await open_credential(request, payload.credential, spec.provider_id)
        spec = relay_spec(spec, claims)
        if image_capability(spec, payload.model) != "probe":
            raise ImageError("image_input_unsupported")
        key = str(claims["api_key"])
        scope, line = _scopes(settings, request, spec, payload.model, payload.credential, key)
        binding = (scope, digest)
        existing = await _proof(store, subject, scope, line, digest)
        if existing:
            status, _ = await store.call("lookup_request", cache_id, subject, digest, image_binding=binding)
            if status == "conflict":
                raise ImageError("request_id_conflict", 409)
            return _public_check(payload, existing, True)

        owned = await acquire(subject, cache_id)
        if not owned:
            raise ImageError("request_in_progress", 409)
        reserved = False
        try:
            await public.gate.acquire()
            reserved = True
            generated, expected = await asyncio.to_thread(challenge)
            status, saved = await claim(cache_id, subject, digest, image_binding=binding, image_line=line)
            if status == "completed":
                return _public_check(payload, saved, True)
            if status != "claimed":
                raise ImageError("request_id_conflict" if status == "conflict" else "request_in_progress", 409)
            try:
                await store.call("consume_limits", subject,
                                 [("image_check_hour", "hour", 6), ("image_check_day", "day", 20),
                                  ("chat_hour", "hour", 120), ("chat_day", "day", 600)])
            except BaseException:
                await drop(cache_id, image_scope=scope, image_line=line)
                raise
            document = await _one_attempt(public.provider_client, spec, key, payload, scope, generated, expected)
            document["_image_line"] = line
            try:
                await complete(cache_id, document)
            except (PublicStoreUnavailable, asyncio.CancelledError):
                status, saved = await store.call("lookup_request", cache_id, subject, digest)
                if status != "completed":
                    raise ImageError("image_check_uncertain", 409) from None
                return _public_check(payload, saved, True)
            return _public_check(payload, document, False)
        finally:
            if reserved:
                public.gate.release()
            await release(subject, cache_id)
