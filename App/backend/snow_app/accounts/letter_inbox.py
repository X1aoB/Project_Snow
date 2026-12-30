"""An account-scoped, replayable inbox. Cursors are local to each receiving device."""
from __future__ import annotations

import json
from typing import Literal
from uuid import UUID, uuid4

from fastapi import Query, Request
from pydantic import Field, model_validator
from sqlalchemy import bindparam, text

from .. import hosted_letters as phone
from ..public_contracts import StrictModel
from ..public_usage import response_usage
from .hosted_letters import locked, private, require_session
from .keys import KeyRingError
from .store import DAY_MS

INBOX = "/public/v2/letters/inbox"
EVENTS = "/public/v2/notifications/events"
PAGE = 50
PURPOSE = "background-letter"
ROOM = "background-letter-room"


class Clear(StrictModel):
    scope: Literal["thread", "all"]
    character_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,32}$")
    through: int | None = Field(default=None, strict=True, ge=0, le=2**53 - 1)

    @model_validator(mode="after")
    def check_scope(self):
        if (self.scope == "thread") != bool(self.character_id):
            raise ValueError("invalid scope")
        return self


def _owner(account, event, seq, request):
    return f"{account}:{event}:{seq}:{request}"


def _open(keys, row):
    owner = _owner(row.account_id, row.event_id, row.seq, row.request_id)
    return json.loads(keys.open(PURPOSE, owner, row.key_id, row.payload_cipher))


def save(db, accounts, grant, payload, result, *, notify=False):
    """Called with the account lock, in the paid attempt's terminal transaction."""
    account, now = grant.line.account_id, accounts.now_ms()
    # Keep the high-water mark after an explicit clear and after expiry.
    # Neither clock adjustments nor an empty inbox can reuse a device cursor.
    seq = db.execute(text("""INSERT INTO acct_letter_cursor(account_id,seq) VALUES (:a,:now)
        ON CONFLICT (account_id) DO UPDATE SET seq=CASE WHEN acct_letter_cursor.seq>=:now
        THEN acct_letter_cursor.seq+1 ELSE :now END RETURNING seq"""), {"a": account, "now": now}).scalar_one()
    event, request = str(uuid4()), str(payload.request_id)
    message = {"seq": seq, "event_id": event, "created_ms": now, "request_id": request,
               "character_id": payload.character_id, "source": "letter", "message_id": "proactive:" + request,
               "status": "completed", "content_blocks": result["content_blocks"], "model_called": True,
               "usage": response_usage(result, payload, "proactive"), "terminal_error": "", "idempotent_replay": False}
    keys = accounts.keys
    ciphertext = keys.seal(PURPOSE, _owner(account, event, seq, request),
                           json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode())
    db.execute(text("""INSERT INTO acct_letter_inbox
        (event_id,account_id,seq,request_id,room_hash,key_id,payload_cipher,expires_ms)
        VALUES (:event,:a,:seq,:request,:room,:key,:payload,:expires)"""),
        {"event": event, "a": account, "seq": seq, "request": request, "key": keys.current,
         "room": keys.digest(ROOM, account + ":" + payload.character_id),
         "payload": ciphertext, "expires": now + 30 * DAY_MS})
    if notify:
        db.execute(text("""INSERT INTO acct_apns_dispatch (event_id,registration_id,grant_id,expires_ms)
            SELECT :event,d.registration_id,:grant,:expires FROM acct_apns_device d
            JOIN acct_session s ON s.session_id=d.session_id AND s.account_id=d.account_id
            WHERE d.account_id=:a AND s.expires_ms>:now"""),
            {"event": event, "grant": grant.grant_id, "expires": now + 300_000, "a": account, "now": now})


def _watermark(db, account, *, lock=False):
    return db.execute(text("SELECT seq FROM acct_letter_cursor WHERE account_id=:a" + (locked(db) if lock else "")),
                      {"a": account}).scalar() or 0


