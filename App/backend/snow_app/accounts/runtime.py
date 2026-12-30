"""Threads, connections and upkeep for accounts, kept apart from conversations."""
from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from importlib import import_module
from typing import Any

from sqlalchemy import create_engine, inspect, text

from ..async_store import AsyncPublicStore
from ..public_store import PublicStoreUnavailable

LOGGER = logging.getLogger("snow.public")
UPKEEP_SECONDS = 15 * 60
# Any constant works; it only has to be the same in every worker process.
_UPKEEP_LOCK = 0x534E4F57
_REVISIONS = ("20261207_0014_accounts_v1", "20261207_0015_chat_sync_v1", "20261213_0018_voice_collection",
              "20261216_0019_voice_settings", "20261216_0020_group_speech",
              "20261226_0021_background_letters", "20261226_0022_heim_circle",
              "20261226_0023_world_circle", "20261226_0024_apns_permits",
              "20261228_0025_heim_auto", "20261228_0026_world_forum",
              "20261228_0027_circle_retention", "20261229_0028_heim_grace",
              "20261229_0029_world_review", "20261230_0030_world_mode")


def create_local_schema(engine) -> None:
    """Tables for a local preview or a test database. Production only ever uses the migrations."""
    if engine.dialect.name == "sqlite":
        # The preview StaticPool keeps this one connection. As on PostgreSQL,
        # ending a login must cascade to its devices and letter authorization.
        with engine.connect() as db:
            db.exec_driver_sql("PRAGMA foreign_keys=ON")
    for name in _REVISIONS:
        statements = import_module("migrations.versions." + name).STATEMENTS
        table = statements[0].split()[2]
        with engine.begin() as db:
            if not inspect(db).has_table(table):
                for statement in statements:
                    db.execute(text(statement))


def expire_posts(accounts, purge: Callable[..., int], table: str, **options) -> int:
    """Called under the existing upkeep lock. Keep each cascade transaction small."""
    now = accounts.now_ms()
    deleted = 0
    for _ in range(8):
        with accounts._begin() as db:
            if not deleted and not inspect(db).has_table(table):
                # The accounts-only recovery app can still be on the older schema.
                return 0
            count = purge(db, now, 100, **options)
        deleted += count
        if count < 100:
            break
    return deleted


class AccountRuntime:
    """A flood of sign-ins fills this small queue and is refused; it cannot take the chat store's threads."""

    def __init__(self, async_store: AsyncPublicStore, database_url: str = "", *, workers: int = 2, queued: int = 16):
        shared = async_store.store.engine
        if shared is None:
            raise ValueError("accounts need the public database")
        self._shared, self._owned = async_store, None
        self._executor: ThreadPoolExecutor | None = None
        if shared.dialect.name != "sqlite":
            self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="snow-account")
            self._capacity = threading.BoundedSemaphore(workers + queued)
            if database_url:
                self._owned = create_engine(
                    database_url, pool_pre_ping=True, pool_size=workers, max_overflow=0, pool_timeout=2,
                    connect_args={"connect_timeout": 3, "options": "-c statement_timeout=5000 -c lock_timeout=2000"})
        self.engine = self._owned or shared

    async def run(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        if self._executor is None:  # one SQLite connection: take turns with the public store
            return await self._shared.run(function, *args, **kwargs)
        if not self._capacity.acquire(blocking=False):
            raise PublicStoreUnavailable("account capacity exhausted")
        try:
            future = self._executor.submit(partial(function, *args, **kwargs))
        except BaseException:
            self._capacity.release()
            raise
        future.add_done_callback(lambda _: self._capacity.release())
        completion = asyncio.wrap_future(future)
        completion.add_done_callback(lambda done: None if done.cancelled() else done.exception())
        return await asyncio.shield(completion)

    def exclusively(self, work: Callable[[], Any]) -> bool:
        """Run upkeep in one process at a time."""
        if self.engine.dialect.name == "sqlite":
            work()
            return True
        with self.engine.connect() as db:
            if not db.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": _UPKEEP_LOCK}).scalar_one():
                return False
            try:
                work()
            finally:
                db.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": _UPKEEP_LOCK})
        return True

    async def upkeep(self, work: Callable[[], Any]) -> None:
        while True:
            await asyncio.sleep(UPKEEP_SECONDS)
            try:
                await self.run(self.exclusively, work)
            except Exception:  # noqa: BLE001 - the next round tries again; the message may hold values
                LOGGER.warning("public_account_upkeep_failed")

    async def close(self) -> None:
        if self._executor is not None:
            await asyncio.to_thread(self._executor.shutdown, wait=True, cancel_futures=False)
        if self._owned is not None:
            self._owned.dispose()
