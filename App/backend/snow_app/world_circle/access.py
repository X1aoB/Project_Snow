"""One visibility rule for every public projection and interaction, including indirect replies."""
from __future__ import annotations

from uuid import uuid4

from sqlalchemy import bindparam, text

from ..accounts.routes import problem
from ..accounts.store import DAY_MS, AccountStore, Session
from .retention import RETENTION_MS, live_post
from .sealing import seal, unseal

# Rolling per-minute and per-day budgets persist across devices and deletions.
BUDGETS = {
    "profile": (3, 10), "post": (3, 30), "comment": (10, 200), "like": (30, 500),
    "block": (20, 200), "report": (4, 20), "appeal": (4, 20),
}


def visible_player(identifier):
    # All identifiers in these fragments are code constants. No interpolated input.
    return f"""EXISTS (
        SELECT 1 FROM acct_world_player person JOIN acct_account a ON a.account_id=person.account_id
        WHERE person.player_id={identifier} AND a.status='active'
        AND NOT EXISTS (SELECT 1 FROM acct_world_block b
            WHERE (b.player_id=:viewer AND b.target_id={identifier})
               OR (b.player_id={identifier} AND b.target_id=:viewer)))"""


def visible(entry, *, root=None):
    # Every entry creates a path to itself and to each ancestor atomically.
    # Never leak the ID or text of an inaccessible parent via an unblocked child.
    live = f"{root}.created_ms>:world_cutoff" if root else live_post(f"{entry}.post_id")
    return f"""{live}
        AND EXISTS (SELECT 1 FROM acct_world_path own
                        WHERE own.entry_id={entry}.entry_id AND own.ancestor_id={entry}.entry_id)
        AND NOT EXISTS (
            SELECT 1 FROM acct_world_path path JOIN acct_world_entry node ON node.entry_id=path.ancestor_id
            WHERE path.entry_id={entry}.entry_id AND (
                NOT {visible_player("node.player_id")}
                OR EXISTS (SELECT 1 FROM acct_world_case review
                    WHERE review.entry_id=node.entry_id AND review.status IN ('removed','appealing','upheld'))
            ))"""


PROFILE_FIELDS = """p.player_id AS public_id, p.account_id AS owner_id,
                    p.key_id AS profile_key, p.payload_cipher AS profile_cipher"""
TITLE_FIELDS = """t.key_id AS title_key, t.payload_cipher AS title_cipher"""
NOTICE_FROM = f"""FROM acct_world_notice n
    JOIN acct_world_entry e ON e.entry_id=n.entry_id
    JOIN acct_world_entry root ON root.entry_id=e.post_id
    JOIN acct_world_player p ON p.player_id=n.actor_id
    WHERE n.player_id=:viewer AND {visible("e", root="root")} AND {visible_player("n.actor_id")}"""


class Database:
    """Used by both the public surface and the separate private review API."""

    def __init__(self, db, accounts: AccountStore, *, write: bool):
        self.db, self.keys = db, accounts.keys
        self.player = ""
        # A cursor must not skip an earlier uncommitted insert. Serialize only
        # world mutations until commit, including checks against blocks and
        # moderation. Reads, other features and account maintenance do not take it.
        if write:
            self.seq = self.db.execute(text("""INSERT INTO acct_world_cursor (singleton,seq) VALUES (1,1)
                ON CONFLICT (singleton) DO UPDATE SET seq=acct_world_cursor.seq+1
                RETURNING seq""")).scalar_one()
        # The session and every projection in this operation use one server
        # timestamp, sampled after any wait for the world write cursor.
        self.now = accounts.now_ms()

    def query(self, sql, **params):
        statement = text(sql)
        if "ids" in params:
            statement = statement.bindparams(bindparam("ids", expanding=True))
        return self.db.execute(statement, {**params, "viewer": self.player,
                                           "world_cutoff": self.now - RETENTION_MS})

    def insert(self, kind, payload, **fields):
        row = {**fields, "key_id": self.keys.current}
        row["payload_cipher"] = seal(self.keys, kind, row, payload)
        statement = f"INSERT INTO acct_world_{kind} ({','.join(row)}) VALUES (:{',:'.join(row)})"
        self.db.execute(text(statement), row)

    def profile_view(self, row):
        player = {"player_id": row["public_id"], "account_id": row["owner_id"],
                  "key_id": row["profile_key"], "payload_cipher": row["profile_cipher"]}
        return {"player_id": row["public_id"], "nickname": unseal(self.keys, "player", player)}

    def title(self, row, body):
        if row["title_key"] is None:
            return body.strip().splitlines()[0][:80] if body.strip() else ""
        return unseal(self.keys, "title", {"entry_id": row["post_id"], "key_id": row["title_key"],
                                            "payload_cipher": row["title_cipher"]})

    def page(self, payload, sql, alias, view, **params):
        sql += f" AND {alias}.seq<:before ORDER BY {alias}.seq DESC LIMIT :n"
        rows = self.query(sql, before=payload.before or 2**53, n=payload.limit + 1, **params).mappings().all()
        next_before = rows[payload.limit - 1]["seq"] if len(rows) > payload.limit else None
        return {"items": [view(row) for row in rows[:payload.limit]], "next_before": next_before}


