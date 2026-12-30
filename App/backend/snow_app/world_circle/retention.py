"""Post lifetime is independent of activity, moderation, and the maintenance schedule."""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Connection

from ..accounts.store import DAY_MS

RETENTION_MS = 30 * DAY_MS
MAX_BATCH = 100


def live_post(identifier: str) -> str:
    """SQL fragment for an internal post ID expression, never request text."""
    return f"""EXISTS (SELECT 1 FROM acct_world_entry live_root
        WHERE live_root.entry_id={identifier} AND live_root.created_ms>:world_cutoff)"""


def purge(db: Connection, now_ms: int, limit: int) -> int:
    """Delete one bounded batch, using the maintenance worker's trusted clock.

    The caller owns the transaction. Lock only selected roots and skip in-flight
    interactions. Foreign keys cascade to titles, replies, likes, notices and
    reports, but never to publication receipts or independent sanctions.
    """
    if type(now_ms) is not int or type(limit) is not int or limit < 0:
        raise ValueError("Expected integer server time and a non-negative purge limit")
    if not limit:
        return 0
    lock = " FOR UPDATE SKIP LOCKED" if db.dialect.name == "postgresql" else ""
    # Materialize once. Lead with DELETE so sqlite3 in legacy transaction
    # mode starts the caller's transaction even if this is its first write.
    deleted = db.execute(text(f"""
        DELETE FROM acct_world_entry WHERE entry_id IN (
            WITH due AS MATERIALIZED (
                SELECT entry_id FROM acct_world_entry
                WHERE entry_id=post_id AND created_ms<=:cutoff
                ORDER BY created_ms,entry_id LIMIT :n{lock}
            )
            SELECT entry_id FROM due
        )
        RETURNING entry_id"""), {"cutoff": now_ms - RETENTION_MS, "n": min(limit, MAX_BATCH)})
    return len(deleted.all())
