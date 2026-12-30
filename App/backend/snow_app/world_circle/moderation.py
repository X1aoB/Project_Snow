"""One active case per entry. Only small status receipts leave the review surface."""
from __future__ import annotations

from uuid import uuid4

from ..accounts.routes import problem
from . import contracts as api
from . import penalties
from .access import PROFILE_FIELDS, TITLE_FIELDS, Database, Viewer, visible
from .retention import RETENTION_MS
from .sealing import unseal

_NEW = ("politics", "sexual", "illegal")


def _reason(tx, row, reporter=None):
    legacy = row["reason"]
    if legacy != "other":
        return legacy
    if reporter:
        kind = "report_category"
        detail = tx.query("""SELECT * FROM acct_world_report_category
            WHERE case_id=:case AND player_id=:who""", case=row["case_id"], who=reporter).mappings().first()
    else:
        kind = "category"
        detail = tx.query("SELECT * FROM acct_world_category WHERE case_id=:case",
                          case=row["case_id"]).mappings().first()
    if not detail:
        return legacy
    unseal(tx.keys, kind, detail)
    return detail["category"]


def _notify(tx, kind):
    if tx.direct:
        # Owner-only management is in-app. No external moderation or mail outbox.
        return
    tx.query("""INSERT INTO acct_world_email_outbox (mail_id,kind,next_ms)
        VALUES (:id,:kind,:now)""", id=uuid4().hex, kind=kind, now=tx.now)


def _pending(tx, target, reason):
    # All callers hold the world write cursor. Owner cleanup can create a
    # case without fabricating a player report or notifying anyone.
    case_id = tx.query("""SELECT case_id FROM acct_world_case
        WHERE entry_id=:id AND status='pending'""", id=target).scalar_one_or_none()
    if not case_id:
        case_id = "wr_" + uuid4().hex
        tx.insert("case", {}, case_id=case_id, entry_id=target, seq=tx.seq,
                  created_ms=tx.now, status="pending", reason="other" if reason in _NEW else reason)
        if reason in _NEW:
            tx.insert("category", {}, case_id=case_id, category=reason)
    return case_id


def report(tx: Viewer, payload: api.Report):
    entry = tx.target(payload.post_id, payload.comment_id)
    if entry["player_id"] == tx.player:
        raise problem("world_entry_missing", 404)
    target = entry["entry_id"]
    previous = tx.query("""SELECT r.* FROM acct_world_report r JOIN acct_world_case c ON c.case_id=r.case_id
        WHERE c.entry_id=:id AND r.player_id=:viewer""", id=target).mappings().first()
    if previous:
        if (_reason(tx, previous, tx.player) != payload.reason
                or unseal(tx.keys, "report", previous) != payload.text):
            raise problem("world_case_conflict", 409)
        return {"case_id": previous["case_id"]}

    tx.record_action("report")
    legacy = "other" if payload.reason in _NEW else payload.reason
    case_id = _pending(tx, target, payload.reason)
    tx.insert("report", payload.text, case_id=case_id, player_id=tx.player,
              reason=legacy, created_ms=tx.now)
    if payload.reason in _NEW:
        tx.insert("report_category", {}, case_id=case_id, player_id=tx.player, category=payload.reason)
    _notify(tx, "report")
    return {"case_id": case_id}


def _history(tx, row):
    if row["deleted"]:
        sanction = penalties.record(tx, row)
        return unseal(tx.keys, "penalty", sanction)
    return unseal(tx.keys, "case", row)


def _decision_reason(tx, row, sanction, history):
    if sanction:
        return sanction["reason"]
    return history.get("decision", {}).get("reason") or _reason(tx, row)


def cases(tx: Viewer, payload: api.Page):
    def view(row):
        # Authenticate status before projecting. No evidence, actor names,
        # contact info, reporter identity, admin notes or appeal text.
        history = _history(tx, row)
        reporter = row["own_reason"] is not None
        if reporter:
            reason = _reason(tx, {"case_id": row["case_id"], "reason": row["own_reason"]}, tx.player)
            fields = {}
        else:
            sanction = penalties.record(tx, row)
            reason = _decision_reason(tx, row, sanction, history)
            fields = penalties.fields(row, sanction)
        return {"case_id": row["case_id"], "role": "reporter" if reporter else "author",
                "post_id": row["post_id"], "comment_id": _comment_id(row),
                "created_ms": row["created_ms"], "expires_ms": _expires(row), "status": row["status"],
                "reason": reason, **fields,
                "can_appeal": not reporter and row["status"] == "removed"}

    return tx.page(payload, f"""SELECT c.*, r.reason AS own_reason FROM {penalties.CASES}
        LEFT JOIN acct_world_report r ON c.deleted=0 AND r.case_id=c.case_id AND r.player_id=:viewer
        WHERE (r.player_id=:viewer OR
            (c.player_id=:viewer AND c.status IN ('removed','appealing','upheld','restored')))""", "c", view)


