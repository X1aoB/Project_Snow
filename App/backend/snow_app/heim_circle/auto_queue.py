"""Deterministic daily plans, target-scoped follow-ups and single-owner reservations."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from uuid import uuid4

from fastapi import HTTPException

from ..accounts.routes import problem
from ..accounts.store import DAY_MS
from ..public_security import subject_hash
from . import auto_grants as grants
from . import plan, receipts, retention
from .plan_rules import BUDGETS, RULES
from .sealing import seal, unseal

CATCH_UP = 8
POLL_GRACE_MS = 2 * 60_000
BUSY_MS = 15_000
FAILED = "heim_auto_failures"
QUOTA = "provider_quota_exhausted"


def today(feed, grant):
    offset = grant["offset"]
    own_limit, player_limit = plan.limits(grants.local_day(feed.now, offset), grant["tier"])
    start = grants.start_ms(feed.now, offset)
    counts = dict(feed.query("""SELECT c.player,COUNT(*) FROM acct_heim_auto_call c
        JOIN acct_heim_request r ON r.account_id=c.account_id AND r.request_id=c.request_id
        WHERE c.account_id=:a AND r.started_ms>=:start AND r.started_ms<:end GROUP BY c.player""",
        start=start, end=start + DAY_MS).all())
    return dict(own_used=counts.get(0, 0), own_limit=own_limit,
                player_used=counts.get(1, 0), player_limit=player_limit)


def usage(feed, payload):
    grant = grants.load(feed)
    rows = feed.query("""SELECT r.*,c.seq FROM acct_heim_auto_call c
        JOIN acct_heim_request r ON r.account_id=c.account_id AND r.request_id=c.request_id
        WHERE c.account_id=:a AND c.seq<:before ORDER BY c.seq DESC LIMIT :n""",
        before=payload.before or 2**53, n=payload.limit+1).mappings().all()
    cursor = rows[payload.limit-1]["seq"] if len(rows) > payload.limit else None
    items = [receipts._response(feed, row, unseal(feed.keys, "request", row),
                                replay=True, include_content=False) for row in rows[:payload.limit]]
    return feed.result(items=items, next_before=cursor, today=today(feed, grant))


def _quiet(grant):
    return grant["quiet_start"], grant["quiet_end"]


def _priority(task):
    if task["kind"] == "post":
        return 1
    return 0 if task["kind"] != "like" and task["player"] and not task.get("indirect") else 2


def _queue(feed, task):
    feed._insert("schedule", task, task_id=str(uuid4()), priority=_priority(task),
                 post_id=task["post_id"], target_id=task["comment_id"] or task["post_id"],
                 due_ms=task["due_ms"])


def _remove(feed, task_id):
    return feed.query("DELETE FROM acct_heim_schedule WHERE account_id=:a AND task_id=:id",
                      id=task_id).rowcount


def _coalesce(feed, tasks, post_id):
    """A follow-up before the reply arrives joins the same speaker's turn."""
    previous = {}
    if any(_priority(task) == 0 for task in tasks):
        rows = feed.query("""SELECT * FROM acct_heim_schedule
            WHERE account_id=:a AND post_id=:post AND priority=0""", post=post_id).mappings()
        for row in rows:
            old = unseal(feed.keys, "schedule", row)
            previous[old["character_id"]] = row["task_id"], old
    for task in tasks:
        if previous and _priority(task) == 0:
            same = previous.get(task["character_id"])
            if same:
                uid, old = same
                _remove(feed, uid)
                task["due_ms"] = max(feed.now, min(old["due_ms"], task["due_ms"]))
                task["chain"] = old["chain"]
            elif not task["forced"]:
                # Do not draw another optional teammate for each extra line.
                continue
        _queue(feed, task)


def _schedule_day(feed, settings, grant):
    feed.current()
    offset = grant["offset"]
    day = grants.local_day(feed.now, offset)
    feed.query("""DELETE FROM acct_heim_schedule WHERE account_id=:a AND priority=1
        AND due_ms<=:cutoff""", cutoff=feed.now-retention.CHARACTER_MS)
    if grant.get("day", "") >= day.isoformat():
        return
    history = {cid: date.fromisoformat(value) for cid, value in grant["last_posts"].items()}
    # A new local day can start before yesterday's pending posts are caught up.
    # Reserve the planned actors' cooldown across that boundary as well.
    waiting = feed.query("""SELECT * FROM acct_heim_schedule
        WHERE account_id=:a AND priority=1""").mappings()
    for row in waiting:
        actor = unseal(feed.keys, "schedule", row)["character_id"]
        history[actor] = max(history.get(actor, date.min), grants.local_day(row["due_ms"], offset))
    for task in plan.daily(feed.account, day, offset=offset, quiet=_quiet(grant),
                           weather=not grant["city"] or settings.weather_v1, last_posts=history):
        if task["due_ms"] >= grant["issued_ms"]:
            _queue(feed, task)
    grant["day"] = day.isoformat()


