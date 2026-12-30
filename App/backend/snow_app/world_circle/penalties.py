"""Manual sanctions survive content deletion, but are scoped to one case and one public identity."""
from __future__ import annotations

from ..accounts.routes import problem
from ..accounts.store import DAY_MS
from .access import Database
from .retention import live_post
from .sealing import seal, unseal

TYPES = ("warn", "mute_7d", "mute_30d", "mute_forever")
_DAYS = {"mute_7d": 7, "mute_30d": 30}

# At expiry, project the same state as after the cascade, even if maintenance
# has not run yet. This also closes pending reports without issuing a sanction.
LIVE_CASE = """FROM acct_world_case c JOIN acct_world_entry e ON e.entry_id=c.entry_id
    JOIN acct_world_entry root ON root.entry_id=e.post_id
    WHERE root.created_ms>:world_cutoff"""
CASES = f"""(
    SELECT c.case_id,c.entry_id,c.seq,c.created_ms,c.status,c.reason,c.key_id,c.payload_cipher,
           e.player_id,e.post_id,0 AS deleted,root.created_ms AS root_ms
        {LIVE_CASE}
    UNION ALL
    SELECT m.case_id,m.entry_id,m.seq,m.created_ms,m.status,m.reason,m.key_id,m.payload_cipher,
           m.player_id,m.post_id,1 AS deleted,NULL AS root_ms
        FROM acct_world_penalty m
        WHERE NOT EXISTS (SELECT 1 {LIVE_CASE} AND c.case_id=m.case_id)
    ) c"""


def pin_live_case(tx: Database, case_id: str):
    # An operator acting just before expiry may still need the live case to
    # complete a decision. Purge skips this post until the transaction commits.
    if tx.db.dialect.name == "postgresql":
        tx.query(f"""SELECT root.entry_id {LIVE_CASE}
            AND c.case_id=:id FOR KEY SHARE OF root""", id=case_id).first()


def standing(tx: Database, player: str):
    """There can be overlapping bans. Lifting one does not invalidate a different case."""
    result = {"mute": None, "violation_count": 0}
    if not player:
        return result
    rows = tx.query(f"""SELECT m.*, COALESCE(c.status,m.status) AS effective
        FROM acct_world_penalty m LEFT JOIN acct_world_case c ON c.case_id=m.case_id
        AND {live_post("m.post_id")}
        WHERE m.player_id=:who
        ORDER BY CASE WHEN m.until_ms IS NULL THEN 0 ELSE 1 END, m.until_ms DESC, m.seq DESC""",
        who=player).mappings()
    for row in rows:
        unseal(tx.keys, "penalty", row)
        if row["effective"] == "restored":
            continue
        result["violation_count"] += 1
        if (result["mute"] or row["penalty"] == "warn" or row["lifted_ms"] is not None
                or (row["until_ms"] is not None and row["until_ms"] <= tx.now)):
            continue
        result["mute"] = {"case_id": row["case_id"], "reason": row["reason"], "until_ms": row["until_ms"],
                          "can_appeal": row["effective"] == "removed"}
    return result


def record(tx, row):
    sanction = tx.query("SELECT * FROM acct_world_penalty WHERE case_id=:case",
                        case=row["case_id"]).mappings().first()
    if sanction:
        unseal(tx.keys, "penalty", sanction)
    if row["deleted"] and sanction is None:
        raise problem("world_case_missing", 404)
    return sanction


def fields(row, sanction):
    """Safe for the author and the administrator. Never shown to reporters."""
    return {"penalty": sanction["penalty"] if sanction else None,
            "violation_count": sanction["violation_count"] if sanction else 0,
            "until_ms": sanction["until_ms"] if sanction else None,
            "lifted": bool(sanction and (sanction["lifted_ms"] is not None or row["status"] == "restored")),
            "deleted": bool(row["deleted"])}


def issue(tx, row, history, action, reason):
    days = _DAYS.get(action)
    tx.insert("penalty", history, case_id=row["case_id"], player_id=row["player_id"],
              post_id=row["post_id"], entry_id=row["entry_id"], created_ms=row["created_ms"],
              seq=tx.seq, reason=reason, penalty=action, status="removed",
              violation_count=standing(tx, row["player_id"])["violation_count"] + 1,
              until_ms=tx.now + days * DAY_MS if days else None, lifted_ms=None)


def advance(tx, row, sanction, status, history, *, unmute=False):
    """Advance a live case and its durable sanction in the same serialized write."""
    if not row["deleted"]:
        updated = {**row, "seq": tx.seq, "status": status}
        result = tx.query("""UPDATE acct_world_case
            SET status=:status,seq=:seq,key_id=:key,payload_cipher=:body
            WHERE case_id=:id AND status=:previous""", status=status, seq=tx.seq, key=tx.keys.current,
            body=seal(tx.keys, "case", updated, history), id=row["case_id"], previous=row["status"])
        if result.rowcount != 1:
            raise problem("world_case_conflict", 409)
    if sanction:
        lifted = sanction["lifted_ms"]
        if (unmute or status == "restored") and lifted is None:
            lifted = tx.now
        updated = {**sanction, "seq": tx.seq, "status": status, "lifted_ms": lifted}
        result = tx.query("""UPDATE acct_world_penalty SET status=:status,seq=:seq,lifted_ms=:lift,
            key_id=:key,payload_cipher=:body WHERE case_id=:id AND seq=:previous""",
            status=status, seq=tx.seq, lift=lifted, key=tx.keys.current, id=row["case_id"],
            previous=sanction["seq"], body=seal(tx.keys, "penalty", updated, history))
        if result.rowcount != 1:
            raise problem("world_case_conflict", 409)
