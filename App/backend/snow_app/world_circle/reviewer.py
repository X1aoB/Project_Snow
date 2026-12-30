"""A fresh proof issues either a private console pair or a login-bound online owner key."""
from __future__ import annotations

import hashlib
import re
import secrets
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import text

from ..accounts.routes import problem
from ..accounts.store import AccountError, AccountStore, Session, SignIn, normalize_email
from . import mode, moderation, penalties
from .access import Database

PAIR_MS = 120_000
REVIEW_MS = 10 * 60_000
PAIR = re.compile(r"wc_[a-zA-Z0-9_-]{32}")
KEY = re.compile(r"wr_[a-zA-Z0-9_-]{43}")
ONLINE = re.compile(r"wm_[a-zA-Z0-9_-]{43}")

# A later assignment of the same seat does not inherit a previous review grant.
_ACTIVE = """ FROM acct_world_reviewer g
    JOIN acct_admin m ON m.seat=g.seat AND m.account_id=g.account_id AND m.since_ms=g.admin_since_ms
    JOIN acct_account a ON a.account_id=m.account_id AND a.status='active'
    WHERE g.seat=1"""
_GRANT = "SELECT g.grant_id" + _ACTIVE + " AND g.account_id=:owner"


def available(db) -> bool:
    """The public posting check reads one bit, never the moderator's identity."""
    return db.execute(text("SELECT 1" + _ACTIVE)).first() is not None


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def owner_grant(accounts: AccountStore, email: str, *, action: str = "check") -> str:
    """DB owner CLI only. Never appoint, move the admin seat or match a display name."""
    if action not in ("check", "grant", "revoke"):
        raise ValueError("invalid action")
    with accounts._begin() as db:
        identity = accounts._identity(db, "email", normalize_email(email))
        if identity is None:
            raise AccountError("review_identity")
        owner = identity["account_id"]
        lock = " FOR UPDATE OF m" if db.dialect.name == "postgresql" and action != "check" else ""
        seat = db.execute(
            text(
                """SELECT m.since_ms FROM acct_admin m JOIN acct_account a
            ON a.account_id=m.account_id WHERE m.seat=1 AND m.account_id=:owner AND a.status='active'"""
                + lock
            ),
            {"owner": owner},
        ).first()
        if not seat:
            raise AccountError("review_identity")
        active = db.execute(text(_GRANT), {"owner": owner}).first()
        if action == "check":
            return "granted" if active else "unassigned"
        if action == "grant" and active:
            return "granted"
        # Foreign keys retire any outstanding exchange or review session at the same time.
        db.execute(text("DELETE FROM acct_world_reviewer WHERE seat=1"))
        if action == "revoke":
            return "revoked"
        db.execute(text("""INSERT INTO acct_world_reviewer
            (seat,grant_id,account_id,admin_since_ms,granted_ms) VALUES (1,:grant,:owner,:since,:now)"""),
            {"grant": uuid4().hex, "owner": owner, "since": seat.since_ms, "now": accounts.now_ms()})
        return "granted"


def grant_for(accounts: AccountStore, session: Session) -> str | None:
    if not session.admin or session.closing:
        return None
    with accounts._begin() as db:
        return db.execute(text(_GRANT), {"owner": session.account_id}).scalar_one_or_none()


def notices(accounts: AccountStore, session: Session) -> dict[str, int]:
    """Only aggregate open cases for this active owner. Never load report bodies."""
    if not session.admin or session.closing:
        raise problem("review_unavailable", 403)
    with accounts._begin() as db:
        tx = Database(db, accounts, write=False)
        # Bind the numbers to a live seat and session in the same snapshot.
        # Use the moderation projection so that expired posts do not appear
        # while a still-appealable sanction survives deletion of the post.
        row = tx.query(f"""SELECT
              (SELECT COUNT(*) FROM (SELECT 1 FROM {penalties.CASES}
                  WHERE c.status='pending' LIMIT 100) AS open_reports) AS reports,
              (SELECT COUNT(*) FROM (SELECT 1 FROM {penalties.CASES}
                  WHERE c.status='appealing' LIMIT 100) AS open_appeals) AS appeals
            {_ACTIVE} AND g.account_id=:owner
              AND EXISTS (SELECT 1 FROM acct_session s WHERE s.account_id=g.account_id
              AND s.session_id=:sid AND s.expires_ms>:clock)""",
            owner=session.account_id, sid=session.session_id, clock=tx.now).first()
        if row is None:
            raise problem("review_unavailable", 403)
        return {"reports": row.reports, "appeals": row.appeals}


def _login(db, owner, session_id):
    lock = " FOR UPDATE" if db.dialect.name == "postgresql" else ""
    # Follow the account-then-session lock order used for sign-out.
    status = db.execute(text("SELECT status FROM acct_account WHERE account_id=:owner" + lock),
                        {"owner": owner}).scalar_one_or_none()
    end = db.execute(text("""SELECT expires_ms FROM acct_session
        WHERE session_id=:login AND account_id=:owner""" + lock),
        {"login": session_id, "owner": owner}).scalar_one_or_none()
    if status != "active" or end is None:
        raise HTTPException(403)
    return end


def _check(db, owner, grant):
    if not grant or db.execute(text(_GRANT), {"owner": owner}).scalar_one_or_none() != grant:
        raise HTTPException(403)