class Viewer(Database):
    def __init__(self, db, accounts: AccountStore, session: Session, *, write: bool):
        # Follow the same account-then-session lock order as sign-out and
        # recheck the exact cookie session in the transaction using it.
        lock = " FOR UPDATE" if db.dialect.name == "postgresql" else ""
        owner = db.execute(text("SELECT status FROM acct_account WHERE account_id=:a" + lock),
                           {"a": session.account_id}).first()
        login = db.execute(text("""SELECT expires_ms FROM acct_session
            WHERE account_id=:a AND session_id=:s""" + lock),
            {"a": session.account_id, "s": session.session_id}).first()
        if not owner or owner.status != "active" or not login:
            raise problem("session_expired", 401)
        super().__init__(db, accounts, write=write)
        if login.expires_ms <= self.now:  # Include time spent waiting for an earlier write to commit.
            raise problem("session_expired", 401)
        self.account = session.account_id
        row = self.query(f"SELECT {PROFILE_FIELDS} FROM acct_world_player p WHERE p.account_id=:a",
                         a=self.account).mappings().first()
        self.me = self.profile_view(row) if row else None
        self.player = self.me["player_id"] if self.me else ""

    def result(self, fields):
        unread = 0
        if self.player:
            unread = self.query("SELECT COUNT(*) " + NOTICE_FROM + " AND n.read_ms IS NULL").scalar_one()
        return {**fields, "me": self.me, "unread": unread, "server_ms": self.now}

    def target(self, post_id, comment_id=None):
        # A purge that starts after this interaction's admission may see a
        # later server time. Pin its root until all dependent writes finish.
        lock = " FOR KEY SHARE OF root" if self.db.dialect.name == "postgresql" else ""
        row = self.query(f"""SELECT e.* FROM acct_world_entry e
            JOIN acct_world_entry root ON root.entry_id=e.post_id
            WHERE e.post_id=:post AND e.entry_id=:id AND {visible("e", root="root")}{lock}""",
            post=post_id, id=comment_id or post_id).mappings().first()
        if not row:
            raise problem("world_entry_missing", 404)
        return row

    def record_action(self, operation, request_id=None, receipt=None):
        # This counter is local to the square. No model usage, wallet or chat quota.
        minute, day = BUDGETS[operation]
        self.query("""DELETE FROM acct_world_action
            WHERE player_id=:viewer AND operation=:op AND key_id IS NULL AND created_ms<=:past""",
            op=operation, past=self.now - DAY_MS)
        counts = self.query("""SELECT COUNT(*) AS daily,
            COUNT(CASE WHEN created_ms>:minute THEN 1 END) AS burst
            FROM acct_world_action WHERE player_id=:viewer AND operation=:op AND created_ms>:past""",
            op=operation, past=self.now - DAY_MS, minute=self.now - 60_000).one()
        if counts.daily >= day or counts.burst >= minute:
            raise problem("world_rate_limit", 429)
        if request_id:
            self.insert("action", receipt, player_id=self.player, action_id=request_id,
                        operation=operation, created_ms=self.now)
        else:
            self.query("""INSERT INTO acct_world_action (player_id,action_id,operation,created_ms)
                VALUES (:viewer,:id,:op,:now)""", id=uuid4().hex, op=operation, now=self.now)
