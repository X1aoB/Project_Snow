"""Player-owned posts. No provision for specifying a different actor or attaching context."""
from __future__ import annotations

import hashlib
import secrets
from uuid import uuid4

from ..accounts.routes import problem
from ..content_filter import load_filter
from . import contracts as api
from . import mode, moderation, penalties, reviewer, rules
from .access import NOTICE_FROM, PROFILE_FIELDS, TITLE_FIELDS, Viewer, visible, visible_player
from .retention import RETENTION_MS, live_post
from .sealing import seal, unseal

COMMENT_LIMIT = 100
POST_LIMIT = 500
_ENTRY_FIELDS = f"""e.*, {PROFILE_FIELDS}, {TITLE_FIELDS},
    (SELECT COUNT(*) FROM acct_world_like reaction WHERE reaction.entry_id=e.entry_id
        AND {visible_player("reaction.player_id")}) AS like_count,
    EXISTS (SELECT 1 FROM acct_world_like own_like WHERE own_like.entry_id=e.entry_id
        AND own_like.player_id=:viewer) AS liked"""
_ENTRIES = """FROM acct_world_entry e JOIN acct_world_player p ON p.player_id=e.player_id
    LEFT JOIN acct_world_title t ON t.entry_id=e.entry_id"""


def transact(
    accounts, session, operation, payload, filter_path=None, *, filter_sha256=None, review_enabled=None,
    direct=False,
):
    write = operation not in READS
    # Policy is a server decision. A failed filtered installation cannot fall
    # through to direct publishing, even when replaying an old client request.
    words = None
    if not direct and operation in FILTERED:
        words = load_filter(filter_path, expected_sha256=filter_sha256)
    with accounts._begin() as db:
        square = Square(db, accounts, session, write=write)
        square.direct = direct
        # Checked after acquiring the same cursor as the owner switch. A
        # previously opened page cannot race the transition or bypass it.
        square.read_only = mode.current(square)["read_only"]
        # "filter_ready" is the existing pre-publication gate, including for old
        # clients. Never expose whether words or the owner grant are missing.
        # A replay, deletion, report or appeal still goes through as before.
        if (
            words is not None
            and review_enabled is not None
            and not (review_enabled and reviewer.available(db))
        ):
            words = None
        square.words = words
        if write and operation not in (Square.profile, Square.accept) and not square.player:
            raise problem("world_profile_required", 409)
        return {**square.result(operation(square, payload)), "read_only": square.read_only}


