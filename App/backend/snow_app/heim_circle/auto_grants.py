"""Account-bound Heim consent, separate from both letters and single invitations."""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import text

from ..accounts.hosted_letters import locked, require_session
from ..accounts.routes import DOCUMENTS, problem
from ..accounts.store import DAY_MS, hosted_line
from ..hosted_letters import _put, _read, _utc
from ..public_security import PublicSecurityError
from ..public_subscription import PROVIDER as SUBSCRIPTION
from ..session_context import _sign, _verify
from . import contracts as api
from .plan_rules import BUDGETS, RULES
from .sealing import seal, unseal
from .weather import CITIES

NOTICE = "heim-auto-v1"
CHALLENGE = b"project-snow-heim-auto-approval-1\x00"
HEARTBEAT = "heim_worker_v1"
CHANGED = "heim_auto_line_changed"
INACTIVE_MS = 3 * DAY_MS


def _hash(*values):
    return hashlib.sha256(json.dumps(values, separators=(",", ":")).encode()).hexdigest()


def invalidate_line(db, account_id):
    """The account store calls this inside a line/model replacement, revoke or closure."""
    db.execute(text("UPDATE acct_heim_auto SET invalidated=1,next_ms=NULL WHERE account_id=:a"),
               {"a": account_id})
    db.execute(text("DELETE FROM acct_heim_schedule WHERE account_id=:a"), {"a": account_id})


def revoke_for_device(accounts, session):
    """An account switching to device-only chat leaves its hosted key in place."""
    with accounts._begin() as db:
        require_session(db, accounts, session)
        invalidate_line(db, session.account_id)


def worker_enabled(settings):
    return bool(settings.accounts_v1 and settings.heim_circle_v1 and settings.heim_auto_v1
                and settings.heim_auto_worker_v1)


def _worker_key(settings, accounts):
    scope = _hash(NOTICE, settings.data_version, settings.state_key_id, settings.weather_v1,
                  sorted(set(settings.enabled_providers) - {SUBSCRIPTION}))
    return accounts.keys.digest("heim-worker", scope)


def heartbeat(settings, accounts):
    # The verification store supplies short-lived presence only, with a distinct
    # key and purpose. No permission for any other feature is read or written.
    if worker_enabled(settings):
        now = accounts.now()
        with accounts._begin() as db:
            _put(db, _worker_key(settings, accounts), HEARTBEAT, now, now + timedelta(seconds=45))


def available(feed, settings, accounts):
    if not worker_enabled(settings):
        return False
    row = _read(feed.db, _worker_key(settings, accounts), HEARTBEAT)
    return bool(row and _utc(row.verified_at) <= accounts.now() < _utc(row.expires_at))


def local_day(ms, offset):
    return datetime.fromtimestamp((ms + offset * 60_000) / 1000, UTC).date()


def start_ms(ms, offset):
    return ms - (ms + offset * 60_000) % DAY_MS


def clock_fields(payload, settings):
    if payload.city and (not settings.weather_v1 or payload.city not in CITIES):
        raise problem("heim_city_invalid")
    return {name: getattr(payload, name) for name in api.Clock.model_fields}


def line_binding(payload):
    # The device supplies the original public credential on each foreground
    # tick. Neither this token nor the opened key is saved in the grant.
    return _hash(NOTICE, payload.provider, payload.model, payload.reasoning_effort, payload.credential)


def _hosted(feed, session_id):
    line, reason = hosted_line(feed.db, feed.account, session_id, feed.now, DOCUMENTS["key_hosting"])
    if line and not line["model"]:
        return None, "line_model_required"
    return line, reason


def _scope(feed, grant):
    scope = (NOTICE, feed.account, feed.session.session_id, grant["grant_id"],
             grant["tier"], grant.get("budget_id", ""))
    if not grant["enabled"]:
        # A fee dialog opened before a hosting renewal or a model selection
        # cannot turn that separate action into permission to start billing.
        line = feed.query("""SELECT l.line_id,l.provider,l.model,c.accepted_ms FROM acct_line l
            LEFT JOIN acct_consent c ON c.account_id=l.account_id AND c.document='key_hosting'
                AND c.version=:version AND c.withdrawn_ms IS NULL
            WHERE l.account_id=:a""", version=DOCUMENTS["key_hosting"]).first()
        if line:
            return _hash(*scope, *line)
    return _hash(*scope)


def nonce(feed, grant, settings):
    return _sign(settings, {"context": _scope(feed, grant), "expires": feed.now + 300_000},
                 CHALLENGE, 1024)


def default():
    return dict(enabled=False, background=False, hosted=False, provider="", model="", stopped_reason="",
                tier="standard",
                city="", offset=480, quiet_start=RULES.quiet[0], quiet_end=RULES.quiet[1], grant_id="")


def load(feed):
    row = feed.query("SELECT * FROM acct_heim_auto WHERE account_id=:a" + locked(feed.db)).mappings().first()
    if not row:
        return default()
    grant = unseal(feed.keys, "auto", row)
    # Preserve pre-tier consent at its original limits. New players and old
    # records with no active consent start on standard, always switched off.
    grant.setdefault("tier", "active" if grant["enabled"] else "standard")
    if row["invalidated"] and grant["enabled"]:
        return stop(feed, grant, CHANGED)
    return grant


def next_due(feed, grant):
    if not grant["enabled"]:
        return None
    paused = max(grant.get("busy_until", 0), grant.get("resume_ms", 0))
    if paused > feed.now:
        return paused
    midnight = start_ms(feed.now, grant["offset"]) + DAY_MS
    due = feed.query("SELECT MIN(due_ms) FROM acct_heim_schedule WHERE account_id=:a").scalar()
    return min(due or midnight, midnight)


