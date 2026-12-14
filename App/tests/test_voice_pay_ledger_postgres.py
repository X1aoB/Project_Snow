"""Independent real PostgreSQL sessions and processes, each test with a fresh random schema."""
from __future__ import annotations

import hashlib
import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, inspect, text

from backend.snow_app.voice_pay.ledger import Ledger, LedgerError
from backend.snow_app.voice_pay.pricing import MICRO, Policy, quote
from tests.test_postgres_integration import database, migrate  # noqa: F401

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="real TEST_POSTGRES_URL required")


def _clock():
    return datetime(2026, 12, 5, tzinfo=UTC)


def _ledger(engine, policy=None):
    return Ledger(engine, policy, clock=_clock)


def _funded(ledger, name):
    code = ledger.create_wallet()
    ledger.order(code, 5 * MICRO, name)
    ledger.credit_verified("fake", name, hashlib.sha256(name.encode()).hexdigest(), 5 * MICRO)
    return code


def _race_provider(args):
    url, schema, barrier, code = args
    # A new engine lives entirely in each OS process. Passing a connection or
    # serializing only within Python would not provide the property under test.
    engine = create_engine(url, connect_args={"options": "-c search_path=" + schema + ",public"})
    try:
        ledger = _ledger(engine)
        quote_data = quote("本机合成", ledger.policy, day="2026-12-05")
        barrier.wait(timeout=30)
        claimed = ledger.reserve(code, "one-line", "a" * 64, quote_data)["claimed"]
        return os.getpid(), claimed
    finally:
        engine.dispose()


def test_sibling_processes_only_one_can_dispatch_and_one_debit(database):
    migrate(database)
    ledger = _ledger(database)
    code = _funded(ledger, "paid")
    with database.connect() as db:
        schema = db.execute(text("SELECT current_schema()")).scalar_one()
    ctx = multiprocessing.get_context("spawn")
    with ctx.Manager() as manager:
        gate = manager.Barrier(3)
        args = [(os.environ["TEST_POSTGRES_URL"], schema, gate, code)] * 3
        with ProcessPoolExecutor(max_workers=3, mp_context=ctx) as pool:
            results = list(pool.map(_race_provider, args))
    assert len({pid for pid, _ in results}) == 3
    assert sum(claimed for _, claimed in results) == 1
    assert ledger.balance(code)["held_micro"] == 1120
    assert [row["kind"] for row in ledger.details(code)] == ["held", "topup"]


def test_concurrent_wallets_share_hard_provider_cap_and_per_payer_limit(database):
    migrate(database)
    cap = 140 * 8
    policy = replace(Policy.load(), provider_monthly_micro=cap, payer_daily_micro=140 * 5)
    ledger = _ledger(database, policy)
    codes = [_funded(ledger, f"payment-{n}") for n in range(2)]
    q = quote("A", policy, day="2026-12-05")

    def run(i):
        try:
            return ledger.reserve(codes[i % 2], f"r{i}", "a" * 64, q)["claimed"]
        except LedgerError as exc:
            assert str(exc) in {"provider_monthly_limit", "payer_daily_limit"}
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(run, range(20))) == 8
    held = [ledger.balance(code)["held_micro"] for code in codes]
    assert sum(held) == cap and max(held) <= 140 * 5
    assert ledger.operator_usage()["alert"]


def test_callbacks_and_refunds_do_not_duplicate_or_overdraw(database):
    migrate(database)
    ledger = _ledger(database)
    code = ledger.create_wallet()
    ledger.order(code, 5 * MICRO, "fake")

    def callback(_):
        return ledger.credit_verified("fake", "fake", "b" * 64, 5 * MICRO)

    with ThreadPoolExecutor(max_workers=6) as pool:
        assert all(x["status"] == "paid" for x in pool.map(callback, range(12)))

    # Half of the requests compete for the same refund ID, half for independent ones.
    def refund(i):
        try:
            return ledger.refund_fake(code, "fake", "same" if i % 2 else f"r{i}", MICRO)["refund_id"]
        except LedgerError as exc:
            assert str(exc) == "exceeds_original_payment"
            return None

    with ThreadPoolExecutor(max_workers=6) as pool:
        refs = {ref for ref in pool.map(refund, range(16)) if ref is not None}
    assert len(refs) == 5 and ledger.balance(code)["available_micro"] == 0
    assert sum(row["kind"] == "refund" for row in ledger.details(code)) == 5
    assert sum(row["kind"] == "topup" for row in ledger.details(code)) == 1


def test_prepaid_amount_bounds_distinct_requests_and_settlement_replay(database):
    migrate(database)
    policy = replace(Policy.load(), payer_daily_micro=10 * MICRO)
    ledger = _ledger(database, policy)
    code = _funded(ledger, "fake")
    # Each of three reservations needs 2.8 yuan; the wallet only has 5.
    q = quote("甲" * 10000, policy, day="2026-12-05")

    def hold(i):
        try:
            return ledger.reserve(code, f"r{i}", "a" * 64, q)["request_id"]
        except LedgerError as exc:
            assert str(exc) == "insufficient_balance"

    with ThreadPoolExecutor(max_workers=3) as pool:
        claimed = [rid for rid in pool.map(hold, range(3)) if rid]
    assert len(claimed) == 1
    with ThreadPoolExecutor(max_workers=4) as pool:
        receipts = list(pool.map(lambda _: ledger.finish(code, claimed[0], "settled", MICRO), range(8)))
    assert all(r["charged_micro"] == MICRO for r in receipts)
    assert ledger.balance(code)["available_micro"] == 4 * MICRO


def test_migration_only_expands_and_old_writer_can_return(database):
    migrate(database, "20261109_0012")
    legacy_insert = text("INSERT INTO public_voice_budget_v1(scope,cap,held,spent) VALUES (:s,1000,0,0)")
    with database.begin() as db:
        before = {
            name: [c["name"] for c in inspect(db).get_columns(name)] for name in inspect(db).get_table_names()
        }
        db.execute(legacy_insert, {"s": "old-before"})
    migrate(database)
    ledger = _ledger(database)
    code = _funded(ledger, "after-upgrade")
    with database.begin() as db:
        assert all([c["name"] for c in inspect(db).get_columns(t)] == cols for t, cols in before.items())
        assert (
            db.execute(text("SELECT cap FROM public_voice_budget_v1 WHERE scope='old-before'")).scalar_one()
            == 1000
        )
        db.execute(legacy_insert, {"s": "old-again"})
    assert ledger.balance(code)["available_micro"] == 5 * MICRO