def change_clock(feed, grant, payload, settings):
    if not grant["enabled"]:
        raise problem("heim_auto_not_enabled", 409)
    fields = grants.clock_fields(payload, settings)
    # Time-zone and quiet-hour updates can come from a device that hasn't
    # seen a newer city choice. Only an explicit empty value resets the city.
    if "city" not in payload.model_fields_set:
        fields.pop("city")
    same_zone = fields["offset"] == grant["offset"]
    grant.update(fields)
    if same_zone:
        return
    # Quiet hours affect reminders only. Preserve the original draws unless
    # their slots now belong to a different local quota day.
    rows = feed.query("""SELECT task_id,due_ms FROM acct_heim_schedule WHERE account_id=:a
        AND priority=1 AND due_ms>:now""", now=feed.now).mappings().all()
    for row in rows:
        if grants.local_day(row["due_ms"], grant["offset"]).isoformat() != grant.get("day"):
            _remove(feed, row["task_id"])


def _history(feed, task):
    feed.current()
    actor = task["character_id"]
    recent, own = [], []
    posts = feed.query("""SELECT e.*,f.post_id AS saved_post FROM acct_heim_entry e
        LEFT JOIN acct_heim_favorite f ON f.account_id=e.account_id AND f.post_id=e.post_id
        WHERE e.account_id=:a AND e.entry_id=e.post_id AND e.created_ms<=:at
        AND e.created_ms>:cutoff ORDER BY e.created_ms DESC,e.seq DESC""",
        at=task["due_ms"], cutoff=feed.now-retention.PLAYER_MS).mappings()
    for row in posts:
        post = feed._view(row)
        if len(recent) < 10:
            recent.append(post)
        if post["character_id"] == actor and len(own) < 5:
            own.append(post)
        if len(recent) == 10 and len(own) == 5:
            break
    post = feed.tree(task["post_id"]) if task["post_id"] else None
    if post:
        post["comments"] = [c for c in post["comments"] if c["created_ms"] <= task["due_ms"]]
    return dict(recent_posts=recent, own_posts=own, post=post)


def _squash(feed, grant):
    # Re-opening a stale page gives one budget, shared across devices and
    # subsequent ticks, including children of a just-published old post.
    if grant.pop("resume_ms", None) or feed.now - grant.get("last_tick", 0) > POLL_GRACE_MS:
        grant.update(cutoff=feed.now, left=CATCH_UP)
    grant["last_tick"] = feed.now
    rows = feed.query("""SELECT task_id,priority FROM acct_heim_schedule
        WHERE account_id=:a AND due_ms<=:cutoff ORDER BY priority,due_ms,task_id""",
        cutoff=grant.get("cutoff", 0)).all()
    expired = [row.task_id for row in rows[grant.get("left", 0):] if row.priority != 0]
    if expired:
        feed.query("DELETE FROM acct_heim_schedule WHERE account_id=:a AND task_id IN :ids", ids=expired)


def _spent(feed, grant, due):
    if due <= grant.get("cutoff", 0):
        grant["left"] = max(grant["left"]-1, 0)
        if not grant["left"] and feed.query("""SELECT 1 FROM acct_heim_schedule
                WHERE account_id=:a AND priority=0 AND due_ms<=:cutoff LIMIT 1""",
                cutoff=grant["cutoff"]).first():
            # An immediate second tick or another device cannot turn the
            # eight-item catch-up into an unbounded chain of paid requests.
            grant["resume_ms"] = feed.now + 60_000


