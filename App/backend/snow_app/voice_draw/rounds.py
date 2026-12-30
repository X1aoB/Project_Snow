"""One enrollment per character per round. No keys, provider IDs or audio in the request cache."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import bindparam, text

from ..accounts.store import AccountError


def _digest(*parts):
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()


def _request(subject, round_id, character):
    return "voice-draw:" + _digest(subject, round_id, character)


def reserve_draw(store, subject, payload):
    """Commit before contacting the provider. A missing reply never releases this reservation."""
    now = datetime.now(UTC)
    with store.begin() as db:
        inserted = db.execute(text("""
            INSERT INTO public_request_cache
                (request_id,subject_hash,request_hash,status,response_json,created_at,expires_at)
            VALUES (:id,:subject,:hash,'processing',NULL,:now,:expires)
            ON CONFLICT (request_id) DO NOTHING
        """), {"id": _request(subject, payload.round_id, payload.character_id), "subject": subject,
               "hash": _digest(payload.credential), "now": now, "expires": now + timedelta(days=30)})
        if not inserted.rowcount:
            return False
        # A duplicate consumes neither a second enrollment nor another slot in the hourly allowance.
        store._consume_limits(db, subject, [("voice_draw_hour", "hour", 30)], now)
        return True


def record_draw(store, subject, payload, voice, state, *, poll=False):
    """Only a matching provider reply can mark the exact candidate ready, including later review."""
    request = _request(subject, payload.round_id, payload.character_id)
    fingerprint = _digest(payload.credential, request, voice)
    with store.begin() as db:
        db.execute(text("""
            UPDATE public_request_cache SET status='completed',request_hash=:fingerprint,response_json=:result
            WHERE request_id=:id AND subject_hash=:subject AND request_hash=:expected AND status=:status
        """), {"id": request, "subject": subject, "fingerprint": fingerprint, "result": json.dumps(state),
               "expected": fingerprint if poll else _digest(payload.credential),
               "status": "completed" if poll else "processing"})


def _check_receipts(db, subject, payload):
    expected = {}
    for choice in payload.choices:
        request = _request(subject, payload.round_id, choice.character_id)
        expected[request] = _digest(payload.credential, request, choice.voice_id)
    if len(expected) != len(payload.choices):
        raise AccountError("voice_conflict")
    rows = db.execute(text("""
        SELECT request_id,request_hash FROM public_request_cache
        WHERE request_id IN :ids AND subject_hash=:subject AND status='completed'
            AND response_json=:ready AND expires_at>:now
    """).bindparams(bindparam("ids", expanding=True)),
                      {"ids": list(expected), "subject": subject, "ready": json.dumps("ready"),
                       "now": datetime.now(UTC)})
    if dict(rows.tuples().all()) != expected:
        raise AccountError("voice_conflict")


def _view(store, row):
    # Keep the sealed "voices" in the legacy shape: old servers validate every field on save.
    # Round tags live alongside "voices", inside the same ciphertext, and follow exact IDs only.
    if not row or row["data"].get("private_import"):
        return None
    view = store._voice_view(row)
    for character, tags in row["data"].get("draw_rounds", {}).items():
        entry = view["voices"].get(character)
        if not entry:
            continue
        if tags.get("round_id"):
            entry["round_id"] = tags["round_id"]
        for item in entry["hand"]:
            if batch := tags["cards"].get(item["voice"]):
                item["round_id"] = batch
    return view


def collection(store, account):
    with store._begin() as db:
        return _view(store, store._voice_row(db, account))


def _save(data, character, entry):
    previous = data.setdefault("draw_rounds", {}).get(character, {})
    old = data["voices"].get(character, {})
    if old.get("pending"):
        # An unresolved request can be reconciled, never displaced by another reservation or choice.
        if entry["kept"] != old.get("kept", "") or (entry["pending"] and
                entry.get("round_id") != previous.get("round_id")):
            raise AccountError("voice_conflict")
    cards = {}
    for item in entry["hand"]:
        # Old clients can still save a review update or pin an existing card.
        tag = item.pop("round_id", None) or previous.get("cards", {}).get(item["voice"])
        if tag:
            cards[item["voice"]] = tag
    batch = entry.pop("round_id", None)
    if batch or cards:
        data["draw_rounds"][character] = {"round_id": batch, "cards": cards}
    else:
        data["draw_rounds"].pop(character, None)
    data["voices"][character] = entry


def _adopt(data, payload, now):
    for choice in payload.choices:
        character, voice = choice.character_id, choice.voice_id
        entry = data["voices"].get(character)
        tags = data.get("draw_rounds", {}).get(character, {})
        if (not entry or entry.get("pending") or entry.get("kept", "") != choice.previous
                or tags.get("cards", {}).get(voice) != payload.round_id):
            raise AccountError("voice_conflict")
        hand = entry["hand"]
        card = next((c for c in hand if c["voice"] == voice and c["state"] == "ready"), None)
        if not card or voice == choice.previous:
            raise AccountError("voice_conflict")
        hand.remove(card)
        tags["cards"].pop(voice)
        if choice.previous:
            hand.insert(0, {"voice": choice.previous, "state": "ready", "saved": True,
                            "clip": entry.get("kept_clip") or "previous", "at": now})
        entry.update(kept=voice, kept_clip=card["clip"], paused=False, pending=False)


def update_collection(store, account, subject, payload, entry=None):
    """One compare-and-swap for the whole confirmed list, independent of the automatic speech setting."""
    with store._begin("voice_conflict") as db:
        row = store._voice_row(db, account)
        if not row or row["data"].get("private_import") or payload.credential != "vkey1." + row["voice_line_id"]:
            raise AccountError("line_expired")
        if payload.revision != row["revision"]:
            raise AccountError("voice_conflict")
        if payload.action == "adopt":
            _check_receipts(db, subject, payload)
            _adopt(row["data"], payload, store.now_ms())
        else:
            _save(row["data"], payload.character_id, entry)
        line = row["voice_line_id"]
        sealed = store.keys.seal("voice", account + ":" + line, json.dumps(row["data"]).encode())
        changed = db.execute(text("""
            UPDATE acct_voice SET revision=revision+1,data_cipher=:sealed,key_id=:key
            WHERE account_id=:account AND voice_line_id=:line AND revision=:revision AND expires_ms>:now
        """), {"account": account, "line": line, "revision": payload.revision, "now": store.now_ms(),
               "sealed": sealed, "key": store.keys.current})
        if changed.rowcount != 1:
            raise AccountError("voice_conflict")
        return _view(store, store._voice_row(db, account))
