"""Run with python -m backend.snow_app.accounts.letter_worker.

Only this separate, bounded process schedules server-originated letters. It
opens no listening socket, never visits a client and does not take a chat slot.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import logging
import secrets
import signal
import sys
from uuid import UUID, uuid4

from sqlalchemy import create_engine, text

from .. import proactive_message, speech_time
from ..async_store import AsyncPublicStore
from ..config import PublicSettings, Settings
from ..mvp_policy import MVP_CHARACTERS
from ..proactive_store import LETTER_GAP
from ..public_contracts import LetterRequest
from ..public_providers import ProviderHTTPPool, ProviderRequestError, provider_spec, relay_provider_spec
from ..public_security import sign_state
from ..public_service import PublicChatService
from ..public_store import PublicStore, PublicStoreUnavailable
from . import letter_inbox
from .apns import Apple, Notifier
from .hosted_letters import config, current, heartbeat
from .keys import KeyRing, KeyRingError
from .store import AccountError, AccountStore

LOG = logging.getLogger("snow.letters")
PREFIX = "bg-letter:"
POLL_SECONDS = 15


class Admission:
    """Lock and check the original grant at reserve, before HTTP and at completion."""

    def __init__(self, worker, grant, character, day):
        self.worker, self.grant, self.character, self.day = worker, grant, character, day

    def allowed(self, db, *, completed=False):
        worker, grant = self.worker, self.grant
        active = current(db, worker.settings, worker.accounts, grant.line.account_id, grant.grant_id)
        # Legitimate HTTP already submitted before site midnight may finish
        # after it. The grant and quiet settings still govern delivery.
        return (active == grant and not grant.quiet_now() and (completed or
                (self.day == proactive_message._day()
                 and self.character not in worker.pending(db, grant.line.subject, self.day))))

    def reserve(self, db):
        if not self.allowed(db):
            return False
        # This update commits together with public_proactive_attempt, before
        # opening HTTP. A lost ACK never makes the request eligible again.
        self.worker.postpone(db, self.grant, int(LETTER_GAP.total_seconds()))
        return True

    def retire(self, db):
        db.execute(text("DELETE FROM acct_letter_grant WHERE grant_id=:id"), {"id": self.grant.grant_id})

    async def valid(self):
        def check():
            with self.worker.accounts._begin() as db:
                return self.allowed(db)
        return await self.worker.store.run(check)


class LetterWorker:
    def __init__(self, settings, accounts, store, service, *, notify=False):
        self.settings, self.accounts, self.store, self.service = settings, accounts, store, service
        self.notify = notify

    def reconcile(self):
        """A crash leaves an attempt charged against the window; it is never a queue item."""
        with self.accounts._begin() as db:
            db.execute(text("""UPDATE public_proactive_attempt SET status='unknown'
                WHERE status='processing' AND request_id LIKE 'bg-letter:%'
                AND NOT EXISTS (SELECT 1 FROM public_request_leases l
                  WHERE l.request_id=public_proactive_attempt.request_id AND l.lease_expires_at>:now)"""),
                {"now": self.accounts.now()})

    def claim_due(self):
        # A short planning lease, held in the DB even if the worker dies.
        # Never hold a row lock or a database connection while calling a model.
        now = self.accounts.now_ms()
        with self.accounts._begin() as db:
            skip = " FOR UPDATE SKIP LOCKED" if db.dialect.name == "postgresql" else ""
            return db.execute(text("""UPDATE acct_letter_grant SET next_ms=:later WHERE account_id=(
                SELECT account_id FROM acct_letter_grant WHERE next_ms<=:now
                ORDER BY next_ms,account_id LIMIT 1""" + skip + ") RETURNING account_id,grant_id"),
                {"now": now, "later": now + 60_000}).first()

    def postpone(self, db, grant, seconds):
        db.execute(text("UPDATE acct_letter_grant SET next_ms=:later WHERE grant_id=:id"),
                   {"later": self.accounts.now_ms() + seconds * 1000, "id": grant.grant_id})

    @staticmethod
    def pending(db, subject, day):
        return set(db.execute(text("""SELECT character_id FROM public_rendezvous_authority
            WHERE subject_hash=:s AND schedule_date=:d AND closed=0"""), {"s": subject, "d": day}).scalars())

    def plan(self, due):
        with self.accounts._begin() as db:
            grant = current(db, self.settings, self.accounts, due.account_id, due.grant_id)
            if not grant:
                db.execute(text("DELETE FROM acct_letter_grant WHERE grant_id=:id"), {"id": due.grant_id})
                return None
            window = self.store.store._letter_window(db, grant.line.subject, self.accounts.now())
            if window["wait_seconds"]:
                self.postpone(db, grant, window["wait_seconds"])
                return None
            day = proactive_message._day()
            skip = set(window["recent"]) | self.pending(db, grant.line.subject, day)
            return grant, day, skip

    def prepare(self, grant, day, skip):
        # Reconstruct the same subject/day schedule as the public scene. A new
        # site day needs no stored chat history or stale client state package.
        line = grant.line
        world = self.service.chat._default_state(line.subject)
        if world["schedule_date"] != day:
            return None
        eligible = [c.character_id for c in MVP_CHARACTERS
                    if c.character_id not in skip and c.character_id not in world.get("pending_rendezvous", {})
                    and (place := world["presence"].get(c.character_id, {}).get("location"))
                    and place != world["analyst_location"]]
        if not eligible:
            return None
        payload = LetterRequest(request_id=uuid4(), character_id=secrets.choice(eligible),
                                provider=line.provider, model=line.model, model_session_id=UUID(grant.grant_id),
                                notice_version=proactive_message.LETTER_NOTICE_VERSION,
                                state_package=sign_state(self.settings, world))
        presence = self.service.prepare_letter(payload, line.subject)
        return payload, presence

    def credentials(self, grant):
        line = grant.line
        claims = self.accounts.open_line(line.account_id, line.line_id)
        if claims.get("provider") != line.provider or not claims.get("api_key"):
            raise AccountError("line_expired")
        spec = provider_spec(line.provider, self.settings.enabled_providers)
        if line.provider == "relay":
            if not claims.get("relay_base"):
                raise AccountError("line_expired")
            spec = relay_provider_spec(claims["relay_base"])
        return spec, claims["api_key"]

    def retire(self, grant):
        with self.accounts._begin() as db:
            db.execute(text("DELETE FROM acct_letter_grant WHERE grant_id=:id"), {"id": grant.grant_id})

    async def renew(self, request_id):
        while True:
            await asyncio.sleep(12)
            try:
                if not await self.store.call("renew_leases", self.store.owner_token, [request_id]):
                    return
            except PublicStoreUnavailable:
                # The terminal transaction checks the lease. A late reply
                # cannot be delivered by an owner that lost its reservation.
                LOG.warning("background_letter_lease_unavailable")

    async def advertise(self):
        while True:
            try:
                await self.store.run(heartbeat, self.settings, self.accounts)
            except PublicStoreUnavailable:
                LOG.warning("background_letter_heartbeat_unavailable")
            await asyncio.sleep(POLL_SECONDS)

    async def run_once(self):
        if not config(self.settings)["enabled"]:
            return False
        due = await self.store.run(self.claim_due)
        if not due:
            return False
        plan = await self.store.run(self.plan, due)
        if not plan:
            return True
        grant, day, skip = plan
        token = speech_time.request_clock.set(grant.clock())
        try:
            if speech_time.quiet_now():
                return True
            prepared = await asyncio.to_thread(self.prepare, grant, day, skip)
            if not prepared:
                return True
            payload, presence = prepared
            try:
                spec, api_key = await self.store.run(self.credentials, grant)
            except (AccountError, KeyRingError, ProviderRequestError, ValueError):
                await self.store.run(self.retire, grant)
                return True
            guard = Admission(self, grant, payload.character_id, day)
            cache_id = PREFIX + str(payload.request_id)
            digest = hashlib.sha256((grant.grant_id + cache_id).encode()).hexdigest()
            status, first_letter_day = await self.store.call("claim_letter", cache_id, grant.line.subject, digest, day=day,
                character_id=payload.character_id, expires=proactive_message._retention(day), check_hosted=guard.reserve)
            if status == "claimed":
                heartbeat = asyncio.create_task(self.renew(cache_id))
                try:
                    await self.deliver(cache_id, guard, payload, presence, spec, api_key,
                                       first_letter_day=first_letter_day)
                finally:
                    heartbeat.cancel()
                    await asyncio.gather(heartbeat, return_exceptions=True)
            return True
        finally:
            speech_time.request_clock.reset(token)

    async def deliver(self, cache_id, guard, payload, presence, spec, api_key, *, first_letter_day=None,
                      receipt_expires=None):
        started = rejected = False

        def mark():
            nonlocal started
            started = True

        try:
            async with asyncio.timeout(130):
                # Only the shared, transactional claim can award the first letter of the day.
                options = {"first_letter_day": first_letter_day} if first_letter_day else {}
                result = await self.service.generate(payload, lambda: self.service.letter_brief(payload, presence),
                    spec, api_key, on_publication=mark, hosted=guard, **options)
        except ProviderRequestError as error:
            rejected = error.code == "provider_credential_rejected"
            certain = rejected or (error.failure and 400 <= error.failure.http_status < 500)
            result = {"status": "failed" if certain or not started else "unknown"}
        except Exception:
            result = {"status": "unknown" if started else "failed"}

        def publish(db):
            if rejected:
                guard.retire(db)
            elif result["status"] == "completed" and guard.allowed(db, completed=True):
                letter_inbox.save(db, self.accounts, guard.grant, payload, result, notify=self.notify)
            if receipt_expires:
                # The device can lose the HTTP response for longer than the
                # ten-minute chat cache. This row contains ONLY the receipt below.
                db.execute(text("UPDATE public_request_cache SET expires_at=:until WHERE request_id=:id"),
                           {"until": receipt_expires, "id": cache_id})

        # No prompt, message, secret, line handle or provider/model identifier
        # in the ordinary result cache. This request can never be submitted via HTTP.
        receipt = {"status": result["status"], "model_called": started,
                   "usage": {"provider_calls": int(started)}}
        try:
            await self.store.call("complete_proactive", cache_id, receipt, publish=publish)
        except PublicStoreUnavailable:
            # The ACK may have been lost after both the inbox and receipt
            # committed. Recovery only observes the attempt, never resubmits.
            LOG.warning("background_letter_commit_uncertain")


async def serve(*, once=False, check=False, stop=None):
    stop = stop or asyncio.Event()
    settings = PublicSettings.from_environment()
    if (not config(settings)["enabled"] or not settings.account_keys
            or not settings.state_hmac_key or not settings.enabled_providers):
        raise RuntimeError("letters unavailable")
    if not settings.database_url.startswith(("postgresql://", "postgresql+psycopg://")):
        raise RuntimeError("database unavailable")
    engine = create_engine(settings.database_url, pool_size=2, max_overflow=0, pool_timeout=2, pool_pre_ping=True,
                           connect_args={"connect_timeout": 3, "options": "-c statement_timeout=5000 -c lock_timeout=2000"})
    store = AsyncPublicStore(PublicStore("", engine=engine), workers=2, queued=4)
    accounts = AccountStore(engine, KeyRing(settings.account_keys))
    http, chat = ProviderHTTPPool(), None
    apple = notification_task = heartbeat_task = None
    try:
        with accounts._begin() as db:
            for table in ("acct_letter_grant", "acct_letter_cursor", "acct_letter_inbox",
                          "acct_apns_device", "acct_apns_dispatch", "acct_apns_permit",
                          "public_proactive_attempt", "public_request_leases"):
                db.execute(text(f"SELECT 1 FROM {table} LIMIT 0"))
        if check:
            return
        chat = PublicChatService(Settings.from_environment(), settings, provider_client=http)
        service = proactive_message.ProactiveMessageService(settings, chat, None, http)
        apple = Apple.configured()
        worker = LetterWorker(settings, accounts, store, service, notify=apple is not None)
        notifier = Notifier(settings, accounts, store, apple)
        if not once:
            heartbeat_task = asyncio.create_task(worker.advertise())
        if apple and not once:
            notification_task = asyncio.create_task(notifier.run())
        next_reconcile = 0
        while not stop.is_set():
            try:
                now = asyncio.get_running_loop().time()
                if now >= next_reconcile:
                    await store.run(worker.reconcile)
                    next_reconcile = now + 60
                busy = await worker.run_once()
            except Exception:
                if once:
                    raise
                LOG.warning("background_letter_cycle_failed")
                busy = False
            if once:
                for _ in range(64):
                    if not await notifier.run_once():
                        break
                return
            if not busy:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=POLL_SECONDS)
                except TimeoutError:
                    pass
    finally:
        for task in (heartbeat_task, notification_task):
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        if apple:
            await apple.transport.aclose()
        await store.close()
        await http.close()
        if chat is not None:
            chat.close()
        engine.dispose()


async def _entry(args):
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    try:
        loop.add_signal_handler(signal.SIGTERM, stop.set)
    except NotImplementedError:  # Windows event loops have no POSIX signal support.
        await serve(once=args.once, check=args.check, stop=stop)
    else:
        try:
            await serve(once=args.once, check=args.check, stop=stop)
        finally:
            loop.remove_signal_handler(signal.SIGTERM)


def main():
    parser = argparse.ArgumentParser(description="Run the isolated 小吉终端 letter worker")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="check settings and schema without scheduling work")
    mode.add_argument("--once", action="store_true", help="process at most one due grant and exit")
    args = parser.parse_args()
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    try:
        asyncio.run(_entry(args))
    except KeyboardInterrupt:
        return 0
    except Exception:
        print("background_letter_worker_unavailable", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
