"""Synthetic, offline wallet/quote/gateway tests. No access to the private voice runtime."""
from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from backend.snow_app.voice_pay.ledger import LedgerError, open_preview_ledger
from backend.snow_app.voice_pay.payments import FakePayments, StripeTestWebhook
from backend.snow_app.voice_pay.pricing import MICRO, Policy, Tariff, quote

FINGERPRINT = "1" * 64
EVIDENCE = "2" * 64
TEST_DAY = "2026-12-05"


@pytest.fixture
def ledger(tmp_path):
    obj = open_preview_ledger(tmp_path / "preview.db")
    obj.clock = lambda: datetime(2026, 12, 5, tzinfo=UTC)
    yield obj
    obj.engine.dispose()


def funded(ledger, *, ref="topup"):
    code = ledger.create_wallet()
    ledger.order(code, 5 * MICRO, ref)
    gateway = FakePayments(ledger, b"synthetic-callback-test-secret")
    gateway.pay(code, ref)
    return code, gateway


def test_late_worker_preserves_independent_final_statement(ledger):
    code, _ = funded(ledger)
    price = quote("甲", ledger.policy, day=TEST_DAY)
    ledger.reserve(code, "line", FINGERPRINT, price)
    receipt = ledger.reconcile(code, "line", 280, evidence_sha256=EVIDENCE, actual_billable_characters=2)
    assert ledger.finish(code, "line", "unknown") == receipt
    assert ledger.finish(code, "line", "settled", 280, actual_billable_characters=2) == receipt
    with pytest.raises(LedgerError, match="result_conflict"):
        ledger.finish(code, "line", "settled", 400)
    assert len(ledger.details(code)) == 3


def test_price_effective_date_and_exact_character_units():
    policy = Policy.load()
    future = Tariff("2027-01-01", "synthetic-next", 1_000_001)
    policy = replace(policy, prices=(future, *policy.prices))
    q = quote("甲A😀〇𠀀。", policy, day=TEST_DAY)
    assert (q["characters"], q["billable_characters"], q["amount_micro"]) == (6, 9, 1260)
    after = quote("A", policy, day="2027-01-01")
    assert (after["amount_micro"], after["model"]) == (101, "synthetic-next")
    with pytest.raises(LedgerError, match="no_effective_price"):
        quote("A", policy, day="2026-11-22")


