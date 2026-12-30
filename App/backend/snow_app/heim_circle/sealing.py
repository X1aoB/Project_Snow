"""Host-key encryption, including the actor, likes and cost receipts. Bind each value to its own row."""
from __future__ import annotations

import json

from sqlalchemy import inspect, text

from ..accounts.keys import KeyRingError
from ..accounts.routes import problem

# The first field of each tuple is the identifier within this account. Status
# is authenticated as well, so replaying a pending blob over a result fails.
_FIELDS = {
    "entry": ("entry_id", "post_id", "reply_to", "seq", "created_ms"),
    "notice": ("notification_id", "entry_id", "seq", "created_ms"),
    "request": ("request_id", "operation", "started_ms", "status"),
    "auto": ("grant_id",),
    "schedule": ("task_id", "post_id", "target_id", "priority", "due_ms"),
}


def _owner(kind, row):
    return json.dumps([row["account_id"], *(row[key] for key in _FIELDS[kind])], separators=(",", ":"))


def seal(keys, kind, row, payload):
    value = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    return keys.seal("heim-" + kind, _owner(kind, row), value)


def unseal(keys, kind, row):
    try:
        return json.loads(keys.open("heim-" + kind, _owner(kind, row), row["key_id"], row["payload_cipher"]))
    except (KeyRingError, ValueError):
        raise problem("heim_unavailable", 503) from None


def reseal(db, keys, limit):
    moved = 0
    for kind, (identifier, *_) in _FIELDS.items():
        table = "acct_heim_" + kind
        if kind in {"auto", "schedule"} and not inspect(db).has_table(table):
            continue
        select = f"SELECT * FROM {table} WHERE key_id<>:key ORDER BY account_id,{identifier} LIMIT :n"
        rows = db.execute(text(select), {"key": keys.current, "n": limit}).mappings().all()
        for row in rows:
            value = unseal(keys, kind, row)
            # A concurrent reaction or completed generation takes precedence.
            moved += db.execute(text(f"""UPDATE {table} SET key_id=:key,payload_cipher=:cipher
                WHERE account_id=:a AND {identifier}=:id AND payload_cipher=:previous"""),
                dict(a=row["account_id"], id=row[identifier], previous=row["payload_cipher"],
                     key=keys.current, cipher=seal(keys, kind, row, value))).rowcount
    return moved