def _expired(feed, grant):
    rows = feed.query("""SELECT r.* FROM acct_heim_request r JOIN acct_heim_auto_call c
        ON c.request_id=r.request_id AND c.account_id=r.account_id
        WHERE r.account_id=:a AND r.status='pending' AND r.started_ms<=:cutoff""",
        cutoff=feed.now - receipts.PENDING_MS).mappings().all()
    for row in rows:
        saved = unseal(feed.keys, "request", row)
        _settle(feed, row, saved, "uncertain", "heim_result_unknown", saved["usage"], None)
        if grant["enabled"] and saved["grant_id"] == grant["grant_id"]:
            grant["failures"] += 1
            if grant["failures"] >= 3:
                return grants.stop(feed, grant, FAILED)
    return grant


def _settle(feed, row, saved, status, error, usage, post_id):
    receipt = dict(fingerprint=saved["fingerprint"], automatic=True,
                   character_id=saved["character_id"], terminal_error=error, usage=usage, post_id=post_id)
    cipher = seal(feed.keys, "request", {**row, "status": status}, receipt)
    feed.query("""UPDATE acct_heim_request SET key_id=:key,payload_cipher=:cipher,status=:status
        WHERE account_id=:a AND request_id=:id AND status='pending'""",
        key=feed.keys.current, status=status, cipher=cipher, id=row["request_id"])


@dataclass(repr=False)
class Candidate:
    uid: str
    grant: dict
    task: dict
    context: dict
    background: bool


def _valid(feed, grant, job):
    if (not grant["enabled"] or grant["grant_id"] != job.grant["grant_id"]
            or any(grant[key] != job.grant[key] for key in ("offset", "city"))):
        return False
    return not job.background or (grant["background"] and grant["hosted"]
                                  and feed.now - grant["last_open_ms"] < grants.INACTIVE_MS)


def _pending(feed):
    return feed.query("""SELECT 1 FROM acct_heim_request WHERE account_id=:a AND operation='generate'
        AND status='pending' AND started_ms>:cutoff LIMIT 1""", cutoff=feed.now-receipts.PENDING_MS).first()


def _full(feed, grant, task, counts):
    if task["player"]:
        return counts["player_used"] >= counts["player_limit"]
    remaining = counts["own_limit"] - counts["own_used"]
    start = grants.start_ms(feed.now, grant["offset"])
    if task["kind"] == "post" and task["due_ms"] >= start:
        return remaining <= 0
    if remaining > RULES.daily_posts:
        return False
    # Comments and older catch-up posts cannot displace today's remaining
    # publications. A slot is held in the queue, never charged in advance.
    waiting = feed.query("""SELECT COUNT(*) FROM acct_heim_schedule WHERE account_id=:a
        AND priority=1 AND due_ms>=:start AND due_ms<:end""", start=start, end=start+DAY_MS).scalar_one()
    return remaining <= min(waiting, RULES.daily_posts)