def issue(
    accounts: AccountStore, session: Session, expected_grant: str, proof: SignIn, *, online=False
) -> dict:
    """Require a separate, matching proof even immediately after login."""
    # Consume the transient sign-in on mismatch too. Do not extend the normal
    # proof window for unrelated account actions.
    with accounts._begin() as db:
        transient = db.execute(
            text("""DELETE FROM acct_session WHERE session_id=:s
            AND account_id=:a RETURNING expires_ms"""),
            {"s": proof.session_id, "a": proof.account_id},
        ).first()
    if not transient or proof.account_id != session.account_id or not session.admin or session.closing:
        raise problem("confirmation_mismatch", 403)
    owner = session.account_id
    with accounts._begin() as db:
        expires = _login(db, owner, session.session_id)
        _check(db, owner, expected_grant)
        now = accounts.now_ms()
        if min(expires, transient.expires_ms) <= now:
            raise problem("session_expired", 401)
        ticket = "wm_" + secrets.token_urlsafe(32) if online else "wc_" + secrets.token_urlsafe(24)
        deadline = min(now + (REVIEW_MS if online else PAIR_MS), expires)
        db.execute(
            text("""INSERT INTO acct_world_review_access
            (grant_id,session_id,phase,secret_hash,verified_ms,expires_ms)
            VALUES (:grant,:s,:phase,:digest,:now,:end)
            ON CONFLICT (grant_id) DO UPDATE SET session_id=excluded.session_id,
                phase=excluded.phase,secret_hash=excluded.secret_hash,verified_ms=excluded.verified_ms,
                expires_ms=excluded.expires_ms"""),
            {
                "grant": expected_grant,
                "s": session.session_id,
                "phase": "review" if online else "pair",
                "digest": _digest(ticket),
                "now": now,
                "end": deadline,
            },
        )
        return {"ticket": ticket, "valid_ms": deadline - now}


def cancel(accounts: AccountStore, session: Session, grant: str) -> dict:
    with accounts._begin() as db:
        end = _login(db, session.account_id, session.session_id)
        _check(db, session.account_id, grant)
        if not session.admin or session.closing or end <= accounts.now_ms():
            raise HTTPException(403)
        db.execute(text("DELETE FROM acct_world_review_access WHERE grant_id=:grant"), {"grant": grant})
    return {"closed": True}


def _current(db, accounts, secret, phase):
    digest = _digest(secret)
    candidate = db.execute(text("""SELECT g.account_id,x.session_id,x.grant_id
        FROM acct_world_review_access x JOIN acct_world_reviewer g ON g.grant_id=x.grant_id
        WHERE x.phase=:phase AND x.secret_hash=:digest"""), {"phase": phase, "digest": digest}).first()
    if not candidate:
        raise HTTPException(403)
    login_end = _login(db, candidate.account_id, candidate.session_id)
    lock = " FOR UPDATE" if db.dialect.name == "postgresql" else ""
    record = db.execute(text("""SELECT verified_ms,expires_ms FROM acct_world_review_access
        WHERE phase=:phase AND secret_hash=:digest AND session_id=:s AND grant_id=:grant""" + lock),
        {"phase": phase, "digest": digest, "s": candidate.session_id, "grant": candidate.grant_id}).first()
    _check(db, candidate.account_id, candidate.grant_id)
    now = accounts.now_ms()
    if not record or not record.verified_ms <= now < min(login_end, record.expires_ms):
        raise HTTPException(403)
    return candidate, min(login_end, record.verified_ms + REVIEW_MS), record.expires_ms, now


def exchange(accounts: AccountStore, ticket: str) -> dict:
    if not PAIR.fullmatch(ticket):
        raise HTTPException(403)
    with accounts._begin() as db:
        row, deadline, _, now = _current(db, accounts, ticket, "pair")
        key = "wr_" + secrets.token_urlsafe(32)
        done = db.execute(
            text(
                "UPDATE acct_world_review_access SET phase='review',secret_hash=:digest,expires_ms=:end "
                "WHERE grant_id=:grant AND secret_hash=:previous AND phase='pair'"
            ),
            {"digest": _digest(key), "end": deadline, "grant": row.grant_id, "previous": _digest(ticket)},
        )
        if done.rowcount != 1:
            raise HTTPException(403)
        return {"key": key, "valid_ms": deadline - now}


def status(tx, deadline):
    return {"valid_ms": deadline - tx.now}


def operate(accounts: AccountStore, key: str, operation, payload, *, session: Session | None = None) -> dict:
    online = session is not None
    if not (ONLINE if online else KEY).fullmatch(key):
        raise HTTPException(403)
    with accounts._begin() as db:
        row, end, original_end, _ = _current(db, accounts, key, "review")
        if online and (not session.admin or session.closing or session.account_id != row.account_id
                       or session.session_id != row.session_id):
            raise HTTPException(403)
        if operation is None:
            db.execute(text("DELETE FROM acct_world_review_access WHERE secret_hash=:h"), {"h": _digest(key)})
            return {"closed": True}
        if not online and operation is mode.change:
            raise HTTPException(403)
        tx = Database(db, accounts, write=operation in (moderation.decide, moderation.cleanup, mode.change))
        # The serialization cursor may have waited for an earlier write.
        _check(db, row.account_id, row.grant_id)
        if tx.now >= min(end, original_end):
            raise HTTPException(403)
        if operation is status:
            result = status(tx, min(end, original_end))
            return {**result, "mode": mode.current(tx)} if online else result
        if operation is moderation.decide or (online and operation in (moderation.cleanup, mode.change)):
            # Pseudonymous audit reference. No login, public profile or grant secret.
            operator = _digest("snow-world-operator-v1/" + row.account_id)[:24]
            return operation(tx, payload, operator=operator)
        if operation not in (moderation.queue, moderation.reports) and not (
            online and operation is moderation.entries
        ):
            raise HTTPException(403)
        result = operation(tx, payload)
        return {**result, "mode": mode.current(tx)} if online else result
