"""Only the world service opens world text. Authenticate immutable associations as well as row IDs."""
from __future__ import annotations

import json

from sqlalchemy import text

from ..accounts.keys import KeyRingError
from ..accounts.routes import problem

# Primary key, then additional metadata included in the authenticated context.
_FIELDS = {
    "player": (("player_id",), ("account_id",)),
    "entry": (("entry_id",), ("player_id", "post_id", "reply_to", "seq", "created_ms")),
    "action": (("player_id", "action_id"), ("operation", "created_ms")),
    "case": (("case_id",), ("entry_id", "seq", "created_ms", "status", "reason")),
    "report": (("case_id", "player_id"), ("created_ms", "reason")),
    "title": (("entry_id",), ()),
    "category": (("case_id",), ("category",)),
    "report_category": (("case_id", "player_id"), ("category",)),
    "penalty": (("case_id",), ("player_id", "entry_id", "post_id", "seq", "created_ms", "status",
                             "reason", "penalty", "violation_count", "until_ms", "lifted_ms")),
}


def _owner(kind, row):
    primary, context = _FIELDS[kind]
    return json.dumps([row[k] for k in primary + context], separators=(",", ":"))


def seal(keys, kind, row, body):
    payload = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode()
    return keys.seal("world-" + kind, _owner(kind, row), payload)


def unseal(keys, kind, row):
    try:
        value = keys.open("world-" + kind, _owner(kind, row), row["key_id"], row["payload_cipher"])
        return json.loads(value)
    except (KeyRingError, ValueError):
        raise problem("world_unavailable", 503) from None


def reseal(db, keys, limit):
    moved = 0
    for kind, (primary, _) in _FIELDS.items():
        table = "acct_world_" + kind
        sql = f"SELECT * FROM {table} WHERE key_id<>:key ORDER BY {','.join(primary)} LIMIT :n"
        rows = db.execute(text(sql), {"key": keys.current, "n": limit}).mappings().all()
        where = " AND ".join(f"{k}=:{k}" for k in primary)
        # Do not overwrite a concurrent nickname change or moderation decision.
        update = text(f"""UPDATE {table} SET key_id=:key,payload_cipher=:cipher
            WHERE {where} AND payload_cipher=:previous""")
        for row in rows:
            body = unseal(keys, kind, row)
            params = {k: row[k] for k in primary}
            params.update(key=keys.current, cipher=seal(keys, kind, row, body),
                          previous=row["payload_cipher"])
            moved += db.execute(update, params).rowcount
    return moved