def _comment_id(row):
    return row["entry_id"] if row["entry_id"] != row["post_id"] else None


def _expires(row):
    return None if row["deleted"] else row["root_ms"] + RETENTION_MS


def appeal(tx: Viewer, payload: api.Appeal):
    penalties.pin_live_case(tx, payload.case_id)
    row = tx.query(f"""SELECT c.* FROM {penalties.CASES}
        WHERE c.case_id=:id AND c.player_id=:viewer AND c.status NOT IN ('pending','dismissed')""",
        id=payload.case_id).mappings().first()
    if not row:
        raise problem("world_case_missing", 404)
    history = _history(tx, row)
    if row["status"] == "removed":
        tx.record_action("appeal")
        history["appeal"] = {"text": payload.text, "created_ms": tx.now}
        penalties.advance(tx, row, penalties.record(tx, row), "appealing", history)
        _notify(tx, "appeal")
    elif history.get("appeal", {}).get("text") != payload.text:
        raise problem("world_case_conflict", 409)
    return {"case_id": payload.case_id}


# Only the separately authenticated owner surface can read these projections.
def _reports(tx: Database, case_id, *, limit, offset=0):
    # All reporters remain anonymous to the operator. Equal timestamps
    # still have a deterministic order, independent of the nickname.
    rows = tx.query("""SELECT * FROM acct_world_report
        WHERE case_id=:case ORDER BY created_ms,player_id LIMIT :n OFFSET :offset""",
        case=case_id, n=limit + 1, offset=offset).mappings().all()
    return {"items": [{"reason": _reason(tx, row, row["player_id"]), "text": unseal(tx.keys, "report", row),
                       "created_ms": row["created_ms"]} for row in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit else None}


def reports(tx: Database, payload: api.ReportPage):
    if not tx.query(f"SELECT 1 {penalties.LIVE_CASE} AND c.case_id=:id", id=payload.case_id).first():
        raise problem("world_case_missing", 404)
    return _reports(tx, payload.case_id, limit=payload.limit, offset=payload.offset)


def _context(tx, row):
    if row["deleted"]:
        return {"title": "", "text": None, "context": []}
    # Keep evidence bounded to the post, the immediate parent, and at most three direct replies.
    entries = tx.query(f"""SELECT e.*, {PROFILE_FIELDS}, {TITLE_FIELDS} FROM acct_world_entry e
        JOIN acct_world_player p ON p.player_id=e.player_id
        LEFT JOIN acct_world_title t ON t.entry_id=e.entry_id
        WHERE e.post_id=:post AND (e.entry_id=:post OR e.entry_id=:id
            OR e.entry_id=(SELECT reply_to FROM acct_world_entry WHERE entry_id=:id)
            OR e.entry_id IN (SELECT d.entry_id FROM acct_world_entry d
                WHERE d.post_id=:post AND d.entry_id<>:id AND (
                    d.reply_to=:id OR (:post=:id AND d.reply_to IS NULL))
                ORDER BY d.seq LIMIT 3))
        ORDER BY e.seq LIMIT 6""", id=row["entry_id"], post=row["post_id"]).mappings()
    title, body, context = "", None, []
    for item in entries:
        value = unseal(tx.keys, "entry", item)
        if item["entry_id"] == row["post_id"]:
            title = tx.title(item, value)
        if item["entry_id"] == row["entry_id"]:
            body = value
        elif len(context) < 5:
            context.append({"author": tx.profile_view(item), "text": value, "created_ms": item["created_ms"],
                            "relation": "post" if item["entry_id"] == row["post_id"] else
                                        "reply" if item["reply_to"] == row["entry_id"] or
                                        row["entry_id"] == row["post_id"] else "parent"})
    if body is None:  # The owner deleted the content during the read.
        raise problem("world_case_missing", 404)
    return {"title": title, "text": body, "context": context}


def queue(tx: Database, payload: api.Queue):
    def view(row):
        preview = ({"items": [], "next_offset": None} if row["deleted"] else
                   _reports(tx, row["case_id"], limit=3))
        sanction = penalties.record(tx, row)
        position = penalties.standing(tx, row["player_id"])
        history = _history(tx, row)
        return {"case_id": row["case_id"], "status": row["status"], "created_ms": row["created_ms"],
                "reason": _decision_reason(tx, row, sanction, history),
                "post_id": row["post_id"], "comment_id": _comment_id(row), "expires_ms": _expires(row),
                "author": tx.profile_view(row), **_context(tx, row),
                "report_count": row["report_count"], "reports": preview["items"],
                "next_offset": preview["next_offset"], "history": history,
                **penalties.fields(row, sanction), **position}

    page = tx.page(payload, f"""SELECT c.*, {PROFILE_FIELDS},
        (SELECT COUNT(*) FROM acct_world_report r
         WHERE c.deleted=0 AND r.case_id=c.case_id) AS report_count
        FROM {penalties.CASES}
        JOIN acct_world_player p ON p.player_id=c.player_id WHERE (:state='' OR c.status=:state)""",
        "c", view, state=payload.status or "")
    return {**page, "server_ms": tx.now}


def entries(tx: Database, payload: api.OwnerPage):
    """Public content only, including unreported items. No personal block list applies to this role."""
    def view(row):
        body = unseal(tx.keys, "entry", row)
        comment_id = _comment_id(row)
        root_body = body
        if comment_id and row["title_key"] is None:
            # Old posts have no explicit title. Give the owner the same first
            # line as the public list, without an extra query per comment.
            root_body = unseal(tx.keys, "entry", {
                "entry_id": row["post_id"], "post_id": row["post_id"], "player_id": row["root_player"],
                "reply_to": None, "created_ms": row["root_ms"], "seq": row["root_seq"],
                "key_id": row["root_key"], "payload_cipher": row["root_cipher"],
            })
        return {"post_id": row["post_id"], "comment_id": comment_id,
                "title": tx.title(row, root_body),
                "text": body, "author": tx.profile_view(row), "created_ms": row["created_ms"],
                "expires_ms": row["root_ms"] + RETENTION_MS}

    kind = "e.entry_id=e.post_id" if payload.kind == "post" else "e.entry_id<>e.post_id"
    page = tx.page(payload, f"""SELECT e.*,root.created_ms AS root_ms,{PROFILE_FIELDS},{TITLE_FIELDS},
        root.player_id AS root_player, root.seq AS root_seq, root.key_id AS root_key,
        CASE WHEN e.entry_id<>e.post_id AND t.entry_id IS NULL THEN root.payload_cipher END AS root_cipher
        FROM acct_world_entry e JOIN acct_world_entry root ON root.entry_id=e.post_id
        JOIN acct_world_player p ON p.player_id=e.player_id
        LEFT JOIN acct_world_title t ON t.entry_id=e.post_id
        WHERE {kind} AND {visible("e", root="root")}""", "e", view)
    return {**page, "server_ms": tx.now}


def cleanup(tx: Database, payload: api.Cleanup, *, operator: str):
    # A concurrent deletion, removal or expiration is not permission to act
    # on the parent or another reply. Pin and match both identifiers.
    lock = " FOR KEY SHARE OF root" if tx.db.dialect.name == "postgresql" else ""
    row = tx.query(f"""SELECT e.* FROM acct_world_entry e
        JOIN acct_world_entry root ON root.entry_id=e.post_id
        WHERE e.post_id=:post AND e.entry_id=:id AND {visible("e", root="root")}{lock}""",
        post=payload.post_id, id=payload.comment_id or payload.post_id).mappings().first()
    if not row:
        raise problem("world_entry_missing", 404)
    unseal(tx.keys, "entry", row)
    case_id = _pending(tx, row["entry_id"], payload.reason)
    return decide(tx, api.Decision(case_id=case_id, action="remove", text=payload.text,
                                   reason=payload.reason), operator=operator)


_TRANSITIONS = {
    "dismiss": ("pending", "dismissed", "decision"),
    "remove": ("pending", "removed", "decision"),
    "uphold": ("appealing", "upheld", "resolution"),
    "restore": ("appealing", "restored", "resolution"),
    **{action: ("pending", "removed", "decision") for action in penalties.TYPES},
}


def decide(tx: Database, payload: api.Decision, *, operator: str = ""):
    penalties.pin_live_case(tx, payload.case_id)
    row = tx.query(f"SELECT * FROM {penalties.CASES} WHERE case_id=:id",
                   id=payload.case_id).mappings().first()
    if not row:
        raise problem("world_case_missing", 404)
    action = payload.action
    if payload.reason and action not in penalties.TYPES and not (action == "remove" and operator):
        raise problem("invalid_request")
    history = _history(tx, row)
    sanction = penalties.record(tx, row)
    if action == "unmute":
        if not sanction or sanction["penalty"] == "warn" or row["status"] == "restored":
            raise problem("world_case_conflict", 409)
        before = after = row["status"]
        field = "unmute"
    else:
        before, after, field = _TRANSITIONS[action]
    event = {"action": action, "text": payload.text}
    if operator:
        event["operator"] = operator
    if payload.reason:
        event["reason"] = payload.reason
    if row["status"] == before and field not in history:
        history[field] = {**event, "created_ms": tx.now}
        penalties.advance(tx, row, sanction, after, history, unmute=action == "unmute")
        if action in penalties.TYPES:
            penalties.issue(tx, row, history, action, payload.reason or _reason(tx, row))
    elif row["status"] != after or any(history.get(field, {}).get(k) != event.get(k)
                                       for k in ("action", "text", "reason", "operator")):
        raise problem("world_case_conflict", 409)
    return {"case_id": payload.case_id, "status": after}
