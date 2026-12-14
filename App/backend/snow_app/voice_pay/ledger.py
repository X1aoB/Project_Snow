"""Prepaid wallet. One short database transaction per mutation; no network I/O while locked."""
from __future__ import annotations

import hashlib
import importlib
import re
import secrets
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import URL, create_engine, inspect, text

from .pricing import MICRO, LedgerError, Policy, amount_for, integer


SITE_DAY = ZoneInfo("Asia/Hong_Kong")
# The smallest amount a payment channel can move.
FEN = 10_000


@dataclass(frozen=True)
class AccountOwner:
    """The wallet of a signed-in account. Server code builds this from the session, never from a request."""
    account_id: str
    subject: str = ""


@dataclass(frozen=True)
class WalletOwner:
    """A wallet named by its internal id. Only finance uses this."""
    wallet: str


def day_start(day):
    """First instant of a Hong Kong day, written the way the ledger writes time."""
    start = datetime.combine(date.fromisoformat(day), time(), SITE_DAY)
    return start.astimezone(UTC).isoformat(timespec="microseconds")


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", value):
        raise LedgerError("invalid_reference")
    return value


def _digest(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value):
        raise LedgerError("invalid_digest")
    return value


def _hash(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def _rows(db, statement, **params):
    return db.execute(text(statement), params).mappings()


def _scalar(db, statement, **params):
    return db.execute(text(statement), params).scalar_one_or_none()


def _wallet(db, code):
    if isinstance(code, AccountOwner):
        wallet = _scalar(db, "SELECT wallet FROM vp_account_wallet WHERE account_id=:a", a=code.account_id)
        if wallet is None:
            raise LedgerError("wallet_not_found")
        return wallet
    if isinstance(code, WalletOwner):
        return _id(code.wallet)
    if not isinstance(code, str) or not re.fullmatch(r"vp1_[A-Za-z0-9_-]{43}", code):
        raise LedgerError("invalid_balance_code")
    wallet = _scalar(db, "SELECT wallet FROM vp_wallet WHERE code_hash=:h", h=_hash(code))
    if wallet is None:
        raise LedgerError("invalid_balance_code")
    return wallet


def _order(db, order_id, wallet=None):
    row = _rows(db, "SELECT * FROM vp_order WHERE order_id=:ref", ref=_id(order_id)).first()
    if row is None or (wallet is not None and row["wallet"] != wallet):
        raise LedgerError("order_not_found")
    return row


def _receipt(row):
    return {k: v for k, v in row.items() if k not in {"wallet", "fingerprint", "evidence_sha256"}}


def _request(db, wallet, rid):
    return _rows(
        db, "SELECT * FROM vp_request WHERE wallet=:w AND request_id=:r", w=wallet, r=_id(rid)
    ).first()


def _available(db, wallet):
    return _scalar(db, "SELECT available_micro FROM vp_wallet WHERE wallet=:w", w=wallet)


def _event(db, wallet, kind, ref, delta, now):
    after = _available(db, wallet) + delta
    if after < 0:
        raise LedgerError("insufficient_balance")
    integer(after, maximum=2**63 - 1)
    _rows(db, "UPDATE vp_wallet SET available_micro=:a WHERE wallet=:w", a=after, w=wallet)
    # Each entry gets its own number; one transaction may write several.
    _rows(db, "UPDATE vp_guard SET seq=seq+1 WHERE id=1")
    _rows(
        db,
        """INSERT INTO vp_history(seq,wallet,kind,reference,delta_micro,available_micro,created)
                 SELECT seq,:w,:k,:r,:d,:a,:n FROM vp_guard WHERE id=1""",
        w=wallet,
        k=kind,
        r=ref,
        d=delta,
        a=after,
        n=now,
    )


def _provider_usage(db, now):
    # In-flight reservations from a previous month can still produce a provider bill.
    return int(
        _scalar(
            db,
            """SELECT COALESCE(SUM(CASE WHEN status IN ('held','unknown') THEN reserved_micro
                      ELSE provider_micro END),0) FROM vp_request
                      WHERE booked_month=:month OR status IN ('held','unknown')""",
            month=now[:7],
        )
    )


class Ledger:
    def __init__(self, engine, policy=None, *, clock=None):
        self.engine = engine
        self.policy = policy or Policy.load()
        self.clock = clock or (lambda: datetime.now(UTC))

    def _now(self):
        return self.clock().astimezone(UTC).isoformat(timespec="microseconds")

    @contextmanager
    def _write(self):
        with self.engine.begin() as db:
            # A single provider account has a single monthly ceiling. This row also orders audit
            # entries and serializes credits/refunds/holds across processes on PostgreSQL and SQLite.
            _rows(db, "UPDATE vp_guard SET seq=seq+1 WHERE id=1")
            yield db

    def create_wallet(self):
        code = "vp1_" + secrets.token_urlsafe(32)
        with self._write() as db:
            _rows(db, "INSERT INTO vp_wallet(wallet,code_hash) VALUES (:w,:h)", w=uuid4().hex, h=_hash(code))
        return code

    def open_account_wallet(self, owner):
        """One wallet per account. Its code hash matches nothing, so no balance code can ever open it."""
        with self._write() as db:
            if _scalar(db, "SELECT 1 FROM vp_account_wallet WHERE account_id=:a", a=owner.account_id):
                return
            wallet = uuid4().hex
            _rows(db, "INSERT INTO vp_wallet(wallet,code_hash) VALUES (:w,:h)", w=wallet, h=secrets.token_hex(32))
            _rows(db, "INSERT INTO vp_account_wallet(account_id,wallet) VALUES (:a,:w)", a=owner.account_id, w=wallet)

    def spent_today(self, code):
        with self.engine.connect() as db:
            return int(self._spent(db, _wallet(db, code), self._now()))

    @staticmethod
    def _spent(db, wallet, now):
        today = datetime.fromisoformat(now).astimezone(SITE_DAY).date().isoformat()
        return _scalar(
            db,
            """SELECT COALESCE(SUM(CASE WHEN status IN ('held','unknown')
                      THEN reserved_micro ELSE charged_micro END),0)
                      FROM vp_request WHERE wallet=:w AND created>=:day""",
            w=wallet,
            day=day_start(today),
        )

    def balance(self, code):
        with self.engine.connect() as db:
            wallet = _wallet(db, code)
            row = _rows(
                db,
                """SELECT a.available_micro,
                  COALESCE(SUM(CASE WHEN r.status IN ('held','unknown') THEN r.reserved_micro ELSE 0 END),0)
                      AS held_micro, COALESCE(SUM(r.charged_micro),0) AS charged_micro
                  FROM vp_wallet a LEFT JOIN vp_request r ON a.wallet=r.wallet
                  WHERE a.wallet=:w GROUP BY a.wallet,a.available_micro""",
                w=wallet,
            ).one()
            return {k: int(v) for k, v in row.items()}

    def details(self, code, *, before=2**63 - 1, limit=2**31 - 1):
        """Newest first. ``before`` is the ``seq`` the previous page ended with."""
        with self.engine.connect() as db:
            wallet = _wallet(db, code)
            return [
                dict(row)
                for row in _rows(
                    db,
                    """SELECT h.seq,h.kind,h.reference,h.delta_micro,h.available_micro,
                 h.created,r.characters,r.billable_characters,r.model,r.effective_date,r.rate_micro_per_10000,
                 r.reserved_micro,r.charged_micro,r.provider_micro,r.status,r.actual_billable_characters,
                 o.amount_micro,o.fee_micro,o.gross_micro,
                 f.order_id AS refund_order_id,f.amount_micro AS refunded_micro
                 FROM vp_history h LEFT JOIN vp_request r ON r.wallet=h.wallet AND r.request_id=h.reference
                      AND h.kind IN ('held','settled','failed','cancelled','unknown','reconciled')
                 LEFT JOIN vp_order o ON o.wallet=h.wallet AND h.reference=o.order_id AND h.kind='topup'
                 LEFT JOIN vp_refund f ON h.reference=f.refund_id AND h.kind='refund'
                 WHERE h.wallet=:w AND h.seq<:before ORDER BY h.seq DESC LIMIT :limit""",
                    w=wallet,
                    before=before,
                    limit=limit,
                )
            ]

    def operator_usage(self):
        with self.engine.connect() as db:
            used = _provider_usage(db, self._now())
        cap = self.policy.provider_monthly_micro
        return {
            "committed_micro": used,
            "cap_micro": cap,
            "alert": cap is not None and used * 100 >= cap * self.policy.warning_percent,
        }

    def order(self, code, amount_micro, order_id, *, channel="fake"):
        _id(order_id)
        integer(amount_micro, minimum=1)
        if amount_micro % MICRO:
            raise LedgerError("topup_requires_whole_yuan")
        if channel not in {"fake", "stripe_test"}:
            raise LedgerError("invalid_payment_channel")
        with self._write() as db:
            wallet = _wallet(db, code)
            existing = _rows(db, "SELECT * FROM vp_order WHERE order_id=:r", r=order_id).first()
            if existing is not None:
                if (existing["wallet"], existing["amount_micro"], existing["channel"]) != (
                    wallet,
                    amount_micro,
                    channel,
                ):
                    raise LedgerError("order_conflict")
                return _receipt(existing)
            if amount_micro < self.policy.minimum_topup_micro:
                raise LedgerError("below_minimum_topup")
            if amount_micro > self.policy.maximum_topup_micro:
                raise LedgerError("above_maximum_topup")
            # Test gateway percentage fee rounds up to whole fen per payment and is shown independently.
            fee = ((amount_micro * self.policy.fake_fee_bps + 10**8 - 1) // 10**8) * 10000
            gross = amount_micro + (fee if self.policy.fee_mode == "separate" else 0)
            _rows(
                db,
                """INSERT INTO vp_order(order_id,wallet,amount_micro,fee_micro,gross_micro,channel,status,created)
                         VALUES(:r,:w,:a,:f,:g,:c,'pending',:n)""",
                r=order_id,
                w=wallet,
                a=amount_micro,
                f=fee,
                g=gross,
                c=channel,
                n=self._now(),
            )
            return _receipt(_order(db, order_id))

    def get_order(self, code, order_id):
        with self.engine.connect() as db:
            return _receipt(_order(db, order_id, _wallet(db, code)))

    def credit_verified(self, channel, order_id, event_hash, gross_micro):
        """Trusted payment adapter only. Credit the order owner, never a callback-supplied wallet."""
        _digest(event_hash)
        integer(gross_micro, minimum=1, maximum=2 * 10**15)
        with self._write() as db:
            order = _order(db, order_id)
            if order["channel"] != channel or order["gross_micro"] != gross_micro:
                raise LedgerError("callback_mismatch")
            seen = _rows(
                db, "SELECT order_id,gross_micro FROM vp_payment_event WHERE event_hash=:h", h=event_hash
            ).first()
            if seen and (seen["order_id"], seen["gross_micro"]) != (order_id, gross_micro):
                raise LedgerError("callback_conflict")
            if not seen:
                _rows(
                    db,
                    "INSERT INTO vp_payment_event VALUES (:h,:r,:g)",
                    h=event_hash,
                    r=order_id,
                    g=gross_micro,
                )
            if order["status"] == "pending":
                _event(db, order["wallet"], "topup", order_id, order["amount_micro"], self._now())
                _rows(db, "UPDATE vp_order SET status='paid' WHERE order_id=:r", r=order_id)
            return _receipt(_order(db, order_id))

    def refund_fake(self, code, order_id, refund_id, amount_micro):
        integer(amount_micro, minimum=1)
        _id(refund_id)
        with self._write() as db:
            wallet = _wallet(db, code)
            order = _order(db, order_id, wallet)
            if order["channel"] != "fake" or order["status"] != "paid":
                raise LedgerError("order_not_refundable")
            existing = _rows(db, "SELECT * FROM vp_refund WHERE refund_id=:r", r=refund_id).first()
            if existing:
                if (existing["order_id"], existing["amount_micro"]) != (order_id, amount_micro):
                    raise LedgerError("refund_conflict")
                return dict(existing)
            if not self.policy.refunds_enabled:
                raise LedgerError("refunds_disabled")
            refunded = _scalar(
                db, "SELECT COALESCE(SUM(amount_micro),0) FROM vp_refund WHERE order_id=:r", r=order_id
            )
            if refunded + amount_micro > order["amount_micro"]:
                raise LedgerError("exceeds_original_payment")
            _event(db, wallet, "refund", refund_id, -amount_micro, self._now())
            _rows(db, "INSERT INTO vp_refund VALUES (:r,:o,:a)", r=refund_id, o=order_id, a=amount_micro)
            return {"refund_id": refund_id, "order_id": order_id, "amount_micro": amount_micro}

    def get_request(self, code, request_id):
        with self.engine.connect() as db:
            row = _request(db, _wallet(db, code), request_id)
            return _receipt(row) if row else None

    def reserve(self, code, request_id, fingerprint, quote, *, minor=False):
        _digest(fingerprint)
        with self._write() as db:
            wallet = _wallet(db, code)
            existing = _request(db, wallet, request_id)
            if existing:
                if existing["fingerprint"] != fingerprint:
                    raise LedgerError("request_conflict")
                return dict(_receipt(existing), claimed=False)
            if _scalar(db, "SELECT 1 FROM vp_request WHERE wallet=:w AND status='unknown' LIMIT 1", w=wallet):
                raise LedgerError("reconciliation_required")
            now = self._now()
            tariff = self.policy.current_tariff(now[:10])
            n = integer(quote["characters"], minimum=1, maximum=10000)
            units = integer(quote["billable_characters"], minimum=n, maximum=n * 2)
            amount = amount_for(units, tariff.rate_micro_per_10000)
            if (
                quote["model"],
                quote["effective_date"],
                quote["rate_micro_per_10000"],
                quote["amount_micro"],
            ) != (tariff.model, tariff.effective_date, tariff.rate_micro_per_10000, amount):
                raise LedgerError("price_changed")
            daily = self._spent(db, wallet, now)
            limit = self.policy.payer_daily_micro
            if minor:
                limit = min(limit, self.policy.minor_daily_micro)
            if daily + amount > limit:
                raise LedgerError("payer_daily_limit")
            cap = self.policy.provider_monthly_micro
            if cap is not None and _provider_usage(db, now) + amount > cap:
                raise LedgerError("provider_monthly_limit")
            _event(db, wallet, "held", request_id, -amount, now)
            _rows(
                db,
                """INSERT INTO vp_request(wallet,request_id,fingerprint,status,characters,billable_characters,
                         model,effective_date,rate_micro_per_10000,reserved_micro,created)
                         VALUES (:w,:r,:f,'held',:n,:u,:m,:d,:rate,:a,:now)""",
                w=wallet,
                r=request_id,
                f=fingerprint,
                n=n,
                u=units,
                m=tariff.model,
                d=tariff.effective_date,
                rate=tariff.rate_micro_per_10000,
                a=amount,
                now=now,
            )
            return dict(_receipt(_request(db, wallet, request_id)), claimed=True)

    def finish(self, code, request_id, status, actual_micro=None, *, actual_billable_characters=None):
        if status not in {"settled", "unknown", "failed", "cancelled"}:
            raise LedgerError("invalid_status")
        if status == "settled":
            integer(actual_micro)
        elif actual_micro is not None and integer(actual_micro) != 0:
            raise LedgerError("invalid_amount")
        return self._finish(code, request_id, status, actual_micro or 0, None, actual_billable_characters)

    def reconcile(self, code, request_id, actual_micro, *, evidence_sha256, actual_billable_characters=None):
        """Operator-only: evidence is the hash of the provider's independent result."""
        return self._finish(
            code,
            request_id,
            "settled",
            integer(actual_micro),
            _digest(evidence_sha256),
            actual_billable_characters,
        )

    def _finish(self, code, request_id, status, actual, evidence, units):
        with self._write() as db:
            wallet = _wallet(db, code)
            row = _request(db, wallet, request_id)
            if row is None:
                raise LedgerError("request_not_found")
            if units is not None:
                integer(units)
                if status != "settled" or amount_for(units, row["rate_micro_per_10000"]) != actual:
                    raise LedgerError("provider_usage_mismatch")
            # A read-only statement can reach the wallet before the original worker returns.
            # Keep the final amount and its evidence when that worker later settles or reports a timeout.
            if row["status"] == "settled" and row["evidence_sha256"] and evidence is None:
                if status == "unknown" or (status == "settled" and actual == row["provider_micro"]
                        and (units is None or units == row["actual_billable_characters"])):
                    return _receipt(row)
            if (row["status"], row["provider_micro"], row["evidence_sha256"]) == (
                status,
                actual,
                evidence,
            ) and (units is None or units == row["actual_billable_characters"]):
                return _receipt(row)
            if row["status"] != "held" and not (row["status"] == "unknown" and evidence):
                raise LedgerError(
                    "reconciliation_required" if row["status"] == "unknown" else "result_conflict"
                )
            reserved = row["reserved_micro"]
            charge = min(actual, reserved)
            release = 0 if status == "unknown" else reserved - charge
            now = self._now()
            _event(db, wallet, "reconciled" if evidence else status, request_id, release, now)
            _rows(
                db,
                """UPDATE vp_request SET status=:s,charged_micro=:c,provider_micro=:p,evidence_sha256=:e,
                         booked_month=:month,actual_billable_characters=:units
                         WHERE wallet=:w AND request_id=:r""",
                s=status,
                c=charge,
                p=actual,
                e=evidence,
                month=now[:7] if status == "settled" else None,
                units=units,
                w=wallet,
                r=request_id,
            )
            return _receipt(_request(db, wallet, request_id))


def open_preview_ledger(path, policy=None):
    """Open a dedicated local file for the standalone test page. No app/production settings are read."""
    engine = create_engine(
        URL.create("sqlite", database=str(Path(path).resolve())), connect_args={"timeout": 10}
    )
    schema = importlib.import_module("migrations.versions.20261205_0013_voice_pay")
    with engine.begin() as db:
        db.exec_driver_sql("BEGIN IMMEDIATE")
        if not inspect(db).has_table("vp_guard"):
            for statement in schema.STATEMENTS:
                db.exec_driver_sql(statement)
    return Ledger(engine, policy)