def save(feed, grant):
    next_ms = None
    if (grant["enabled"] and grant["background"]
            and feed.now - grant["last_open_ms"] < INACTIVE_MS):
        next_ms = min(next_due(feed, grant), grant["expires_ms"], grant["last_open_ms"] + INACTIVE_MS)
    cipher = seal(feed.keys, "auto", {"account_id": feed.account, **grant}, grant)
    feed.query("""INSERT INTO acct_heim_auto (account_id,grant_id,key_id,payload_cipher,next_ms)
        VALUES (:a,:id,:key,:cipher,:due) ON CONFLICT (account_id) DO UPDATE SET
        grant_id=EXCLUDED.grant_id,key_id=EXCLUDED.key_id,payload_cipher=EXCLUDED.payload_cipher,
        next_ms=EXCLUDED.next_ms,invalidated=0""",
        id=grant["grant_id"], key=feed.keys.current, cipher=cipher, due=next_ms)
    return grant


def stop(feed, grant, reason=""):
    feed.query("DELETE FROM acct_heim_schedule WHERE account_id=:a")
    # Rotate even an already-disabled grant. Otherwise an old confirmation
    # page could re-enable a grant after the owner pressed stop elsewhere.
    disabled = default()
    disabled.update({name: grant[name] for name in api.Clock.model_fields})
    disabled.update(grant_id=str(uuid4()), stopped_reason=reason, tier=grant["tier"])
    if "last_posts" in grant:
        disabled["last_posts"] = grant["last_posts"]
    return save(feed, disabled)


def current(feed, settings):
    grant = load(feed)
    if not grant["enabled"]:
        return grant
    if (grant["notice_version"] != NOTICE or grant["provider"] not in settings.enabled_providers
            or grant["expires_ms"] <= feed.now):
        return stop(feed, grant, "line_expired")
    login = feed.query("""SELECT 1 FROM acct_session WHERE account_id=:a AND session_id=:id
        AND expires_ms>:now""" + locked(feed.db), id=grant["session_id"], now=feed.now).first()
    if not login:
        return stop(feed, grant, "line_expired")
    if grant["hosted"]:
        line, reason = _hosted(feed, grant["session_id"])
        if reason:
            return stop(feed, grant, reason)
        if (grant["line_id"], grant["provider"], grant["model"], grant["accepted_ms"]) != (
                line["line_id"], line["provider"], line["model"], line["accepted_ms"]):
            return stop(feed, grant, CHANGED)
    return grant


def _check_nonce(feed, settings, previous, payload):
    try:
        challenge = _verify(settings, payload.nonce, CHALLENGE, 1024)
    except PublicSecurityError:
        raise problem("heim_auto_consent_changed", 409) from None
    if (challenge.get("context") != _scope(feed, previous)
            or challenge.get("expires", 0) <= feed.now):
        raise problem("heim_auto_consent_changed", 409)


def change_budget(feed, settings, grant, payload):
    _check_nonce(feed, settings, grant, payload)
    old, new = BUDGETS[grant["tier"]], BUDGETS[payload.tier]
    if grant["enabled"] and any(new[k] > old[k] for k in new) and not payload.accepted_cost_notice:
        raise problem("heim_auto_consent_required")
    if grant["tier"] != payload.tier:
        # Invalidate stale dialogs even for A -> B -> A. Keep the grant, queued
        # tasks, pending receipts, chosen line and today's counts intact.
        grant.update(tier=payload.tier, budget_id=str(uuid4()))
        if not grant["enabled"]:
            grant["grant_id"] = str(uuid4())
            save(feed, grant)


def enable(feed, settings, accounts, payload, expires_ms):
    if not payload.accepted_cost_notice or payload.notice_version != NOTICE:
        raise problem("heim_auto_consent_required")
    previous = current(feed, settings)
    _check_nonce(feed, settings, previous, payload)
    if previous["enabled"]:
        raise problem("heim_auto_consent_changed", 409)
    grant = clock_fields(payload, settings)
    hosted = payload.credential.startswith("acct1.")
    session = feed.session.session_id
    if hosted:
        line, reason = _hosted(feed, session)
        if reason:
            raise problem(reason, 409)
        if (line["provider"] == SUBSCRIPTION or payload.credential != "acct1." + line["line_id"]
                or (line["provider"], line["model"]) != (payload.provider, payload.model)):
            raise problem(CHANGED, 409)
        grant.update(line_id=line["line_id"], accepted_ms=line["accepted_ms"])
        expires_ms = min(expires_ms, line["expires_ms"])
    if payload.background and (not hosted or not available(feed, settings, accounts)):
        raise problem("heim_auto_worker_unavailable", 503)
    if expires_ms <= feed.now:
        raise problem("line_expired", 409)
    grant.update(
        enabled=True, grant_id=str(uuid4()), session_id=session, notice_version=NOTICE,
        tier=previous["tier"],
        hosted=hosted, background=payload.background, provider=payload.provider, model=payload.model,
        binding=line_binding(payload), expires_ms=expires_ms, failures=0, stopped_reason="",
        issued_ms=feed.now, last_open_ms=feed.now, last_posts=previous.get("last_posts", {}),
    )
    return save(feed, grant)


def matches(grant, payload):
    return grant["enabled"] and hmac.compare_digest(grant["binding"], line_binding(payload))