class Square(Viewer):
    def rules(self, payload):
        return {"rules": rules.view(self), **penalties.standing(self, self.player)}

    def accept(self, payload: api.Accept):
        rules.accept(self, payload)
        return self.rules(payload)

    def _check_posting(self):
        # First-time setup is still needed to identify a reporter or blocker.
        # A new profile has no public posts. Existing names cannot be edited.
        if self.read_only and self.player:
            raise problem("world_read_only", 409)
        mute = penalties.standing(self, self.player)["mute"]
        if mute:
            raise problem("world_muted", 403, mute=mute)
        if rules.accepted_ms(self) is None:
            raise problem("world_rules_required", 409)
        if not self.direct and self.words is None:
            raise problem("world_filter_unavailable", 503)

    def _text(self, value, *, nickname=False):
        if self.direct:
            return api.plain_text(value, nickname=nickname)
        return api.checked(value, self.words, nickname=nickname)

    def profile(self, payload: api.Profile):
        self._check_posting()
        nickname = self._text(payload.nickname, nickname=True)
        if not self.player:
            self.player = "wp_" + secrets.token_hex(6)
            self.insert("player", nickname, account_id=self.account, player_id=self.player)
        elif self.me["nickname"] != nickname:
            row = {"account_id": self.account, "player_id": self.player}
            self.query("""UPDATE acct_world_player SET key_id=:key,payload_cipher=:cipher
                WHERE player_id=:viewer AND account_id=:a""", a=self.account, key=self.keys.current,
                cipher=seal(self.keys, "player", row, nickname))
        else:
            return {}
        self.record_action("profile")
        self.me = {"player_id": self.player, "nickname": nickname}
        return {}

    def _view(self, row):
        item = {"author": self.profile_view(row), "mine": row["player_id"] == self.player,
                "text": unseal(self.keys, "entry", row), "created_ms": row["created_ms"],
                "liked": bool(row["liked"]), "like_count": row["like_count"]}
        if row["entry_id"] == row["post_id"]:
            return {**item, "post_id": row["post_id"], "title": self.title(row, item["text"]),
                    "expires_ms": row["created_ms"] + RETENTION_MS,
                    "summary": " ".join(item["text"].split())[:120]}
        return {**item, "comment_id": row["entry_id"], "reply_to": row["reply_to"]}

    def feed(self, payload: api.Page):
        page = self.page(payload, f"""
            SELECT {_ENTRY_FIELDS}, (SELECT COUNT(*) FROM acct_world_entry c
                WHERE c.post_id=e.post_id AND c.entry_id<>e.post_id
                AND {visible("c", root="e")}) AS comment_count
            {_ENTRIES} WHERE e.entry_id=e.post_id AND {visible("e", root="e")}""", "e",
            lambda row: {**self._view(row), "comment_count": row["comment_count"]})
        return {**page, **self.rules(payload)}

    def tree(self, post_id):
        rows = self.query(f"""SELECT {_ENTRY_FIELDS} {_ENTRIES}
            WHERE e.post_id=:post AND {visible("e")} ORDER BY e.seq""",
                          post=post_id).mappings().all()
        if not rows or rows[0]["entry_id"] != post_id:
            raise problem("world_entry_missing", 404)
        replies = [{**self._view(row), "floor": index} for index, row in enumerate(rows[1:], 1)]
        return {**self._view(rows[0]), "comments": replies,
                "comment_count": len(rows) - 1}

    def detail(self, payload: api.Detail):
        return {"post": self.tree(payload.post_id)}

    def _notify(self, recipient, kind, entry_id):
        if recipient != self.player:
            self.query("""INSERT INTO acct_world_notice
                (notification_id,player_id,actor_id,entry_id,seq,kind,created_ms)
                VALUES (:notice,:recipient,:viewer,:entry,:seq,:kind,:now)""",
                notice="wn_" + uuid4().hex, recipient=recipient, entry=entry_id,
                seq=self.seq, kind=kind, now=self.now)

    def _capacity(self, post):
        if post:
            count = self.query("""SELECT COUNT(*) FROM acct_world_entry
                WHERE post_id=:post AND entry_id<>post_id""", post=post).scalar_one()
            if count >= COMMENT_LIMIT:
                raise problem("world_comments_full", 409)
        else:
            count = self.query("""SELECT COUNT(*) FROM acct_world_entry
                WHERE player_id=:viewer AND entry_id=post_id AND created_ms>:world_cutoff""").scalar_one()
            if count >= POST_LIMIT:
                raise problem("world_posts_full", 409)

    def publish(self, payload: api.Post | api.Comment):
        comment = isinstance(payload, api.Comment)
        operation = "comment" if comment else "post"
        post, reply = (payload.post_id, payload.reply_to) if comment else (None, None)
        # 0023 receipts included reply_to:null on a direct comment but no title on a post.
        legacy = not comment and payload.title is None
        snapshot = payload.model_dump_json(exclude={"title"} if legacy else None)
        fingerprint = hashlib.sha256(snapshot.encode()).hexdigest()
        existing = self.query("""SELECT * FROM acct_world_action
            WHERE player_id=:viewer AND action_id=:id""", id=payload.request_id).mappings().first()
        if existing:
            receipt = unseal(self.keys, "action", existing)
            if existing["operation"] != operation or receipt["fingerprint"] != fingerprint:
                raise problem("request_id_conflict", 409)
            item = receipt["entry_id"]
            self.target(post or item, item if comment else None)
            return {"post": self.tree(post or item), "idempotent_replay": True}

        self._check_posting()
        title = None
        if not comment and payload.title is not None:
            # Check across fields first so a support hint takes priority.
            if not self.direct:
                api.checked(payload.title + "\n" + payload.text, self.words)
            title = self._text(payload.title).strip()
        body = self._text(payload.text)
        self._text(self.me["nickname"], nickname=True)
        parent = self.target(post, reply) if comment else None
        self._capacity(post)
        item = ("wc_" if comment else "wo_") + uuid4().hex
        self.record_action(operation, payload.request_id, {"entry_id": item, "fingerprint": fingerprint})
        self.insert("entry", body, entry_id=item, post_id=post or item, reply_to=reply,
                    player_id=self.player, seq=self.seq, created_ms=self.now)
        if title:
            self.insert("title", title, entry_id=item)
        self.query("INSERT INTO acct_world_path (entry_id,ancestor_id) VALUES (:id,:id)", id=item)
        if parent:
            self.query("""INSERT INTO acct_world_path (entry_id,ancestor_id)
                SELECT :id,ancestor_id FROM acct_world_path WHERE entry_id=:target""",
                id=item, target=parent["entry_id"])
            self._notify(parent["player_id"], "reply" if reply else "comment", item)
        return {"post": self.tree(post or item), "idempotent_replay": False}

    def like(self, payload: api.Like):
        if self.read_only:
            raise problem("world_read_only", 409)
        entry = self.target(payload.post_id, payload.comment_id)
        item = entry["entry_id"]
        if payload.liked:
            changed = self.query("""INSERT INTO acct_world_like (entry_id,player_id)
                VALUES (:id,:viewer) ON CONFLICT DO NOTHING""", id=item)
            if changed.rowcount:
                self.record_action("like")
                self._notify(entry["player_id"], "like", item)
        else:
            changed = self.query("""DELETE FROM acct_world_like
                WHERE entry_id=:id AND player_id=:viewer""", id=item)
            if changed.rowcount:
                self.record_action("like")
                self.query("""DELETE FROM acct_world_notice
                    WHERE entry_id=:id AND actor_id=:viewer AND kind='like'""", id=item)
        return self.detail(payload)

    def delete(self, payload: api.Target):
        # Owners can still erase a known item even if a block or removal
        # currently hides it. Never return that content during deletion.
        deleted = self.query(f"""DELETE FROM acct_world_entry
            WHERE post_id=:post AND entry_id=:id AND player_id=:viewer
            AND {live_post("acct_world_entry.post_id")}""",
            post=payload.post_id, id=payload.comment_id or payload.post_id)
        if not deleted.rowcount:
            raise problem("world_entry_missing", 404)
        return {"deleted": True}

    def notifications(self, payload: api.Page):
        def view(row):
            return {"notification_id": row["notification_id"], "kind": row["kind"],
                    "actor": self.profile_view(row), "created_ms": row["created_ms"],
                    "expires_ms": row["root_ms"] + RETENTION_MS,
                    "post_id": row["post_id"], "read": row["read_ms"] is not None,
                    "comment_id": row["entry_id"] if row["entry_id"] != row["post_id"] else None}

        return self.page(payload, f"""SELECT n.*, e.post_id, root.created_ms AS root_ms, {PROFILE_FIELDS}
            {NOTICE_FROM}""", "n", view)

    def read(self, payload: api.Read):
        ids = sorted(set(payload.notification_ids))
        changed = self.query(f"""UPDATE acct_world_notice SET read_ms=COALESCE(read_ms,:now)
            WHERE player_id=:viewer AND notification_id IN (
                SELECT n.notification_id {NOTICE_FROM} AND n.notification_id IN :ids)""",
            now=self.now, ids=ids)
        if changed.rowcount != len(ids):
            raise problem("world_notification_missing", 404)
        return {}

    def blocks(self, payload: api.Page):
        return self.page(payload, f"""SELECT b.seq, {PROFILE_FIELDS} FROM acct_world_block b
            JOIN acct_world_player p ON p.player_id=b.target_id
            JOIN acct_account a ON a.account_id=p.account_id
            WHERE b.player_id=:viewer AND a.status='active'""", "b", self.profile_view)

    def block(self, payload: api.Block):
        other = payload.player_id
        if other == self.player or not self.query("""SELECT 1 FROM acct_world_player p
            JOIN acct_account a ON a.account_id=p.account_id
            WHERE p.player_id=:id AND a.status='active'""", id=other).first():
            raise problem("world_player_missing", 404)
        if payload.blocked:
            changed = self.query("""INSERT INTO acct_world_block (player_id,target_id,seq)
                VALUES (:viewer,:id,:seq) ON CONFLICT DO NOTHING""", id=other, seq=self.seq)
        else:
            changed = self.query("""DELETE FROM acct_world_block
                WHERE player_id=:viewer AND target_id=:id""", id=other)
        if changed.rowcount:
            self.record_action("block")
        return {"blocked": payload.blocked}


READS = (Square.feed, Square.rules, Square.detail, Square.notifications, Square.blocks, moderation.cases)
FILTERED = (Square.feed, Square.rules, Square.accept, Square.profile, Square.publish)