class Queue:
    """Commands below run in short transactions after the account/session lock."""

    def __init__(self, settings, accounts, store, service):
        self.settings, self.accounts, self.store, self.service = settings, accounts, store, service

    def status(self, feed, *, action="status", payload=None, expires_ms=None):
        if action == "enable":
            grant = grants.enable(feed, self.settings, self.accounts, payload, expires_ms)
        elif action == "disable":
            grant = grants.stop(feed, grants.load(feed))
        else:
            grant = grants.current(feed, self.settings)
        if action == "settings":
            change_clock(feed, grant, payload, self.settings)
        elif action == "budget":
            grants.change_budget(feed, self.settings, grant, payload)
        grant = _expired(feed, grant)
        if grant["enabled"]:
            grant["last_open_ms"] = feed.now
            _schedule_day(feed, self.settings, grant)
            grants.save(feed, grant)
        return self.view(feed, grant)

    def view(self, feed, grant):
        public = {key: grant[key] for key in grants.default() if key != "grant_id"}
        challenge = grants.nonce(feed, grant, self.settings)
        # An opaque per-grant counter also covers another device or a hosted
        # worker winning a claim. Reading status must not consume a notice.
        return feed.result(**public, activity_seq=grant.get("activity_seq", 0),
                           worker_available=grants.available(feed, self.settings, self.accounts),
                           today=today(feed, grant), next_ms=grants.next_due(feed, grant),
                           budgets=BUDGETS, budget_nonce=challenge,
                           nonce=None if grant["enabled"] else challenge)

    def follow(self, feed, post_id, comment_id, parent=None, grant=None):
        grant = grant or grants.current(feed, self.settings)
        if not grant["enabled"]:
            return
        post = feed.tree(post_id)
        if not post:
            return
        target = post if not comment_id else next(
            c for c in post["comments"] if c["comment_id"] == comment_id)
        previous = feed.query("""SELECT e.* FROM acct_heim_entry e JOIN acct_heim_entry root
            ON root.account_id=e.account_id AND root.entry_id=e.post_id WHERE e.account_id=:a
            AND e.created_ms<=:stamp AND root.created_ms>:cutoff ORDER BY e.created_ms DESC,e.seq DESC
            LIMIT 12""", stamp=target["created_ms"], cutoff=feed.now-retention.PLAYER_MS).mappings()
        recent = [actor for row in previous if (actor := unseal(feed.keys, "entry", row)["character_id"])]
        try:
            context = plan.context(self.service, subject_hash(feed.session.subject_id),
                                   target["created_ms"], grant["offset"])
        except (KeyError, AttributeError, TypeError, ValueError, OSError, RuntimeError):
            # A missing daily scene must not make a player's post unpublishable.
            context = {}
        tasks = plan.interactions(feed.account, post, comment_id, offset=grant["offset"], quiet=_quiet(grant),
                                  recent=recent[:6], parent=parent, **context)
        for task in tasks:
            if task["player"] and target["character_id"]:
                task["indirect"] = True
        _coalesce(feed, tasks, post_id)
        if not parent:
            grant["last_open_ms"] = feed.now
            _schedule_day(feed, self.settings, grant)
            grants.save(feed, grant)

    def select(self, feed, payload, worker_id=None):
        grant = _expired(feed, grants.current(feed, self.settings))
        changed = False
        if not grant["enabled"]:
            return None, changed
        if worker_id is not None:
            if worker_id != grant["grant_id"] or not grant["background"] or not grant["hosted"]:
                return None, changed
            if feed.now - grant["last_open_ms"] >= grants.INACTIVE_MS:
                grants.save(feed, grant)
                return None, changed
        else:
            if not grants.matches(grant, payload):
                grants.stop(feed, grant, grants.CHANGED)
                return None, changed
            grant["last_open_ms"] = feed.now
        _schedule_day(feed, self.settings, grant)
        if grant.get("resume_ms", 0) > feed.now:
            grants.save(feed, grant)
            return None, changed
        _squash(feed, grant)
        if _pending(feed):
            grant["busy_until"] = feed.now + BUSY_MS
            grants.save(feed, grant)
            return None, changed

        counts = today(feed, grant)
        rows = feed.query("""SELECT * FROM acct_heim_schedule WHERE account_id=:a AND due_ms<=:now
            ORDER BY priority,due_ms,task_id LIMIT :limit""", now=feed.now, limit=CATCH_UP).mappings().all()
        grant.pop("busy_until", None)
        job = None

        for row in rows:
            task = unseal(feed.keys, "schedule", row)
            limited = task["kind"] != "like" and _full(feed, grant, task, counts)
            if task["kind"] != "like" and not limited:
                try:
                    feed.capacity(task["post_id"], automatic=True)
                except HTTPException as exc:
                    if exc.detail["code"] not in ("heim_posts_full", "heim_comments_full"):
                        raise
                else:
                    job = Candidate(row["task_id"], grant, task, _history(feed, task), worker_id is not None)
                    break
            if task["post_id"] and (task["kind"] == "like" or limited):
                entry = feed.target(task["post_id"], task["comment_id"])
                body = feed._view(entry)
                cap = (RULES.comment_likes if task["comment_id"] else RULES.post_likes)[1]
                if len(body["liked_by"]) < cap and task["character_id"] not in body["liked_by"]:
                    feed.react(entry, task["character_id"], True, created_ms=task["due_ms"])
                    changed = True
            _remove(feed, row["task_id"])
            _spent(feed, grant, task["due_ms"])
        if changed:
            grant["activity_seq"] = grant.get("activity_seq", 0) + 1
        if job and job.background:
            grant["busy_until"] = feed.now + BUSY_MS
        grants.save(feed, grant)
        return job, changed

    def preparation_failed(self, feed, job):
        grant = grants.current(feed, self.settings)
        if _valid(feed, grant, job) and _remove(feed, job.uid):
            _spent(feed, grant, job.task["due_ms"])
            grant["failures"] += 1
            if grant["failures"] >= 3:
                grants.stop(feed, grant, FAILED)
            else:
                grants.save(feed, grant)

    def retire(self, feed, job, reason="line_expired"):
        grant = grants.current(feed, self.settings)
        if _valid(feed, grant, job):
            grants.stop(feed, grant, reason)

    def reserve(self, feed, job, payload):
        # Provider dispatch is forbidden unless this whole transaction succeeds.
        # A duplicate or missed acknowledgement never gets another chance.
        grant, task = grants.current(feed, self.settings), job.task
        feed.current()
        if (not _valid(feed, grant, job) or not grants.matches(grant, payload)
                or task["due_ms"] > feed.now or _pending(feed)
                or grants.local_day(feed.now, grant["offset"]).isoformat() > grant["day"]
                or _full(feed, grant, task, today(feed, grant))):
            return False
        # Preparation may have waited on a weather lookup or chat gate. Drop
        # the prepared prompt if its target or any referenced text changed.
        if ((task["kind"] == "post" and task["due_ms"] <= feed.now-retention.CHARACTER_MS)
                or _history(feed, task) != job.context):
            return False
        if not _remove(feed, job.uid):
            return False
        post_id = task["post_id"]
        if post_id:
            feed.target(post_id, task["comment_id"])
        feed.capacity(post_id, automatic=True)
        self.store._consume_limits(
            feed.db, subject_hash(feed.session.subject_id),
            [("chat_hour", "hour", 120), ("chat_day", "day", 600)],
            datetime.fromtimestamp(feed.now / 1000, UTC),
        )
        saved = dict(automatic=True, fingerprint="auto:" + job.uid, character_id=task["character_id"],
                     usage={**receipts.cost(payload), "automatic": True}, grant_id=grant["grant_id"],
                     session_id=feed.session.session_id)
        feed._insert("request", saved, request_id=job.uid, operation="generate",
                     status="pending", started_ms=feed.now)
        feed.query("""INSERT INTO acct_heim_auto_call(account_id,request_id,seq,player)
            VALUES (:a,:id,:seq,:player)""", id=job.uid, seq=feed._sequence(), player=int(task["player"]))
        _spent(feed, grant, task["due_ms"])
        grant["busy_until"] = feed.now + BUSY_MS
        grants.save(feed, grant)
        return True

    def complete(self, feed, job, result, active):
        row, saved = feed.request(job.uid)
        if not row or row["status"] != "pending":
            return
        if (not saved.get("automatic") or saved["grant_id"] != job.grant["grant_id"]
                or saved["session_id"] != feed.session.session_id):
            raise problem("request_id_conflict", 409)
        grant = grants.current(feed, self.settings)
        task = job.task
        status, error, post_id = result.status, result.error, None
        valid = _valid(feed, grant, job)
        if feed.now-row["started_ms"] >= receipts.PENDING_MS:
            status, error = "uncertain", "heim_result_unknown"
        elif status == "completed":
            if not active or not valid:
                status, error = "failed", "session_expired" if not active else "heim_auto_consent_changed"
            else:
                try:
                    if task["kind"] == "post" and task["due_ms"] <= feed.now-retention.CHARACTER_MS:
                        raise problem("heim_entry_missing", 404)
                    if task["post_id"]:
                        feed.target(task["post_id"], task["comment_id"])
                    feed.capacity(task["post_id"], automatic=True)
                except HTTPException as exc:
                    status, error = "failed", exc.detail["code"]
                else:
                    entry = feed.append(task["character_id"], result.contribution.text, task["post_id"],
                                        task["comment_id"], automatic=True, created_ms=task["due_ms"])
                    grant["activity_seq"] = grant.get("activity_seq", 0) + 1
                    post_id = task["post_id"] or entry
                    if not task["post_id"]:
                        day = grants.local_day(task["due_ms"], grant["offset"])
                        grant["last_posts"][task["character_id"]] = day.isoformat()
                    self.follow(feed, post_id, entry if task["post_id"] else None, task, grant)
        _settle(feed, row, saved, status, error, {**result.usage, "automatic": True}, post_id)
        if not valid:
            return
        grant.pop("busy_until", None)
        grant["failures"] = grant["failures"] + 1 if status != "completed" else 0
        if error in ("line_expired", QUOTA):
            grants.stop(feed, grant, error)
        elif grant["failures"] >= 3:
            grants.stop(feed, grant, FAILED)
        else:
            grants.save(feed, grant)
