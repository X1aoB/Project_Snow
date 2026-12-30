"""A durable, single-use invitation. Only the requested post and optional reply become prompt data."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import HTTPException

from ..accounts.hosted_letters import require_session
from ..accounts.routes import problem
from ..cache_usage import cache_counts
from ..mvp_policy import MVP_CHARACTER_BY_ID
from ..public_security import subject_hash
from ..public_usage import usage
from . import NOTICE
from .contracts import Contribution, Generate, Receipt
from .sealing import seal, unseal
from .store import Feed, fingerprint, transact

PENDING_MS = 3 * 60_000


@dataclass(frozen=True, repr=False)
class Outcome:
    status: str
    usage: dict
    error: str = ""
    contribution: Contribution | None = None


def cost(payload, raw=None, calls=None):
    # The HTTP budget belongs to us. A provider's reported call count or
    # extra metadata may neither change that number nor enter the receipt.
    tokens = {
        key: value
        for key, value in (raw or {}).items()
        if key in {"input_tokens", "output_tokens", "prompt_tokens", "completion_tokens", "total_tokens"}
        and type(value) is int
        and 0 <= value <= 10_000_000
    }
    return usage(
        {**tokens, **cache_counts(raw), "provider_calls": calls},
        provider=payload.provider,
        model=payload.model,
        kind="heim",
    )


def _response(feed, row, saved, *, replay, include_content=True):
    status, error = row["status"], saved.get("terminal_error", "")
    if status == "pending" and feed.now - row["started_ms"] >= PENDING_MS:
        # A canceled worker has no authority to retry, even after its timeout.
        status, error = "uncertain", "heim_result_unknown"
    receipt = dict(
        request_id=row["request_id"],
        started_ms=row["started_ms"],
        character_id=saved.get("character_id", ""),
        status=status,
        usage=saved["usage"],
        terminal_error=error,
        idempotent_replay=replay,
    )
    if saved.get("automatic"):
        receipt["automatic"] = True
    if not include_content:
        return receipt
    post = feed.tree(saved["post_id"]) if status == "completed" else None
    return feed.result(post=post, **receipt)


def lookup(feed: Feed, payload: Receipt, replay=True, *, include_content=True):
    row, saved = feed.request(payload.request_id)
    invitation = isinstance(payload, Generate)
    if not row and invitation:
        return None
    if not row or (row["operation"] != "generate" and not invitation):
        raise problem("heim_receipt_missing", 404)
    if invitation and (row["operation"] != "generate" or saved.get("automatic")
                       or saved["fingerprint"] != fingerprint(payload)):
        raise problem("request_id_conflict", 409)
    return _response(feed, row, saved, replay=replay, include_content=include_content)


def preflight(feed: Feed, payload: Generate):
    # Do not even prepare a persona or open a credential on behalf of a
    # missing/foreign entry. Reserve will check again after any queue wait.
    saved = lookup(feed, payload)
    if not saved and payload.post_id:
        feed.target(payload.post_id, payload.reply_to)
    return saved


def _excerpt(entry):
    actor = entry["character_id"]
    return {"author": MVP_CHARACTER_BY_ID[actor].display_name if actor else "分析员", "text": entry["text"]}


def reserve(feed: Feed, payload: Generate, public_store):
    if not payload.accepted_cost_notice or payload.notice_version != NOTICE:
        raise problem("heim_consent_required", 422)
    existing = lookup(feed, payload)
    if existing:
        return existing, None
    context = {}
    if payload.post_id:
        post = unseal(feed.keys, "entry", feed.target(payload.post_id))
        context["post"] = _excerpt(post)
        target = post
        if payload.reply_to:
            target = unseal(feed.keys, "entry", feed.target(payload.post_id, payload.reply_to))
            context["comment"] = _excerpt(target)
        context["already_liked"] = payload.character_id in target["likes"]
    feed.capacity(payload.post_id)
    if feed.query(
        """SELECT 1 FROM acct_heim_request WHERE account_id=:a AND operation='generate'
        AND status='pending' AND started_ms>:cutoff LIMIT 1""",
        cutoff=feed.now - PENDING_MS,
    ).first():
        raise problem("heim_generation_busy", 429)
    # Reserve the shared model quota, the circle allowance and the ID in
    # this same commit. A duplicate across workers consumes none of them.
    feed.remember(
        payload, "generate", "pending", session_id=feed.session.session_id,
        usage=cost(payload), character_id=payload.character_id,
    )
    public_store._consume_limits(
        feed.db,
        subject_hash(feed.session.subject_id),
        [("chat_hour", "hour", 120), ("chat_day", "day", 600)],
        datetime.fromtimestamp(feed.now / 1000, UTC),
    )
    return None, context


def _finish(feed, payload, result, active, automation=None):
    row, saved = feed.request(payload.request_id)
    if not row and not active:  # The account and all its receipts were purged.
        return
    if (
        not row
        or row["status"] != "pending"
        or row["operation"] != "generate"
        or (saved["session_id"] != feed.session.session_id or saved["fingerprint"] != fingerprint(payload))
    ):
        raise problem("request_id_conflict", 409)
    status, error = result.status, result.error
    post_id, reply = payload.post_id, payload.reply_to
    if not active:
        status, error = ("failed" if status == "completed" else status), "session_expired"
    elif feed.now - row["started_ms"] >= PENDING_MS:
        status, error = "uncertain", "heim_result_unknown"
    elif status == "completed":
        # The owner could have deleted the entry or filled the last slot
        # while the provider was working. Never resurrect it or lose cost.
        try:
            target = feed.target(post_id, reply) if post_id else None
            feed.capacity(post_id)
            item = result.contribution
            if target and item.like is not None:
                feed.react(target, payload.character_id, item.like)
        except HTTPException as exc:
            status, error = "failed", exc.detail["code"]
        else:
            entry = feed.append(payload.character_id, item.text, post_id, reply)
            if automation:
                automation.follow(feed, post_id or entry, entry if post_id else None)
            post_id = post_id or entry
    final = {
        "fingerprint": saved["fingerprint"],
        "character_id": payload.character_id,
        "usage": result.usage,
        "terminal_error": error,
        "post_id": post_id if status == "completed" else None,
    }
    terminal = {**row, "status": status}
    feed.query(
        """UPDATE acct_heim_request SET key_id=:key,payload_cipher=:cipher,status=:status
        WHERE account_id=:a AND request_id=:id AND status='pending'""",
        key=feed.keys.current,
        status=status,
        cipher=seal(feed.keys, "request", terminal, final),
        id=payload.request_id,
    )


def finish(accounts, session, payload: Generate, result: Outcome, automation=None):
    active = False
    with accounts._begin() as db:
        try:
            require_session(db, accounts, session)
        except HTTPException:
            # Session ended during a paid call. Reconcile only the original
            # account's pending request, without publishing or returning data.
            _finish(Feed(db, accounts, session), payload, result, False)
        else:
            _finish(Feed(db, accounts, session), payload, result, True, automation)
            active = True
    if not active:
        raise problem("session_expired", 401)
    # A transient failure reading the rest of the conversation must not
    # roll back a completed provider call, its cost, or its notifications.
    return transact(accounts, session, lookup, Receipt(request_id=payload.request_id), False)
