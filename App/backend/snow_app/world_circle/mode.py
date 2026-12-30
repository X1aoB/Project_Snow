"""Only the verified online owner may append a change under the world write cursor."""
from ..accounts.routes import problem
from . import contracts as api
from .access import Database


def current(tx: Database):
    row = tx.query("""SELECT revision, read_only, changed_ms FROM acct_world_mode
        ORDER BY revision DESC LIMIT 1""").first()
    if row is None:
        return dict(revision=0, read_only=False, changed_ms=None)
    return dict(revision=row.revision, read_only=bool(row.read_only), changed_ms=row.changed_ms)


def change(tx: Database, payload: api.Mode, *, operator: str):
    previous = current(tx)
    if payload.revision != previous["revision"]:
        raise problem("world_mode_changed", 409)
    if previous["read_only"] == payload.read_only:
        return {"mode": previous}
    revision = previous["revision"] + 1
    tx.query("""INSERT INTO acct_world_mode (revision,read_only,changed_ms,operator)
        VALUES (:revision,:value,:now,:operator)""",
        revision=revision, value=int(payload.read_only), now=tx.now, operator=operator)
    return {"mode": dict(revision=revision, read_only=payload.read_only, changed_ms=tx.now)}
