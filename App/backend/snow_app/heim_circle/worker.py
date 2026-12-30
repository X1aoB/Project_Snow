"""Run with python -m backend.snow_app.heim_circle.worker. No HTTP listener or push channel."""
from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
from functools import partial

from sqlalchemy import create_engine, text

from ..accounts.hosted_letters import locked
from ..accounts.keys import KeyRing
from ..accounts.store import AccountError, AccountStore, Session
from ..async_store import AsyncPublicStore
from ..config import PublicSettings, Settings
from ..proactive_message import ProactiveMessageService
from ..public_providers import ProviderHTTPPool, provider_spec, relay_provider_spec
from ..public_service import PublicChatService
from ..public_store import PublicStore, PublicStoreUnavailable, RateLimitExceeded
from . import auto_grants as grants
from .auto import Automation, Credential
from .contracts import Line
from .sealing import unseal
from .store import Feed

LOG = logging.getLogger("snow.heim")
POLL_SECONDS = 15


class HeimWorker:
    def __init__(self, settings, accounts, store, service):
        self.settings, self.accounts, self.store = settings, accounts, store
        self.auto = Automation(settings, accounts, store.store, service, store.run)

    def claim_due(self):
        # Lease planning only. A charged operation instead has an irreversible
        # request id, and never goes back on this queue when the lease expires.
        now = self.accounts.now_ms()
        with self.accounts._begin() as db:
            skip = " FOR UPDATE SKIP LOCKED" if db.dialect.name == "postgresql" else ""
            return db.execute(text("""UPDATE acct_heim_auto SET next_ms=:later WHERE account_id=(
                SELECT account_id FROM acct_heim_auto WHERE next_ms<=:now AND invalidated=0
                ORDER BY next_ms,account_id LIMIT 1""" + skip + ") RETURNING account_id,grant_id"),
                {"now": now, "later": now + 60_000}).first()

    def prepare(self, due):
        with self.accounts._begin() as db:
            owner = db.execute(text("""SELECT * FROM acct_account WHERE account_id=:id""" + locked(db)),
                               {"id": due.account_id}).mappings().first()
            row = db.execute(text("""SELECT * FROM acct_heim_auto WHERE account_id=:a AND grant_id=:id"""
                                  + locked(db)), {"a": due.account_id, "id": due.grant_id}).mappings().first()
            if not row or not owner or owner["status"] != "active":
                return None
            grant = unseal(self.accounts.keys, "auto", row)
            if not (grant["enabled"] and grant["background"] and grant["hosted"]):
                return None
            subject = self.accounts.keys.open("subject", due.account_id, owner["key_id"],
                                              owner["subject_cipher"]).decode()
            session = Session(grant["session_id"], due.account_id, subject, False, False, False)
            feed = Feed(db, self.accounts, session)
            job, _ = self.auto.select(feed, None, due.grant_id)
            if not job:
                return None
            return session, job, Line(provider=grant["provider"], model=grant["model"],
                                      credential="acct1." + grant["line_id"])

    async def credentials(self, session, job):
        grant = job.grant
        claims = await self.store.run(self.accounts.open_line, session.account_id, grant["line_id"])
        if claims.get("provider") != grant["provider"] or not claims.get("api_key"):
            raise AccountError("line_expired")
        spec = provider_spec(grant["provider"], self.settings.enabled_providers)
        if spec.provider_id == "relay":
            if not claims.get("relay_base"):
                raise AccountError("line_expired")
            spec = relay_provider_spec(claims["relay_base"])
        return Credential(spec, claims["api_key"], None, int(claims["exp"]) * 1000)

    def postpone(self, due, until):
        with self.accounts._begin() as db:
            db.execute(text("""UPDATE acct_heim_auto SET next_ms=:later
                WHERE account_id=:a AND grant_id=:id AND next_ms IS NOT NULL"""),
                {"a": due.account_id, "id": due.grant_id, "later": int(until.timestamp() * 1000)})

    async def run_once(self):
        if not grants.worker_enabled(self.settings):
            return False
        due = await self.store.run(self.claim_due)
        if not due:
            return False
        prepared = await self.store.run(self.prepare, due)
        if prepared:
            session, job, payload = prepared
            try:
                await self.auto.execute(session, job, payload, partial(self.credentials, session, job))
            except RateLimitExceeded as exc:
                if exc.reset_at:
                    await self.store.run(self.postpone, due, exc.reset_at)
        return True

    async def advertise(self):
        while True:
            try:
                await self.store.run(grants.heartbeat, self.settings, self.accounts)
            except PublicStoreUnavailable:
                LOG.warning("heim_worker_heartbeat_unavailable")
            await asyncio.sleep(POLL_SECONDS)


async def serve(*, once=False, check=False, stop=None):
    stop = stop or asyncio.Event()
    settings = PublicSettings.from_environment()
    if (not grants.worker_enabled(settings) or not settings.account_keys
            or not settings.state_hmac_key or not settings.enabled_providers):
        raise RuntimeError("heim worker unavailable")
    if not settings.database_url.startswith(("postgresql://", "postgresql+psycopg://")):
        raise RuntimeError("database unavailable")
    engine = create_engine(settings.database_url, pool_size=2, max_overflow=0, pool_timeout=2,
                           pool_pre_ping=True, connect_args={"connect_timeout": 3,
                           "options": "-c statement_timeout=5000 -c lock_timeout=2000"})
    store = AsyncPublicStore(PublicStore("", engine=engine), workers=2, queued=4)
    accounts = AccountStore(engine, KeyRing(settings.account_keys))
    http, chat, heartbeat = ProviderHTTPPool(), None, None

    try:
        with accounts._begin() as db:
            for table in ("acct_heim_auto", "acct_heim_schedule", "acct_heim_auto_call",
                          "acct_heim_entry", "acct_heim_request", "acct_heim_notice", "acct_heim_auto_post",
                          "acct_heim_favorite", "acct_heim_player_post", "acct_heim_grace",
                          "acct_heim_legacy_post",
                          "acct_session", "acct_account", "acct_line", "acct_consent", "public_verification",
                          "public_rate_limit", "acct_heim_cursor"):
                db.execute(text(f"SELECT 1 FROM {table} LIMIT 0"))
        if check:
            return
        chat = PublicChatService(Settings.from_environment(), settings, provider_client=http)
        service = ProactiveMessageService(settings, chat, None, http)
        worker = HeimWorker(settings, accounts, store, service)
        if not once:
            heartbeat = asyncio.create_task(worker.advertise())
        while not stop.is_set():
            try:
                busy = await worker.run_once()
            except Exception:
                if once:
                    raise
                LOG.warning("heim_worker_cycle_failed")
                busy = False
            if once:
                return
            if not busy:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=POLL_SECONDS)
                except TimeoutError:
                    pass
    finally:
        if heartbeat:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
        await store.close()
        await http.close()
        if chat:
            chat.close()
        engine.dispose()


async def _entry(args):
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    try:
        loop.add_signal_handler(signal.SIGTERM, stop.set)
    except NotImplementedError:
        await serve(once=args.once, check=args.check, stop=stop)
    else:
        try:
            await serve(once=args.once, check=args.check, stop=stop)
        finally:
            loop.remove_signal_handler(signal.SIGTERM)


def main():
    parser = argparse.ArgumentParser(description="Small, separate hosted Heim worker")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="verify settings and schema without generating")
    mode.add_argument("--once", action="store_true", help="process one due grant and exit")
    args = parser.parse_args()
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    try:
        asyncio.run(_entry(args))
    except KeyboardInterrupt:
        return 0
    except Exception:
        print("heim_worker_unavailable", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