def discard(db, keys, account, *, character=None, through=None, requests=None):
    """Share a transaction with an explicit inbox deletion or a cloud history deletion."""
    watermark = _watermark(db, account, lock=True)
    cutoff = watermark if through is None else min(watermark, through)
    params = {"a": account, "through": cutoff}
    sql = "DELETE FROM acct_letter_inbox WHERE account_id=:a AND seq<=:through"
    expanding = []
    if character:
        sql += " AND room_hash IN :rooms"
        expanding.append(bindparam("rooms", expanding=True))
        params["rooms"] = keys.digests(ROOM, account + ":" + character)
    if requests is not None:
        sql += " AND request_id IN :requests"
        expanding.append(bindparam("requests", expanding=True))
        params["requests"] = requests
    removed = db.execute(text(sql).bindparams(*expanding), params).rowcount
    return {"removed": removed, "through": cutoff}


def clear(accounts, session, payload):
    with accounts._begin() as db:
        require_session(db, accounts, session)
        return discard(db, accounts.keys, session.account_id, character=payload.character_id, through=payload.through)


def read(accounts, session, after):
    with accounts._begin() as db:
        require_session(db, accounts, session)
        watermark = _watermark(db, session.account_id)
        rows = db.execute(text("""SELECT * FROM acct_letter_inbox WHERE account_id=:a AND seq>:after
            AND expires_ms>:now ORDER BY seq LIMIT :n"""),
            {"a": session.account_id, "after": after, "now": accounts.now_ms(), "n": PAGE + 1}).all()
    # Never skip an unreadable page and silently advance the device's cursor.
    try:
        return {"items": [_open(accounts.keys, row) for row in rows[:PAGE]], "more": len(rows) > PAGE,
                "high_watermark": watermark}
    except (KeyRingError, ValueError):
        phone._fail("letter_inbox_unavailable", 503)


def event_target(accounts, session, event, include_message=False):
    with accounts._begin() as db:
        require_session(db, accounts, session)
        row = db.execute(text("""SELECT * FROM acct_letter_inbox WHERE event_id=:event AND account_id=:a
            AND expires_ms>:now"""), {"event": event, "a": session.account_id, "now": accounts.now_ms()}).first()
    if not row:
        phone._fail("notification_unavailable", 404)
    try:
        message = _open(accounts.keys, row)
    except (KeyRingError, ValueError):
        phone._fail("notification_unavailable", 404)
    target = {"event_id": event, "kind": "thread", "room": message["character_id"]}
    if include_message:
        target["message_id"] = message["message_id"]
    return target


def reseal(db, keys, limit):
    rows = db.execute(text("""SELECT * FROM acct_letter_inbox WHERE key_id<>:key ORDER BY event_id LIMIT :n"""),
                      {"key": keys.current, "n": limit}).all()
    moved = 0
    for row in rows:
        owner = _owner(row.account_id, row.event_id, row.seq, row.request_id)
        value = keys.open(PURPOSE, owner, row.key_id, row.payload_cipher)
        room = keys.digest(ROOM, row.account_id + ":" + json.loads(value)["character_id"])
        moved += db.execute(text("""UPDATE acct_letter_inbox SET payload_cipher=:c,key_id=:key,room_hash=:room
            WHERE event_id=:id AND key_id=:old"""), {"c": keys.seal(PURPOSE, owner, value), "key": keys.current,
                                                     "room": room, "id": row.event_id, "old": row.key_id}).rowcount
    return moved


def install(app, settings, gate):
    @app.get(INBOX)
    async def letter_inbox(request: Request, after: int = Query(0, ge=0, le=2**53 - 1)):
        session = phone._session(request, settings, phone=False)
        return private(await gate.runtime.run(read, gate.accounts, session, after))

    @app.post(INBOX + "/clear")
    async def clear_inbox(request: Request, payload: Clear):
        session = phone._session(request, settings, phone=False)
        return private(await gate.runtime.run(clear, gate.accounts, session, payload))

    @app.get(EVENTS + "/{event_id}")
    async def notification_target(request: Request, event_id: str, message: bool = False):
        session = phone._session(request, settings, phone=False)
        try:
            if str(UUID(event_id, version=4)) != event_id:
                raise ValueError
        except ValueError:
            phone._fail("notification_unavailable", 404)
        return private(await gate.runtime.run(event_target, gate.accounts, session, event_id, message))
