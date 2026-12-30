"""One phone request, one fenced ledger entry, at most one encrypted delivery."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text

from .. import hosted_letters as phone
from .. import proactive_message, speech_time
from ..dialogue_core import GenerationBusy
from ..public_security import PublicSecurityError
from .hosted_letters import require_session
from .letter_worker import LetterWorker

# Outlive every permit, including a 30-day envelope. This keeps the existing
# cleanup job from making a possibly paid UUID available again while in scope.
_RETENTION = timedelta(days=31)


class Admission:
    def __init__(self, device, grant, day, character, run):
        self.device, self.grant, self.day, self.character = device, grant, day, character
        self.run = run

    def current(self, db):
        try:
            active, _, _ = self.device.resolve(db)
            return active == self.grant
        except HTTPException:
            return False

    def allowed(self, db, *, completed=False):
        if not self.current(db) or self.grant.quiet_now():
            return False
        # An already submitted request may legitimately finish after midnight.
        return completed or (
            self.day == proactive_message._day()
            and self.character not in LetterWorker.pending(db, self.device.subject, self.day)
        )

    def retire(self, db):
        # A provider rejection from a previous grant must never retire a new one.
        if self.current(db):
            self.device.retire(db)

    async def valid(self):
        def check():
            with self.device.accounts._begin() as db:
                return self.allowed(db)

        return await self.run(check)


class Delivery:
    def __init__(self, device, state, store):
        self.device, self.store = device, store
        self.accounts, self.subject = device.accounts, device.subject
        self.run = state.account_gate.runtime.run
        self.leases = state.active_request_leases
        self.worker = LetterWorker(
            device.settings, self.accounts, store, state.proactive_message_service, notify=False
        )
        self.request_id = device.payload.request_id
        # Neither account encryption-key rotation nor a clock/day change may
        # change the lookup key. Public inbox request IDs are globally unique.
        self.digest = phone._hash("device-request", device.key, self.request_id)
        self.cache_id = "device-letter:" + self.digest
        self.inbox_id = UUID(hex=self.digest[:32], version=4)

    def _result(self, status, wait, *, delivered=False, called=None):
        return {
            "request_id": self.request_id,
            "status": status,
            "delivered": delivered,
            "model_called": called,
            "usage": {"provider_calls": None if called is None else int(called)},
            "wait_seconds": wait,
        }

    def receipt(self, *, skipped=False):
        """A session/installation-scoped read. Never open a line, grant or letter."""
        with self.accounts._begin() as db:
            require_session(db, self.accounts, self.device.session)
            now = self.accounts.now()
            row = db.execute(
                text("""SELECT a.status,l.lease_expires_at,c.response_json,
                EXISTS (SELECT 1 FROM acct_letter_inbox i WHERE i.request_id=:inbox
                  AND i.account_id=:account AND i.expires_ms>:ms) AS delivered
                FROM public_proactive_attempt a
                LEFT JOIN public_request_leases l ON a.request_id=l.request_id
                LEFT JOIN public_request_cache c ON a.request_id=c.request_id AND c.expires_at>:now
                WHERE a.request_id=:id AND a.subject_hash=:subject AND a.request_hash=:digest
                  AND a.expires_at>:now"""),
                {
                    "inbox": str(self.inbox_id),
                    "account": self.device.session.account_id,
                    "ms": self.accounts.now_ms(),
                    "id": self.cache_id,
                    "subject": self.subject,
                    "digest": self.digest,
                    "now": now,
                },
            ).first()
            wait = self.store.store._letter_window(db, self.subject, now)["wait_seconds"]
        if not row:
            return (
                self._result("skipped", max(wait, 60), called=False)
                if skipped
                else self._result("missing", wait)
            )
        if row.status == "processing":
            live = row.lease_expires_at and phone._utc(row.lease_expires_at) > now
            return self._result("processing" if live else "unknown", wait)
        called = json.loads(row.response_json).get("model_called") if row.response_json else None
        if row.status == "completed":
            called = True
        return self._result(
            row.status,
            wait,
            delivered=row.status == "completed" and bool(row.delivered),
            called=called if type(called) is bool else None,
        )

    def plan(self):
        with self.accounts._begin() as db:
            grant, spec, api_key = self.device.resolve(db)
            if grant.quiet_now():
                return None
            window = self.store.store._letter_window(db, self.subject, self.accounts.now())
            if window["wait_seconds"]:
                return None
            day = proactive_message._day()
            skip = set(window["recent"]) | self.worker.pending(db, self.subject, day)
            return grant, spec, api_key, day, skip

    async def send(self):
        # Recovery precedes both authorization and world reconstruction. A
        # previous day never becomes a conflict or a second provider request.
        existing = await self.run(self.receipt)
        if existing["status"] != "missing":
            return existing
        plan = await self.run(self.plan)
        if not plan:
            return await self.run(self.receipt, skipped=True)
        grant, spec, api_key, day, skip = plan
        gate = self.worker.service.chat.gate
        try:
            await gate.acquire_spare()
        except GenerationBusy:
            return await self.run(self.receipt, skipped=True)
        # Only zone and quiet are meaningful here. The device cannot supply a
        # conversation timestamp, character selection, scene package or turns.
        token = speech_time.request_clock.set(grant.clock())
        try:
            try:
                prepared = await asyncio.to_thread(self.worker.prepare, grant, day, skip)
            except PublicSecurityError:
                prepared = None
            if not prepared:
                return await self.run(self.receipt, skipped=True)
            payload, presence = prepared
            payload = payload.model_copy(update={"request_id": self.inbox_id})
            guard = Admission(self.device, grant, day, payload.character_id, self.run)
            expires = self.accounts.now() + _RETENTION
            status, first_day = await self.store.call(
                "claim_letter",
                self.cache_id,
                self.subject,
                self.digest,
                day=day,
                character_id=payload.character_id,
                expires=expires,
                check_hosted=guard.allowed,
            )
            if status == "claimed":
                task = asyncio.current_task()
                self.leases[self.cache_id] = task
                try:
                    await self.worker.deliver(
                        self.cache_id,
                        guard,
                        payload,
                        presence,
                        spec,
                        api_key,
                        first_letter_day=first_day,
                        receipt_expires=expires,
                    )
                finally:
                    if self.leases.get(self.cache_id) is task:
                        self.leases.pop(self.cache_id, None)
            elif status == "invalid_proactive_authorization":
                phone._fail()
            return await self.run(self.receipt, skipped=status != "claimed")
        finally:
            speech_time.request_clock.reset(token)
            gate.release()
