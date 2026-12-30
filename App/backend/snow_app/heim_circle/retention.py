"""Rolling root lifetimes. A favorite belongs to one account and never extends a player post."""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import bindparam, text

from ..accounts.store import DAY_MS
from .sealing import unseal

CHARACTER_MS = 7 * DAY_MS
PLAYER_MS = 30 * DAY_MS
MAX_BATCH = 100

# Before 0027 a non-automatic root's author existed only inside the authenticated
# entry. Never assume an unclassified historical post was written by a character.
_CANDIDATES = """
    FROM acct_heim_entry e
    LEFT JOIN acct_heim_favorite f ON f.account_id=e.account_id AND f.post_id=e.post_id
    LEFT JOIN acct_heim_player_post m ON m.account_id=e.account_id AND m.post_id=e.post_id
    LEFT JOIN acct_heim_auto_post p ON p.account_id=e.account_id AND p.post_id=e.post_id
    LEFT JOIN acct_heim_legacy_post l ON l.account_id=e.account_id AND l.post_id=e.post_id
"""
_DUE = """
    WHERE e.entry_id=e.post_id AND f.post_id IS NULL AND (
        (m.player IS NULL AND p.post_id IS NULL AND :resolve=1 AND (:eager=1 OR e.created_ms<=:week))
        OR (e.created_ms<=:month AND (m.player=1 OR :protected=0))
        OR (e.created_ms<=:week AND (p.post_id IS NOT NULL OR m.player=0)
            AND (l.post_id IS NULL OR :protected=0))
    )
"""


def grace_deadline(db):
    """One site-wide, owner-started window. An empty table means 'hold legacy roots'."""
    start = db.execute(text("SELECT started_ms FROM acct_heim_grace WHERE singleton=1")).scalar_one_or_none()
    return None if start is None else start + CHARACTER_MS


def expires(created_ms, player, favorite, *, legacy=False, deadline=None):
    if player:
        return created_ms + PLAYER_MS
    if favorite or (legacy and deadline is None):
        return None
    return max(created_ms + CHARACTER_MS, deadline) if legacy else created_ms + CHARACTER_MS


def mark(db, account, post_id, player):
    db.execute(text("""INSERT INTO acct_heim_player_post (account_id,post_id,player)
        VALUES (:a,:id,:player) ON CONFLICT (account_id,post_id) DO NOTHING"""),
        dict(a=account, id=post_id, player=int(player)))


def _bounds(now_ms, keys, deadline, *, reading=False):
    protected = deadline is None or now_ms < deadline
    # Resolve even young legacy roots on first read so that the historical
    # list and all associated notices see the same author and expiry.
    return dict(week=now_ms - CHARACTER_MS, month=now_ms - PLAYER_MS, resolve=int(keys is not None),
                protected=int(protected), eager=int(reading and protected))


def expire_account(db, account, now_ms, keys, ids=None, *, deadline):
    """The caller holds the owner lock. Recheck favorites here, even after SKIP LOCKED."""
    values = dict(a=account, **_bounds(now_ms, keys, deadline, reading=ids is None))
    sql = ("SELECT e.*,m.player,p.post_id AS automatic,l.post_id AS legacy" + _CANDIDATES + _DUE +
           " AND e.account_id=:a")
    if ids is None:
        stmt = text(sql)
    else:
        stmt = text(sql + " AND e.entry_id IN :ids").bindparams(bindparam("ids", expanding=True))
        values["ids"] = ids
    rows = db.execute(stmt, values).mappings().all()
    expired = []
    for row in rows:
        if (row["automatic"] is None and row["player"] is None
                and (values["protected"] or row["created_ms"] > values["month"])):
            player = not unseal(keys, "entry", row)["character_id"]
            if (player and row["created_ms"] > values["month"]) or (not player and values["protected"]):
                mark(db, account, row["post_id"], player)
                # Old writers can still run after expansion. New writers
                # always set either the manual or automatic marker atomically.
                if not player and row["legacy"] is None:
                    db.execute(text("""INSERT INTO acct_heim_legacy_post (account_id,post_id)
                        VALUES (:a,:id) ON CONFLICT (account_id,post_id) DO NOTHING"""),
                        dict(a=account, id=row["post_id"]))
                continue
        expired.append(row["entry_id"])
    # Root FKs cascade through replies, reminders, and pending actions. Sealed
    # request and billing rows intentionally have no FK to their former target.
    deleted = 0
    for start in range(0, len(expired), MAX_BATCH):
        delete = text("""DELETE FROM acct_heim_entry WHERE account_id=:a AND post_id=entry_id
            AND entry_id IN :ids""").bindparams(bindparam("ids", expanding=True))
        deleted += db.execute(delete, dict(a=account, ids=expired[start:start + MAX_BATCH])).rowcount
    return deleted


def purge(db, now_ms, limit, *, keys=None) -> int:
    """Run one bounded batch in the caller's transaction. Return deleted roots only."""
    if limit <= 0:
        return 0
    deadline = grace_deadline(db)
    lock = " FOR UPDATE OF owner SKIP LOCKED" if db.dialect.name == "postgresql" else ""
    stmt = text("SELECT e.account_id,e.entry_id" + _CANDIDATES +
                " JOIN acct_account owner ON owner.account_id=e.account_id" + _DUE +
                " ORDER BY e.created_ms,e.account_id,e.entry_id LIMIT :n" + lock)
    groups = defaultdict(list)
    for account, entry in db.execute(stmt, dict(n=min(limit, MAX_BATCH), **_bounds(now_ms, keys, deadline))):
        groups[account].append(entry)
    return sum(expire_account(db, account, now_ms, keys, ids, deadline=deadline)
               for account, ids in groups.items())
