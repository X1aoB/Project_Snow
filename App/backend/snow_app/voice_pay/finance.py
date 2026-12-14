"""Refunds that wait for a person, and books that can be checked.

Visitors only ask here; every decision comes from the owner's office.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import date, datetime, timedelta
from uuid import uuid4

from ..accounts.store import AccountError
from .ledger import FEN, SITE_DAY, AccountOwner, Ledger, WalletOwner, _event, _id, _rows, _scalar, _wallet, day_start
from .pricing import LedgerError, amount_for, integer

_OPEN = "SELECT COALESCE(SUM(amount_micro),0) FROM vp_refund_request WHERE order_id=:o AND status='requested'"
_DONE = "SELECT COALESCE(SUM(amount_micro),0) FROM vp_refund WHERE order_id=:o"
_SPENDING = ("held", "settled", "failed", "cancelled", "unknown", "reconciled")


def _next(day: str, step: int = 1) -> str:
    return (date.fromisoformat(day) + timedelta(days=step)).isoformat()


def _owed(db, wallet: str) -> bool:
    """Less than one fen cannot be paid back, so it does not count."""
    return bool(_scalar(db, "SELECT 1 FROM vp_wallet WHERE wallet=:w AND available_micro>=:fen", w=wallet, fen=FEN)
                or _scalar(db, "SELECT 1 FROM vp_request WHERE wallet=:w AND status IN ('held','unknown') LIMIT 1", w=wallet)
                or _scalar(db, "SELECT 1 FROM vp_refund_request WHERE wallet=:w AND status='requested' LIMIT 1", w=wallet))


class Finance:
    def __init__(self, ledger: Ledger):
        self.ledger = ledger

    # ---- what a visitor can ask for ------------------------------------------------------------

    def request_refund(self, owner) -> list[dict]:
        """Ask for everything unused back, newest payment first, never more than a payment brought in.

        The amount leaves the spendable balance at once. Asking twice finds nothing left to ask for.
        """
        with self.ledger._write() as db:
            if not self.ledger.policy.refunds_enabled:
                raise LedgerError("refunds_disabled")
            wallet, now, made = _wallet(db, owner), self.ledger._now(), []
            available = _scalar(db, "SELECT available_micro FROM vp_wallet WHERE wallet=:w", w=wallet)
            left = available - available % FEN
            for order in _rows(db, "SELECT * FROM vp_order WHERE wallet=:w AND status='paid' ORDER BY created DESC,order_id",
                               w=wallet).all():
                back = sum(int(_scalar(db, query, o=order["order_id"])) for query in (_OPEN, _DONE))
                amount = min(left, order["amount_micro"] - back)
                amount -= amount % FEN
                if amount <= 0:
                    continue
                request_id = "refund-" + uuid4().hex
                _event(db, wallet, "refund_hold", request_id, -amount, now)
                _rows(db, "INSERT INTO vp_refund_request(request_id,wallet,order_id,amount_micro,status,created) "
                          "VALUES (:r,:w,:o,:a,'requested',:n)", r=request_id, w=wallet, o=order["order_id"], a=amount, n=now)
                made.append({"request_id": request_id, "order_id": order["order_id"], "amount_micro": amount})
                left -= amount
            if not made:
                raise LedgerError("nothing_to_refund")
            return made

    def refunds_of(self, owner) -> list[dict]:
        with self.ledger.engine.connect() as db:
            return [dict(row) for row in _rows(
                db, "SELECT request_id,amount_micro,status,created,decided,note FROM vp_refund_request WHERE wallet=:w "
                    "ORDER BY created DESC,request_id", w=_wallet(db, owner))]

    def may_close(self, account_id: str) -> None:
        with self.ledger.engine.connect() as db:
            wallet = _scalar(db, "SELECT wallet FROM vp_account_wallet WHERE account_id=:a", a=account_id)
            if wallet and _owed(db, wallet):
                raise AccountError("credit_left")

    def before_purge(self, db, account_id: str) -> None:
        """Runs inside the deletion. An account that is still owed money stays until that is settled."""
        wallet = _scalar(db, "SELECT wallet FROM vp_account_wallet WHERE account_id=:a", a=account_id)
        if wallet and _owed(db, wallet):
            raise AccountError("account_held")
        _rows(db, "DELETE FROM vp_account_wallet WHERE account_id=:a", a=account_id)

    # ---- what finance decides ------------------------------------------------------------------

    def open_refunds(self) -> list[dict]:
        with self.ledger.engine.connect() as db:
            return [dict(row) for row in _rows(
                db, "SELECT r.request_id,r.order_id,r.amount_micro,r.created,o.channel,o.amount_micro AS paid_micro,"
                    "o.created AS paid_at FROM vp_refund_request r JOIN vp_order o ON o.order_id=r.order_id "
                    "WHERE r.status='requested' ORDER BY r.created,r.request_id")]

    def decide(self, request_id: str, *, approve: bool, operator: str, channel_reference: str = "", note: str = "") -> dict:
        """Record one outcome. The money goes back through the payment channel first; its reference is the proof."""
        _id(request_id)
        channel_reference = channel_reference.strip() if approve else ""
        if not 1 <= len(operator.strip()) <= 40 or len(note) > 400 or len(channel_reference) > 120:
            raise LedgerError("invalid_reference")
        if approve and not channel_reference:
            raise LedgerError("channel_reference_required")
        with self.ledger._write() as db:
            row = _rows(db, "SELECT * FROM vp_refund_request WHERE request_id=:r", r=request_id).first()
            if row is None:
                raise LedgerError("refund_not_found")
            status, now = "done" if approve else "declined", self.ledger._now()
            if row["status"] != "requested":
                if (row["status"], row["channel_reference"] or "") == (status, channel_reference):
                    return dict(row)
                raise LedgerError("refund_already_decided")
            if approve:
                _rows(db, "INSERT INTO vp_refund VALUES (:r,:o,:a)", r=request_id, o=row["order_id"], a=row["amount_micro"])
                _event(db, row["wallet"], "refund", request_id, 0, now)
            else:
                _event(db, row["wallet"], "refund_return", request_id, row["amount_micro"], now)
            _rows(db, "UPDATE vp_refund_request SET status=:s,decided=:n,operator=:op,note=:note,channel_reference=:c "
                      "WHERE request_id=:r", s=status, n=now, op=operator.strip(), note=note, c=channel_reference or None,
                  r=request_id)
            return dict(_rows(db, "SELECT * FROM vp_refund_request WHERE request_id=:r", r=request_id).one())

    def unresolved(self) -> list[dict]:
        """Speech whose outcome is unknown. Each needs the provider's own record, never another call."""
        with self.ledger.engine.connect() as db:
            return [dict(row) for row in _rows(
                db, "SELECT wallet,request_id,status,model,billable_characters,reserved_micro,created FROM vp_request "
                    "WHERE status='unknown' ORDER BY created,request_id")]

    def resolve(self, wallet: str, request_id: str, *, billed_characters: int, evidence: str) -> dict:
        """Settle one unknown outcome from the provider's statement. Only a digest of the statement is kept."""
        if not 8 <= len(evidence.strip()) <= 4000:
            raise LedgerError("invalid_reference")
        owner = WalletOwner(wallet)
        row = self.ledger.get_request(owner, request_id)
        if row is None:
            raise LedgerError("request_not_found")
        return self.ledger.reconcile(owner, request_id, amount_for(integer(billed_characters), row["rate_micro_per_10000"]),
                                     evidence_sha256=hashlib.sha256(evidence.strip().encode()).hexdigest(),
                                     actual_billable_characters=billed_characters)

    # ---- money outside the site ----------------------------------------------------------------

    def record_transfer(self, *, transfer_id: str, kind: str, fen: int, day: str, reference: str, note: str, operator: str) -> None:
        """Write down what the owner moved by hand. The site itself never sends money anywhere.

        ``payout`` left the payment channel for the bank, ``float`` went back into it, ``provider`` paid for speech.
        """
        row = {"kind": kind, "amount_micro": integer(abs(fen), minimum=1) * FEN * (1 if fen > 0 else -1), "day": day,
               "reference": reference.strip(), "note": note.strip(), "operator": operator}
        try:
            future = date.fromisoformat(day) > datetime.fromisoformat(self.ledger._now()).astimezone(SITE_DAY).date()
        except ValueError:
            future = True
        if future or not row["reference"]:
            raise LedgerError("invalid_reference")
        with self.ledger._write() as db:
            known = _rows(db, "SELECT kind,amount_micro,day,reference,note,operator FROM vp_transfer WHERE transfer_id=:t",
                          t=transfer_id).first()
            if known is not None:  # the same form sent twice
                if dict(known) != row:
                    raise LedgerError("transfer_conflict")
                return
            _rows(db, "INSERT INTO vp_transfer (transfer_id,kind,amount_micro,day,reference,note,operator,created) "
                      "VALUES (:t,:kind,:amount_micro,:day,:reference,:note,:operator,:n)",
                  t=transfer_id, n=self.ledger._now(), **row)

    def transfers(self, limit: int = 100) -> list[dict]:
        with self.ledger.engine.connect() as db:
            return [dict(row) for row in _rows(
                db, "SELECT transfer_id,kind,amount_micro,day,reference,note,created FROM vp_transfer "
                    "ORDER BY day DESC,created DESC,transfer_id LIMIT :n", n=limit)]

    def cash(self) -> dict:
        """Where the money should be now, to hold against what the channel and the provider show.

        Unused credit still belongs to visitors. ``short`` is what the owner has to add so that all of it is covered;
        fees the owner bears are the usual reason.
        """
        with self.ledger.engine.connect() as db:
            paid = _rows(db, "SELECT COALESCE(SUM(gross_micro-fee_micro),0) AS net FROM vp_order WHERE status='paid'").one()
            refunded = int(_scalar(db, "SELECT COALESCE(SUM(amount_micro),0) FROM vp_refund"))
            moved = {row["kind"]: int(row["total"]) for row in _rows(
                db, "SELECT kind,SUM(amount_micro) AS total FROM vp_transfer GROUP BY kind")}
            speech = int(_scalar(db, "SELECT COALESCE(SUM(provider_micro),0) FROM vp_request"))
            owed = sum(int(_scalar(db, query)) for query in (
                "SELECT COALESCE(SUM(available_micro),0) FROM vp_wallet",
                "SELECT COALESCE(SUM(reserved_micro),0) FROM vp_request WHERE status IN ('held','unknown')",
                "SELECT COALESCE(SUM(amount_micro),0) FROM vp_refund_request WHERE status='requested'"))
        channel = int(paid["net"]) - refunded - moved.get("payout", 0) + moved.get("float", 0)
        provider = moved.get("provider", 0) - speech
        bank = moved.get("payout", 0) - moved.get("float", 0) - moved.get("provider", 0)
        return {"channel_micro": channel, "bank_micro": bank, "provider_micro": provider, "owed_to_visitors_micro": owed,
                "short_micro": max(0, owed - channel - bank - provider)}

    # ---- books ---------------------------------------------------------------------------------

    def totals(self, day: str) -> dict:
        """Movements of one Hong Kong day and what visitors were still owed when it ended."""
        span = {"a": day_start(day), "b": day_start(_next(day))}
        within = " AND h.created>=:a AND h.created<:b"
        with self.ledger.engine.connect() as db:
            moved = {row["kind"]: int(row["total"]) for row in _rows(
                db, "SELECT h.kind,SUM(h.delta_micro) AS total FROM vp_history h WHERE 1=1" + within + " GROUP BY h.kind", **span)}
            paid = _rows(db, "SELECT COUNT(*) AS n,COALESCE(SUM(o.fee_micro),0) AS fee FROM vp_history h "
                             "JOIN vp_order o ON o.order_id=h.reference WHERE h.kind='topup'" + within, **span).one()
            refunded = _scalar(db, "SELECT COALESCE(SUM(f.amount_micro),0) FROM vp_history h JOIN vp_refund f "
                                   "ON f.refund_id=h.reference WHERE h.kind='refund'" + within, **span)
            # Booked when the outcome became known, so a late statement lands on the day it was settled.
            provider = _scalar(db, "SELECT COALESCE(SUM(r.provider_micro),0) FROM vp_history h JOIN vp_request r "
                                   "ON r.wallet=h.wallet AND r.request_id=h.reference WHERE h.kind IN ('settled','reconciled')"
                               + within, **span)
            balances = _scalar(db, "SELECT COALESCE(SUM(delta_micro),0) FROM vp_history WHERE created<:b", b=span["b"])
            waiting = _scalar(db, "SELECT COALESCE(SUM(amount_micro),0) FROM vp_refund_request WHERE created<:b "
                                  "AND (decided IS NULL OR decided>=:b)", b=span["b"])
        return {"day": day, "payments": int(paid["n"]), "paid_in_micro": moved.get("topup", 0),
                "channel_fee_micro": int(paid["fee"]),
                # What the day's holds took, minus what outcomes known that day gave back.
                "spent_micro": -sum(moved.get(kind, 0) for kind in _SPENDING), "provider_micro": int(provider),
                "refunded_micro": int(refunded), "refund_waiting_micro": int(waiting),
                "owed_to_visitors_micro": int(balances) + int(waiting)}

    def check(self) -> None:
        """Every wallet equals the sum of its history. A difference means a row was changed by hand."""
        with self.ledger.engine.connect() as db:
            if _scalar(db, "SELECT COUNT(*) FROM (SELECT w.wallet FROM vp_wallet w LEFT JOIN vp_history h ON h.wallet=w.wallet "
                           "GROUP BY w.wallet,w.available_micro HAVING w.available_micro<>COALESCE(SUM(h.delta_micro),0)) bad"):
                raise LedgerError("books_do_not_balance")

    def closed_days(self, month: str = "") -> list[dict]:
        """Closed days in order. Each carries the digest of the one before, so a later edit shows."""
        with self.ledger.engine.connect() as db:
            rows = _rows(db, "SELECT * FROM vp_day_close ORDER BY day").all()
        previous, result = "0" * 64, []
        for row in rows:
            if row["previous_digest"] != previous or row["digest"] != hashlib.sha256((previous + row["totals"]).encode()).hexdigest():
                raise LedgerError("closed_day_changed")
            previous = row["digest"]
            result.append(json.loads(row["totals"]))
        return [row for row in result if row["day"].startswith(month)]

    def close_finished_days(self) -> int:
        """Freeze every finished day since the first movement, in order and once each."""
        today = datetime.fromisoformat(self.ledger._now()).astimezone(SITE_DAY).date().isoformat()
        with self.ledger.engine.connect() as db:
            first = _scalar(db, "SELECT MIN(created) FROM vp_history")
        if first is None:
            return 0
        self.check()
        closed = self.closed_days()
        day = _next(closed[-1]["day"]) if closed else datetime.fromisoformat(first).astimezone(SITE_DAY).date().isoformat()
        owed, done = closed[-1]["owed_to_visitors_micro"] if closed else 0, 0
        while day < today:
            totals = self.totals(day)
            owed += totals["paid_in_micro"] - totals["spent_micro"] - totals["refunded_micro"]
            if owed != totals["owed_to_visitors_micro"]:
                raise LedgerError("books_do_not_balance")
            self._freeze(totals)
            day, done = _next(day), done + 1
        return done

    def _freeze(self, totals: dict) -> None:
        body = json.dumps(totals, sort_keys=True, separators=(",", ":"))
        with self.ledger._write() as db:
            last = _rows(db, "SELECT day,digest FROM vp_day_close ORDER BY day DESC LIMIT 1").first()
            if last and _next(last["day"]) != totals["day"]:
                raise LedgerError("day_out_of_order")
            previous = last["digest"] if last else "0" * 64
            _rows(db, "INSERT INTO vp_day_close(day,totals,previous_digest,digest,closed) VALUES (:d,:t,:p,:h,:n)",
                  d=totals["day"], t=body, p=previous, h=hashlib.sha256((previous + body).encode()).hexdigest(),
                  n=self.ledger._now())

    def settle_lost_speech(self) -> int:
        """Holds that nobody is working on any more, and unknown outcomes that have waited long enough.

        A supplier call ends after two minutes, so a ten-minute-old hold belongs to a process that died. Whether it was
        billed is unknown; it is never asked for again.
        """
        now, hours = datetime.fromisoformat(self.ledger._now()), self.ledger.policy.unknown_refund_hours
        before = [("held", now - timedelta(minutes=10))] + ([("unknown", now - timedelta(hours=hours))] if hours else [])
        moved = 0
        for status, limit in before:
            with self.ledger.engine.connect() as db:
                rows = _rows(db, "SELECT wallet,request_id FROM vp_request WHERE status=:s AND created<:limit", s=status,
                             limit=limit.isoformat(timespec="microseconds")).all()
            for row in rows:
                owner = WalletOwner(row["wallet"])
                if status == "held":
                    self.ledger.finish(owner, row["request_id"], "unknown")
                else:
                    self.ledger.reconcile(owner, row["request_id"], 0, actual_billable_characters=0,
                                          evidence_sha256=hashlib.sha256(b"returned without a supplier statement").hexdigest())
                moved += 1
        return moved

    def return_credit_of_closing_accounts(self, now_ms: int) -> int:
        """A payment that arrived after its owner asked to leave joins the refund queue by itself."""
        with self.ledger.engine.connect() as db:
            due = [row["account_id"] for row in _rows(
                db, "SELECT a.account_id FROM acct_account a JOIN vp_account_wallet l ON l.account_id=a.account_id "
                    "JOIN vp_wallet w ON w.wallet=l.wallet WHERE a.purge_after_ms<=:now AND w.available_micro>=:fen",
                now=now_ms, fen=FEN)]
        for account_id in due:
            self.request_refund(AccountOwner(account_id))
        return len(due)

    def month_csv(self, month: str) -> str:
        """One line per closed day, in yuan, for the accountant."""
        names = (("day", "日期"), ("payments", "充值笔数"), ("paid_in_micro", "充值"), ("channel_fee_micro", "渠道手续费"),
                 ("spent_micro", "用户消费"), ("provider_micro", "百炼费用"), ("refunded_micro", "已退款"),
                 ("refund_waiting_micro", "待退款"), ("owed_to_visitors_micro", "日终未用（含待退）"))
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow([title for _, title in names])
        for totals in self.closed_days(month):
            writer.writerow([f"{totals[key] / 1_000_000:.6f}" if key.endswith("_micro") else totals[key] for key, _ in names])
        return out.getvalue()