@pytest.mark.parametrize("amount", [False, 5.0, MICRO // 2, -MICRO, 5 * MICRO + 10_000, 1001 * MICRO])
def test_topup_requires_whole_yuan_within_the_configured_limits(ledger, amount):
    wallet = ledger.create_wallet()
    with pytest.raises(LedgerError):
        ledger.order(wallet, amount, "invalid")
    assert ledger.details(wallet) == []


def test_order_callback_idempotency_and_separate_fee(ledger):
    ledger.policy = replace(ledger.policy, fake_fee_bps=250, fee_mode="separate")
    code, gateway = funded(ledger)
    assert gateway.pay(code, "topup") == ledger.order(code, 5 * MICRO, "topup")
    row = ledger.details(code)[0]
    assert (row["amount_micro"], row["fee_micro"], row["gross_micro"], row["available_micro"]) == (
        5 * MICRO,
        130000,
        5130000,
        5 * MICRO,
    )
    assert len(ledger.details(code)) == 1
    with pytest.raises(LedgerError, match="invalid_callback_signature"):
        gateway.callback(b"{}", "not-a-valid-signature")
    with pytest.raises(LedgerError, match="callback_mismatch"):
        ledger.credit_verified("fake", "topup", EVIDENCE, 5 * MICRO)
    ledger.policy = replace(ledger.policy, fee_mode="operator")
    order = ledger.order(code, 5 * MICRO, "another")
    assert (order["fee_micro"], order["gross_micro"]) == (130000, 5000000)
    ledger.credit_verified("fake", "topup", EVIDENCE, 5130000)
    with pytest.raises(LedgerError, match="callback_conflict"):
        ledger.credit_verified("fake", "another", EVIDENCE, 5 * MICRO)


def test_unspent_refund_is_original_order_only_and_idempotent(ledger):
    code, gateway = funded(ledger)
    ledger.order(code, 6 * MICRO, "another")
    gateway.pay(code, "another")
    with pytest.raises(LedgerError, match="exceeds_original_payment"):
        gateway.refund(code, "topup", "too-much", 6 * MICRO)
    args = (code, "topup", "refund", 5 * MICRO)
    assert gateway.refund(*args) == gateway.refund(*args)
    assert ledger.balance(code)["available_micro"] == 6 * MICRO
    with pytest.raises(LedgerError, match="refund_conflict"):
        gateway.refund(code, "another", "refund", 5 * MICRO)
    with pytest.raises(LedgerError, match="exceeds_original_payment"):
        gateway.refund(code, "topup", "duplicate", 1)
    assert ledger.details(code)[0]["refund_order_id"] == "topup"
    ledger.policy = replace(ledger.policy, refunds_enabled=False)
    assert gateway.refund(*args)["amount_micro"] == 5 * MICRO
    with pytest.raises(LedgerError, match="refunds_disabled"):
        gateway.refund(code, "another", "new-refund", 1)


def test_unknown_stays_reserved_through_reload_and_evidence_reconciles_once(ledger, tmp_path):
    code, gateway = funded(ledger)
    q = quote("测试", ledger.policy, day=TEST_DAY)
    r = ledger.reserve(code, "line", FINGERPRINT, q)
    assert r["claimed"] and r["reserved_micro"] == 560
    ledger.finish(code, "line", "unknown")
    with pytest.raises(LedgerError, match="reconciliation_required"):
        ledger.reserve(code, "new-attempt", FINGERPRINT, q)
    assert ledger.balance(code)["held_micro"] == 560
    with pytest.raises(LedgerError, match="insufficient_balance"):
        gateway.refund(code, "topup", "all", 5 * MICRO)
    with pytest.raises(LedgerError, match="reconciliation_required"):
        ledger.finish(code, "line", "failed")
    other = open_preview_ledger(tmp_path / "preview.db")
    try:
        assert not other.reserve(code, "line", FINGERPRINT, q)["claimed"]
        with pytest.raises(LedgerError, match="request_conflict"):
            other.reserve(code, "line", "3" * 64, q)
        for _ in range(2):
            receipt = other.reconcile(code, "line", 300, evidence_sha256=EVIDENCE)
            assert receipt["charged_micro"] == 300
        with pytest.raises(LedgerError, match="result_conflict"):
            other.reconcile(code, "line", 300, evidence_sha256="4" * 64)
        assert other.balance(code) == {
            "available_micro": 5 * MICRO - 300,
            "charged_micro": 300,
            "held_micro": 0,
        }
        assert [r["kind"] for r in other.details(code)] == ["reconciled", "unknown", "held", "topup"]
        assert other.details(code)[0]["delta_micro"] == 260
    finally:
        other.engine.dispose()


@pytest.mark.parametrize("final", ["failed", "cancelled"])
def test_confirmed_zero_cost_failure_releases_once(ledger, final):
    code, _ = funded(ledger)
    q = quote("A", ledger.policy, day=TEST_DAY)
    ledger.reserve(code, "line", FINGERPRINT, q)
    for _ in range(2):
        assert ledger.finish(code, "line", final)["charged_micro"] == 0
    assert ledger.balance(code)["available_micro"] == 5 * MICRO
    assert ledger.operator_usage()["committed_micro"] == 0
    with pytest.raises(LedgerError, match="result_conflict"):
        ledger.finish(code, "line", "settled", 100)


def test_provider_overage_is_operator_cost_and_stops_at_injected_monthly_cap(ledger):
    ledger.policy = replace(ledger.policy, provider_monthly_micro=160, warning_percent=80)
    code, _ = funded(ledger)
    q = quote("A", ledger.policy, day=TEST_DAY)
    ledger.reserve(code, "line", FINGERPRINT, q)
    assert ledger.operator_usage() == {"cap_micro": 160, "committed_micro": 140, "alert": True}
    ledger.finish(code, "line", "settled", actual_micro=220)
    assert ledger.balance(code)["charged_micro"] == 140
    assert ledger.operator_usage()["committed_micro"] == 220
    with pytest.raises(LedgerError, match="provider_monthly_limit"):
        ledger.reserve(code, "another", "a" * 64, q)


def test_unknown_held_across_month_then_booked_when_confirmed(ledger):
    ledger.policy = replace(ledger.policy, provider_monthly_micro=200)
    code, _ = funded(ledger)
    q = quote("A", ledger.policy, day=TEST_DAY)
    ledger.reserve(code, "line", FINGERPRINT, q)
    ledger.finish(code, "line", "unknown")
    ledger.clock = lambda: datetime(2027, 1, 1, tzinfo=UTC)
    second, _ = funded(ledger, ref="second")
    with pytest.raises(LedgerError, match="provider_monthly_limit"):
        ledger.reserve(second, "next", "a" * 64, q)
    ledger.reconcile(code, "line", 100, evidence_sha256=EVIDENCE)
    assert ledger.operator_usage()["committed_micro"] == 100


def test_utc_payer_limit_minor_slot_and_tampered_quote(ledger):
    ledger.policy = replace(ledger.policy, payer_daily_micro=140)
    code, _ = funded(ledger)
    q = quote("A", ledger.policy, day=TEST_DAY)
    with pytest.raises(LedgerError, match="payer_daily_limit"):
        ledger.reserve(code, "minor", FINGERPRINT, q, minor=True)
    with pytest.raises(LedgerError, match="price_changed"):
        ledger.reserve(code, "cheaper", FINGERPRINT, dict(q, amount_micro=1))
    ledger.reserve(code, "line", FINGERPRINT, q)
    with pytest.raises(LedgerError, match="payer_daily_limit"):
        ledger.reserve(code, "again", FINGERPRINT, q)
    ledger.clock = lambda: datetime(2026, 12, 6, tzinfo=UTC)
    assert ledger.reserve(code, "next-day", FINGERPRINT, q)["claimed"]


def test_abandoned_dispatch_is_not_claimed_by_replay(ledger):
    code, _ = funded(ledger)
    q = quote("A", ledger.policy, day=TEST_DAY)
    ledger.reserve(code, "line", FINGERPRINT, q)  # process dies before writing provider outcome
    assert ledger.get_request(code, "line")["status"] == "held"
    assert not ledger.reserve(code, "line", FINGERPRINT, q)["claimed"]
    assert ledger.reconcile(code, "line", 0, evidence_sha256=EVIDENCE)["charged_micro"] == 0


def test_receipt_distinguishes_estimate_and_final_usage_at_original_tariff(ledger):
    code, _ = funded(ledger)
    q = quote("测试", ledger.policy, day=TEST_DAY)
    ledger.reserve(code, "line", FINGERPRINT, q)
    ledger.finish(code, "line", "unknown")
    ledger.policy = replace(ledger.policy, prices=(Tariff("2026-12-04", q["model"], 2_000_000),))
    with pytest.raises(LedgerError, match="provider_usage_mismatch"):
        ledger.reconcile(code, "line", 400, evidence_sha256=EVIDENCE, actual_billable_characters=2)
    row = ledger.reconcile(code, "line", 280, evidence_sha256=EVIDENCE, actual_billable_characters=2)
    assert (row["billable_characters"], row["actual_billable_characters"]) == (4, 2)
    assert ledger.details(code)[0]["actual_billable_characters"] == 2
    assert row["charged_micro"] == 280


def test_stripe_test_signature_currency_mode_gross_and_event_identity(ledger):
    code = ledger.create_wallet()
    order = ledger.order(code, 5 * MICRO, "stripe-order", channel="stripe_test")
    secret = b"whsec_synthetic_not_a_real_webhook"
    adapter = StripeTestWebhook(ledger, "sk_test_synthetic", secret, clock=lambda: 1000)
    event = {
        "id": "synthetic-test-event",
        "type": "checkout.session.completed",
        "livemode": False,
        "data": {
            "object": {
                "livemode": False,
                "object": "checkout.session",
                "currency": "cny",
                "payment_status": "paid",
                "mode": "payment",
                "amount_total": 500,
                "client_reference_id": order["order_id"],
            }
        },
    }

    def submit(payload, *, at=1000, signing_key=secret):
        body = json.dumps(payload).encode()
        sig = hmac.new(signing_key, str(at).encode() + b"." + body, hashlib.sha256).hexdigest()
        return adapter.callback(body, f"t={at},v1={sig}")

    with pytest.raises(LedgerError, match="stripe_test_credentials_required"):
        StripeTestWebhook(ledger, "sk_live_synthetic", secret)
    for field, wrong in [
        ("livemode", True),
        ("currency", "usd"),
        ("payment_status", "unpaid"),
        ("amount_total", 501),
    ]:
        changed = {"object": {**event["data"]["object"], field: wrong}}
        with pytest.raises(LedgerError):
            submit(dict(event, data=changed))
    with pytest.raises(LedgerError, match="invalid_callback_signature"):
        submit(event, at=699)
    with pytest.raises(LedgerError, match="invalid_callback_signature"):
        submit(event, signing_key=b"wrong")
    assert submit(event) == submit(event)
    assert ledger.balance(code)["available_micro"] == 5 * MICRO
