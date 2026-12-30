"""One short transaction per operation. No model or asynchronous work runs under the account lock."""
from __future__ import annotations

import hashlib
from uuid import uuid4

from sqlalchemy import bindparam, text

from ..accounts.hosted_letters import require_session
from ..accounts.routes import problem
from ..accounts.store import DAY_MS, AccountStore, Session
from . import contracts as api
from . import retention
from .sealing import seal, unseal

PLAYER = ""  # The unique human in this account. Never a submitted name or a user ID.
POST_LIMIT = 500
AUTO_LIMIT = 200
COMMENT_LIMIT = 100
DAILY = {"post": 100, "comment": 400, "generate": 20}


def transact(accounts: AccountStore, session: Session, operation, *args):
    with accounts._begin() as db:
        # Locks the account first and rechecks that this exact session is
        # live. Also serializes two devices editing a post or claiming work.
        require_session(db, accounts, session)
        return operation(Feed(db, accounts, session), *args)


def fingerprint(payload) -> str:
    # The digest itself stays inside the encrypted record. A fresh credential
    # may recover the same operation, never initiate it a second time.
    return hashlib.sha256(payload.model_dump_json(exclude={"credential"}).encode()).hexdigest()


class Feed:
    def __init__(self, db, accounts: AccountStore, session: Session):
        self.db, self.keys, self.session = db, accounts.keys, session
        self.account, self.now = session.account_id, accounts.now_ms()
        self._checked = False
        self.legacy = set()
        self.deadline = None

    def current(self):
        # The locked account is the unit of cleanup. Delay this until the first
        # content read so disabled deployments can still look up costs alone.
        if not self._checked:
            self.deadline = retention.grace_deadline(self.db)
            retention.expire_account(self.db, self.account, self.now, self.keys, deadline=self.deadline)
            if self.deadline is None or self.now < self.deadline:
                # One snapshot for lists, detail, interactions and notifications.
                # Never count a player root in the historical character list.
                self.legacy = set(self.query("""SELECT l.post_id FROM acct_heim_legacy_post l
                    LEFT JOIN acct_heim_player_post m ON m.account_id=l.account_id AND m.post_id=l.post_id
                    WHERE l.account_id=:a AND (m.player IS NULL OR m.player=0)""").scalars())
            self._checked = True

    def query(self, sql, **values):
        statement = text(sql)
        if "ids" in values:
            statement = statement.bindparams(bindparam("ids", expanding=True))
        return self.db.execute(statement, {"a": self.account, **values})

    def _sequence(self):
        return self.query("""INSERT INTO acct_heim_cursor (account_id, seq) VALUES (:a,1)
            ON CONFLICT (account_id) DO UPDATE SET seq=acct_heim_cursor.seq+1 RETURNING seq""").scalar_one()

    def _insert(self, kind, payload, **fields):
        # Column names are fixed by the writers. All inputs are bound.
        row = {"account_id": self.account, **fields, "key_id": self.keys.current}
        row["payload_cipher"] = seal(self.keys, kind, row, payload)
        insert = f"INSERT INTO acct_heim_{kind} ({','.join(row)}) VALUES (:{',:'.join(row)})"
        self.db.execute(text(insert), row)

    def result(self, **fields):
        self.current()
        unread = self.query(
            "SELECT COUNT(*) FROM acct_heim_notice WHERE account_id=:a AND read_ms IS NULL"
        ).scalar_one()
        return {**fields, "unread": unread, "server_ms": self.now}

    def target(self, post_id, comment_id=None):
        self.current()
        if comment_id != post_id:
            row = self.query(
                "SELECT * FROM acct_heim_entry WHERE account_id=:a AND post_id=:post AND entry_id=:id",
                post=post_id, id=comment_id or post_id,
            ).mappings().first()
            if row:
                return row
        raise problem("heim_entry_missing", 404)

    def _view(self, row):
        body = unseal(self.keys, "entry", row)
        actor, likes = body["character_id"], body["likes"]
        result = {"author": "character" if actor else "player", "character_id": actor, "text": body["text"],
                  "created_ms": row["created_ms"], "like_count": len(likes), "liked": PLAYER in likes,
                  "liked_by": sorted(name for name in likes if name)}
        if row["entry_id"] == row["post_id"]:
            saved = row["saved_post"] if "saved_post" in row else self.query(
                "SELECT post_id FROM acct_heim_favorite WHERE account_id=:a AND post_id=:post",
                post=row["post_id"]).scalar()
            favorite = bool(saved and actor)
            legacy = bool(actor and not favorite and row["post_id"] in self.legacy)
            expiry = retention.expires(row["created_ms"], not actor, favorite,
                                       legacy=legacy, deadline=self.deadline)
            # A pending cutover has no known end yet. Older clients reserve
            # an explicit null for a favorite and accept a missing deadline.
            return {**result, "post_id": row["post_id"], "favorite": favorite,
                    **({"legacy": True} if legacy else {}),
                    **({} if legacy and expiry is None else {"expires_ms": expiry})}
        return {**result, "comment_id": row["entry_id"], "reply_to": row["reply_to"]}

    def tree(self, post_id):
        self.current()
        rows = self.query("""SELECT * FROM acct_heim_entry WHERE account_id=:a AND post_id=:post
                          ORDER BY CASE WHEN entry_id=post_id THEN 0 ELSE 1 END,created_ms,seq""",
                          post=post_id).mappings().all()
        if not rows or rows[0]["entry_id"] != post_id:
            return None
        comments = [self._view(row) for row in rows[1:]]
        return {**self._view(rows[0]), "comment_count": len(comments), "comments": comments}

    def detail(self, payload: api.Detail):
        post = self.tree(payload.post_id)
        if post is None:
            raise problem("heim_entry_missing", 404)
        return self.result(post=post)

    def _page(self, payload, sql, view):
        rows = self.query(sql, before=payload.before or 2**53, n=payload.limit + 1).mappings().all()
        next_before = rows[payload.limit - 1]["seq"] if len(rows) > payload.limit else None
        return self.result(items=[view(row) for row in rows[:payload.limit]], next_before=next_before)

    def feed(self, payload: api.Page):
        self.current()
        legacy_only = getattr(payload, "legacy_only", False)
        if legacy_only and not self.legacy:
            return self.result(items=[], next_before=None)
        # The numeric v1 cursor is still the root's sequence. With backfills
        # sequence alone cannot order a page. Remember the timestamp of each
        # issued boundary so a deleted root does not break a reader's cursor.
        before = payload.before or 2**53
        stamp = None
        if payload.before:
            stamp = self.query("""SELECT created_ms FROM acct_heim_page
                WHERE account_id=:a AND seq=:seq UNION ALL
                SELECT created_ms FROM acct_heim_entry
                WHERE account_id=:a AND seq=:seq AND entry_id=post_id LIMIT 1""",
                seq=before).scalar()
        if legacy_only:
            scope = "f.post_id IS NULL AND p.post_id IN :ids"
            bounds = dict(ids=sorted(self.legacy))
        elif getattr(payload, "favorites_only", False):
            scope, bounds = "f.post_id IS NOT NULL", {}
        else:
            scope, bounds = "p.created_ms>:cutoff", dict(cutoff=self.now-retention.PLAYER_MS)
        rows = self.query(f"""
            SELECT p.*, f.post_id AS saved_post,
                (SELECT COUNT(*) FROM acct_heim_entry c WHERE c.account_id=p.account_id
                AND c.post_id=p.post_id AND c.entry_id<>c.post_id) AS comment_count
            FROM acct_heim_entry p
            LEFT JOIN acct_heim_favorite f ON f.account_id=p.account_id AND f.post_id=p.post_id
            WHERE p.account_id=:a AND p.entry_id=p.post_id AND {scope}
                AND ((:known=0 AND p.seq<:before) OR (:known=1 AND
                    (p.created_ms<:ms OR (p.created_ms=:ms AND p.seq<:before))))
            ORDER BY p.created_ms DESC,p.seq DESC LIMIT :n""",
            known=int(stamp is not None), ms=stamp or 0, before=before, n=payload.limit+1,
            **bounds).mappings().all()
        cursor = None
        if len(rows) > payload.limit:
            boundary = rows[payload.limit-1]
            cursor = boundary["seq"]
            self.query("DELETE FROM acct_heim_page WHERE account_id=:a AND expires_ms<=:now", now=self.now)
            self.query("""INSERT INTO acct_heim_page (account_id,seq,created_ms,expires_ms)
                VALUES (:a,:seq,:ms,:until) ON CONFLICT (account_id,seq)
                DO UPDATE SET expires_ms=EXCLUDED.expires_ms""",
                seq=cursor, ms=boundary["created_ms"], until=self.now+7*DAY_MS)
        items = [{**self._view(row), "comment_count": row["comment_count"]} for row in rows[:payload.limit]]
        if items and getattr(payload, "recent_comments", False):
            by_id = {item["post_id"]: item.setdefault("recent_comments", []) for item in items}
            comments = self.query("""SELECT * FROM (
                SELECT c.*, ROW_NUMBER() OVER (PARTITION BY c.post_id ORDER BY c.created_ms DESC,
                    c.seq DESC) AS position_in_post FROM acct_heim_entry c
                WHERE c.account_id=:a AND c.post_id IN :ids AND c.entry_id<>c.post_id) ranked
                WHERE position_in_post<=3 ORDER BY created_ms,seq""", ids=list(by_id)).mappings()
            for comment in comments:
                by_id[comment["post_id"]].append(self._view(comment))
        transition = {"legacy_until_ms": self.deadline} if self.legacy else {}
        return self.result(items=items, next_before=cursor, **transition)

    def notifications(self, payload: api.Page):
        self.current()

        def view(row):
            player = row["player"]
            if player is None and not row["automatic"]:
                # A pre-0027 manual root may still be younger than one week.
                player = not unseal(self.keys, "entry", self.target(row["post_id"]))["character_id"]
                retention.mark(self.db, self.account, row["post_id"], player)
            legacy = not row["saved_post"] and row["post_id"] in self.legacy
            return {**unseal(self.keys, "notice", row), "notification_id": row["notification_id"],
                    "post_id": row["post_id"],
                    **({"legacy": True} if legacy else {}),
                    "expires_ms": retention.expires(row["root_ms"], player, row["saved_post"],
                                                    legacy=legacy, deadline=self.deadline),
                    "comment_id": row["entry_id"] if row["entry_id"] != row["post_id"] else None,
                    "created_ms": row["created_ms"], "read": row["read_ms"] is not None}

        return self._page(payload, """
            SELECT n.*, e.post_id, r.created_ms AS root_ms, f.post_id AS saved_post,
                m.player, p.post_id AS automatic FROM acct_heim_notice n JOIN acct_heim_entry e
                ON e.account_id=n.account_id AND e.entry_id=n.entry_id
            JOIN acct_heim_entry r ON r.account_id=n.account_id AND r.entry_id=e.post_id
            LEFT JOIN acct_heim_favorite f ON f.account_id=n.account_id AND f.post_id=e.post_id
            LEFT JOIN acct_heim_player_post m ON m.account_id=n.account_id AND m.post_id=e.post_id
            LEFT JOIN acct_heim_auto_post p ON p.account_id=n.account_id AND p.post_id=e.post_id
            WHERE n.account_id=:a AND n.seq<:before ORDER BY n.seq DESC LIMIT :n""", view)

    def read(self, payload: api.Read):
        self.current()
        ids = set(payload.notification_ids)
        changed = self.query("""UPDATE acct_heim_notice SET read_ms=COALESCE(read_ms,:now)
            WHERE account_id=:a AND notification_id IN :ids""", ids=sorted(ids), now=self.now)
        if changed.rowcount != len(ids):
            # Delete/reconnect races and foreign receipts are indistinguishable.
            raise problem("heim_notification_missing", 404)
        return self.result()

    def _notify(self, actor, kind, entry_id, created_ms):
        notice_id = str(uuid4())
        self._insert("notice", {"character_id": actor, "kind": kind}, notification_id=notice_id,
                     entry_id=entry_id, seq=self._sequence(), created_ms=created_ms)
        return notice_id

    def _like_notice(self, row, likes, existing, added, stamp):
        # Legacy entries may point at several independent notifications.
        # Preserve a single id across updates and the read state on withdrawal.
        entry_id = row["entry_id"]
        actors = [key for key in likes if key]
        notice = None
        if existing:
            notice = self.query("""SELECT * FROM acct_heim_notice WHERE account_id=:a
                AND entry_id=:entry AND notification_id IN :ids ORDER BY seq DESC LIMIT 1""",
                entry=entry_id, ids=sorted(existing)).mappings().first()
            if notice:
                unseal(self.keys, "notice", notice)
                self.query("""DELETE FROM acct_heim_notice WHERE account_id=:a AND entry_id=:entry
                    AND notification_id IN :ids""", entry=entry_id, ids=sorted(existing))
        if not actors:
            return
        uid = notice["notification_id"] if notice else str(uuid4())
        keep = notice and not added
        self._insert("notice", {"kind": "like", "character_id": actors[-1], "liked_by": actors},
                     notification_id=uid, entry_id=entry_id,
                     seq=notice["seq"] if keep else self._sequence(),
                     created_ms=notice["created_ms"] if keep else stamp,
                     read_ms=notice["read_ms"] if keep else None)
        for name in actors:
            likes[name] = uid

    def _touch(self, post_id):
        self.query("UPDATE acct_heim_auto_post SET touched=1 WHERE account_id=:a AND post_id=:post",
                   post=post_id)

    def react(self, row, actor, liked, *, created_ms=None):
        body = unseal(self.keys, "entry", row)
        likes = body["likes"]
        if (actor in likes) == liked:
            return
        existing = {uid for uid in likes.values() if uid}
        if liked:
            likes[actor] = None
            if not actor:
                self._touch(row["post_id"])
        else:
            withdrawn = likes.pop(actor)
            if withdrawn and body["character_id"]:
                self.query("""DELETE FROM acct_heim_notice WHERE account_id=:a
                    AND notification_id=:id AND entry_id=:entry""", id=withdrawn, entry=row["entry_id"])
        if actor and not body["character_id"]:
            self._like_notice(row, likes, existing, liked, self.now if created_ms is None else created_ms)
        self.query("""UPDATE acct_heim_entry SET payload_cipher=:cipher,key_id=:key
            WHERE account_id=:a AND entry_id=:id""", cipher=seal(self.keys, "entry", row, body),
            key=self.keys.current, id=row["entry_id"])

    def like(self, payload: api.Like):
        self.react(self.target(payload.post_id, payload.comment_id), PLAYER, payload.liked)
        return self.detail(payload)

    def favorite(self, payload: api.Favorite):
        row = self.target(payload.post_id)
        if not unseal(self.keys, "entry", row)["character_id"]:
            raise problem("heim_favorite_unavailable", 409)
        if payload.favorite:
            self.query("""INSERT INTO acct_heim_favorite (account_id,post_id,created_ms)
                VALUES (:a,:post,:now) ON CONFLICT (account_id,post_id) DO NOTHING""",
                post=payload.post_id, now=self.now)
        else:
            removed = self.query("DELETE FROM acct_heim_favorite WHERE account_id=:a AND post_id=:post",
                                 post=payload.post_id).rowcount
            # An old *unsaved* post can now be visible. Setting an already
            # false favorite to false must never act as a delete request.
            if removed and row["created_ms"] + retention.CHARACTER_MS <= self.now:
                self.query("DELETE FROM acct_heim_entry WHERE account_id=:a AND entry_id=:id",
                           id=payload.post_id)
                return self.result(deleted=True, post=None)
        return self.result(deleted=False, post=self.tree(payload.post_id))

    def delete(self, payload: api.Target):
        row = self.target(payload.post_id, payload.comment_id)
        self.query("DELETE FROM acct_heim_entry WHERE account_id=:a AND entry_id=:id", id=row["entry_id"])
        return self.result(deleted=True)

    def capacity(self, post_id=None, *, automatic=False):
        self.current()
        if post_id:
            count = self.query("""SELECT COUNT(*) FROM acct_heim_entry
                WHERE account_id=:a AND post_id=:post AND entry_id<>post_id""", post=post_id).scalar_one()
            if count >= COMMENT_LIMIT:
                raise problem("heim_comments_full", 409)
        elif automatic:
            protected = self.query("""SELECT COUNT(*) FROM acct_heim_auto_post p
                WHERE p.account_id=:a AND (p.touched=1 OR EXISTS (SELECT 1 FROM acct_heim_legacy_post l
                WHERE l.account_id=p.account_id AND l.post_id=p.post_id))
                AND NOT EXISTS (SELECT 1 FROM acct_heim_favorite f
                WHERE f.account_id=p.account_id AND f.post_id=p.post_id)""").scalar_one()
            if protected >= AUTO_LIMIT:
                raise problem("heim_posts_full", 409)
        else:
            count = self.query("""SELECT COUNT(*) FROM acct_heim_entry e WHERE e.account_id=:a
                AND e.entry_id=e.post_id AND NOT EXISTS (SELECT 1 FROM acct_heim_auto_post p
                WHERE p.account_id=e.account_id AND p.post_id=e.post_id)
                AND NOT EXISTS (SELECT 1 FROM acct_heim_favorite f
                WHERE f.account_id=e.account_id AND f.post_id=e.post_id)""").scalar_one()
            if count >= POST_LIMIT:
                raise problem("heim_posts_full", 409)

    def _prune(self):
        excess = self.query("""SELECT COUNT(*) FROM acct_heim_auto_post p WHERE p.account_id=:a
            AND NOT EXISTS (SELECT 1 FROM acct_heim_favorite f
                WHERE f.account_id=p.account_id AND f.post_id=p.post_id)""").scalar_one()
        excess -= AUTO_LIMIT
        if excess <= 0:
            return
        candidates = self.query("""SELECT p.post_id FROM acct_heim_auto_post p JOIN acct_heim_entry e
            ON e.account_id=p.account_id AND e.entry_id=p.post_id WHERE p.account_id=:a AND p.touched=0
            AND NOT EXISTS (SELECT 1 FROM acct_heim_legacy_post l
                WHERE l.account_id=p.account_id AND l.post_id=p.post_id)
            AND NOT EXISTS (SELECT 1 FROM acct_heim_favorite f
                WHERE f.account_id=p.account_id AND f.post_id=p.post_id)
            ORDER BY e.created_ms,e.seq""").scalars().all()
        for post_id in candidates:
            # A rolled-back application can still have added a player reaction.
            post = self.tree(post_id)
            if post["liked"] or any(c["liked"] or not c["character_id"] for c in post["comments"]):
                self._touch(post_id)
            else:
                self.query("DELETE FROM acct_heim_entry WHERE account_id=:a AND entry_id=:id",
                           id=post_id)
                excess -= 1
                if excess == 0:
                    break

    def append(self, actor, prose, post_id=None, reply_to=None, *, created_ms=None, automatic=False):
        entry_id = str(uuid4())
        stamp = self.now if created_ms is None else created_ms
        self._insert("entry", {"character_id": actor, "text": prose, "likes": {}}, entry_id=entry_id,
                     post_id=post_id or entry_id, reply_to=reply_to,
                     seq=self._sequence(), created_ms=stamp)
        if post_id and actor:
            target = unseal(self.keys, "entry", self.target(post_id, reply_to))
            if not target["character_id"]:
                self._notify(actor, "reply" if reply_to else "comment", entry_id, stamp)
        elif post_id:
            self._touch(post_id)
        elif automatic:
            self.query("INSERT INTO acct_heim_auto_post(account_id,post_id) VALUES (:a,:post)", post=entry_id)
            self._prune()
        else:
            retention.mark(self.db, self.account, entry_id, not actor)
        return entry_id

    def request(self, request_id):
        row = self.query("SELECT * FROM acct_heim_request WHERE account_id=:a AND request_id=:id",
                         id=request_id).mappings().first()
        return (row, unseal(self.keys, "request", row)) if row else (None, None)

    def remember(self, payload, operation, status, **receipt):
        count = self.query("""SELECT COUNT(*) FROM acct_heim_request r
            WHERE r.account_id=:a AND r.operation=:op AND r.started_ms>:start AND NOT EXISTS
            (SELECT 1 FROM acct_heim_auto_call c WHERE c.account_id=r.account_id
                AND c.request_id=r.request_id)""",
            op=operation, start=self.now - DAY_MS).scalar_one()
        if count >= DAILY[operation]:
            raise problem("heim_daily_limit", 429)
        self._insert("request", {"fingerprint": fingerprint(payload), **receipt},
                     request_id=payload.request_id, operation=operation, status=status, started_ms=self.now)

    def publish(self, payload: api.Post | api.Comment, automation=None):
        comment = isinstance(payload, api.Comment)
        post, reply = (payload.post_id, payload.reply_to) if comment else (None, None)
        operation = "comment" if comment else "post"
        row, previous = self.request(payload.request_id)
        if row:
            if row["operation"] != operation or previous["fingerprint"] != fingerprint(payload):
                raise problem("request_id_conflict", 409)
            post = post or previous["entry_id"]
            self.target(post, previous["entry_id"] if comment else None)
        else:
            if post:
                self.target(post, reply)
            self.capacity(post)
            entry_id = self.append(PLAYER, payload.text, post, reply)
            self.remember(payload, operation, "completed", entry_id=entry_id)
            post = post or entry_id
            if automation:
                automation.follow(self, post, entry_id if comment else None)
        return self.result(post=self.tree(post), idempotent_replay=bool(row))
