"""Voice credit on accounts, refunds and books. ``test_accounts_sync_postgres.py`` repeats every case on PostgreSQL."""
from __future__ import annotations

import hashlib
from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from backend.snow_app.accounts import appoint as appoint_command
from backend.snow_app.accounts.routes import DOCUMENTS
from backend.snow_app.accounts.routes import PREFIX as ACCOUNT
from backend.snow_app.accounts.store import AccountStore
from backend.snow_app.public_main import create_app
from backend.snow_app.voice_pay import routes
from backend.snow_app.voice_pay.finance import Finance
from backend.snow_app.voice_pay.ledger import AccountOwner, Ledger
from backend.snow_app.voice_pay.pricing import MICRO, LedgerError, quote
from backend.snow_app.voice_pay.routes import PREFIX
from tests.test_account_routes import HOSTILE, SESSION, settings_for, site  # noqa: F401
from tests.test_accounts_store import OLD_KEY, accounts, clock, engine, refused, sign_up  # noqa: F401
from tests.test_public_api import _settings

AGREED_CREDIT = {"voice_credit": DOCUMENTS["voice_credit"]}
LINE = 1_120  # what the four Chinese characters below cost, in micro-yuan


@pytest.fixture
def ledger(engine, clock):  # noqa: F811
    return Ledger(engine, clock=clock)


@pytest.fixture
def owner_engine(engine):  # noqa: F811
    return engine


@pytest.fixture
def finance(ledger):
    return Finance(ledger)


def member(accounts, ledger, name="someone"):  # noqa: F811
    owner = AccountOwner(sign_up(accounts, f"{name}@example.test").account_id, "s" * 64)
    ledger.open_account_wallet(owner)
    return owner


def pay(ledger, owner, yuan):
    order = ledger.order(owner, yuan * MICRO, str(uuid4()))
    ledger.credit_verified("fake", order["order_id"], hashlib.sha256(order["order_id"].encode()).hexdigest(), yuan * MICRO)
    return order["order_id"]


def speak(ledger, owner, words="本机合成", outcome="settled"):
    request_id, price = str(uuid4()), quote(words, ledger.policy, day=ledger._now()[:10])
    ledger.reserve(owner, request_id, "1" * 64, price)
    ledger.finish(owner, request_id, outcome, price["amount_micro"] if outcome == "settled" else None)
    return request_id


def denied(code, call, *args, **kwargs):
    with pytest.raises(LedgerError) as caught:
        call(*args, **kwargs)
    assert str(caught.value) == code


def change(engine, sql, **values):  # noqa: F811
    with engine.begin() as db:
        db.execute(text(sql), values)


def test_an_account_has_one_wallet_that_nobody_else_can_open(accounts, ledger, engine):  # noqa: F811
    owner, other = member(accounts, ledger), member(accounts, ledger, "other")
    ledger.open_account_wallet(owner)
    order = pay(ledger, owner, 10)
    assert ledger.balance(owner)["available_micro"] == 10 * MICRO
    assert ledger.balance(other)["available_micro"] == 0
    denied("order_not_found", ledger.get_order, other, order)
    denied("order_conflict", ledger.order, other, 10 * MICRO, order)
    denied("wallet_not_found", ledger.balance, AccountOwner(str(uuid4())))
    with engine.connect() as db:
        stored = db.execute(text("SELECT code_hash FROM vp_wallet")).scalars().all()
    for value in stored:  # an account wallet has no balance code, not even the stored value itself
        denied("invalid_balance_code", ledger.balance, value)


@pytest.mark.parametrize("amount,code", [
    (MICRO // 2, "topup_requires_whole_yuan"), (5 * MICRO + 10_000, "topup_requires_whole_yuan"),
    (1001 * MICRO, "above_maximum_topup"), (0, "invalid_amount"), (-MICRO, "invalid_amount"),
    (True, "invalid_amount"), (5.0 * MICRO, "invalid_amount")])
def test_top_ups_are_whole_yuan_within_limits(accounts, ledger, amount, code):  # noqa: F811
    denied(code, ledger.order, member(accounts, ledger), amount, str(uuid4()))


def test_the_daily_limit_follows_the_hong_kong_day_and_nothing_limits_the_month(accounts, ledger, clock):  # noqa: F811
    owner, long_line = member(accounts, ledger), "合" * 10_000  # 2.8 yuan
    pay(ledger, owner, 1000)
    clock.now = clock.now.replace(hour=15, minute=30)  # 23:30 in Hong Kong
    for _ in range(7):
        speak(ledger, owner, long_line)
    denied("payer_daily_limit", speak, ledger, owner, long_line)
    assert ledger.spent_today(owner) == 19_600_000
    clock.pass_time(minutes=29)
    denied("payer_daily_limit", speak, ledger, owner, long_line)
    clock.pass_time(minutes=1)  # midnight in Hong Kong, still the same day in UTC
    assert ledger.spent_today(owner) == 0
    for _ in range(20):
        for _ in range(7):
            speak(ledger, owner, long_line)
        clock.pass_time(days=1)
    assert ledger.operator_usage()["cap_micro"] is None and not ledger.operator_usage()["alert"]


def test_unused_credit_goes_back_to_the_payments_it_came_from(accounts, ledger, finance, clock):  # noqa: F811
    owner = member(accounts, ledger)
    denied("nothing_to_refund", finance.request_refund, owner)
    first = pay(ledger, owner, 5)
    clock.pass_time(hours=1)
    second = pay(ledger, owner, 1)
    speak(ledger, owner)  # leaves 5.99888
    asked = finance.request_refund(owner)
    assert [(row["order_id"], row["amount_micro"]) for row in asked] == [(second, MICRO), (first, 4_990_000)]
    assert ledger.balance(owner)["available_micro"] == 10_000 - LINE  # less than a fen cannot be paid back
    denied("nothing_to_refund", finance.request_refund, owner)
    denied("insufficient_balance", speak, ledger, owner, "合" * 100)

    declined, approved = asked
    finance.decide(declined["request_id"], approve=False, operator="合成操作员", note="合成说明")
    assert ledger.balance(owner)["available_micro"] == MICRO + 10_000 - LINE
    denied("channel_reference_required", finance.decide, approved["request_id"], approve=True, operator="合成操作员",
           channel_reference="  ")
    done = finance.decide(approved["request_id"], approve=True, operator="合成操作员", channel_reference="synthetic-refund-1")
    assert finance.decide(approved["request_id"], approve=True, operator="合成操作员", channel_reference="synthetic-refund-1") == done
    for other in ({"approve": False}, {"approve": True, "channel_reference": "synthetic-refund-2"}):
        denied("refund_already_decided", finance.decide, approved["request_id"], operator="合成操作员", **other)
    assert finance.open_refunds() == []
    assert [(row["status"], row["note"]) for row in finance.refunds_of(owner)] in (
        [("declined", "合成说明"), ("done", "")], [("done", ""), ("declined", "合成说明")])

    # The refunded part of a payment cannot be claimed again, the rest of it can.
    again = finance.request_refund(owner)
    assert [(row["order_id"], row["amount_micro"]) for row in again] == [(second, MICRO)]
    denied("refund_not_found", finance.decide, "refund-unknown", approve=False, operator="合成操作员")


@pytest.mark.parametrize("decided", [False, True])
def test_a_payment_never_returns_more_than_it_brought(accounts, ledger, finance, clock, decided):  # noqa: F811
    owner = member(accounts, ledger)
    older = pay(ledger, owner, 5)
    clock.pass_time(hours=1)
    newer = pay(ledger, owner, 5)
    lost = speak(ledger, owner, "合" * 10_000, outcome="unknown")  # holds 2.8 yuan
    asked = finance.request_refund(owner)
    assert [(row["order_id"], row["amount_micro"]) for row in asked] == [(newer, 5 * MICRO), (older, 2_200_000)]
    if decided:
        finance.decide(asked[0]["request_id"], approve=True, operator="合成操作员", channel_reference="synthetic")
    finance.resolve(finance.unresolved()[0]["wallet"], lost, billed_characters=0, evidence="合成账单，这一条没有计费")
    late, = finance.request_refund(owner)
    assert (late["order_id"], late["amount_micro"]) == (older, 2_800_000)


def test_an_unknown_outcome_is_settled_from_the_statement(accounts, ledger, finance):  # noqa: F811
    owner = member(accounts, ledger)
    pay(ledger, owner, 1)
    request_id = speak(ledger, owner, outcome="unknown")
    denied("reconciliation_required", speak, ledger, owner)
    waiting, = finance.unresolved()
    assert (waiting["request_id"], waiting["reserved_micro"]) == (request_id, LINE)
    denied("invalid_reference", finance.resolve, waiting["wallet"], request_id, billed_characters=0, evidence="short")
    denied("request_not_found", finance.resolve, "0" * 32, request_id, billed_characters=0, evidence="合成账单，这一条没有计费")
    finance.resolve(waiting["wallet"], request_id, billed_characters=0, evidence="合成账单，这一条没有计费")
    assert ledger.balance(owner) == {"available_micro": MICRO, "held_micro": 0, "charged_micro": 0}
    assert finance.unresolved() == []
    speak(ledger, owner)


def test_each_day_is_closed_once_and_adds_up(accounts, ledger, finance, clock, engine, owner_engine):  # noqa: F811
    assert finance.close_finished_days() == 0
    owner, other = member(accounts, ledger), member(accounts, ledger, "other")
    pay(ledger, owner, 10)
    pay(ledger, other, 5)
    speak(ledger, owner)
    speak(ledger, other, outcome="failed")
    late = speak(ledger, owner, outcome="unknown")
    asked, = finance.request_refund(owner)
    assert finance.close_finished_days() == 0  # today is not over
    clock.pass_time(days=1)
    assert finance.close_finished_days() == 1
    finance.resolve(finance.unresolved()[0]["wallet"], late, billed_characters=8, evidence="合成账单：8 个计费字符")
    finance.decide(asked["request_id"], approve=True, operator="合成操作员", channel_reference="synthetic-refund")
    clock.pass_time(days=3)
    assert finance.close_finished_days() == 3
    assert finance.close_finished_days() == 0

    first, second, third, fourth = finance.closed_days()
    assert first == {"day": "2026-12-07", "payments": 2, "paid_in_micro": 15 * MICRO, "channel_fee_micro": 0,
                     "spent_micro": 2 * LINE, "provider_micro": LINE, "refunded_micro": 0,
                     "refund_waiting_micro": 9_990_000, "owed_to_visitors_micro": 15 * MICRO - 2 * LINE}
    assert (second["spent_micro"], second["provider_micro"]) == (0, LINE)  # the late statement, on the day it came
    assert (second["refunded_micro"], second["refund_waiting_micro"]) == (9_990_000, 0)
    assert third["owed_to_visitors_micro"] == fourth["owed_to_visitors_micro"] == 5 * MICRO + 10_000 - 2 * LINE
    lines = finance.month_csv("2026-12").splitlines()
    assert len(lines) == 5 and lines[1] == "2026-12-07,2,15.000000,0.000000,0.002240,0.001120,0.000000,9.990000,14.997760"
    assert len(finance.month_csv("2026-11").splitlines()) == 1

    # Whoever edits rows by hand leaves a trace, even when wallet and history are changed together.
    change(engine, "UPDATE vp_wallet SET available_micro=available_micro+:x", x=MICRO)
    denied("books_do_not_balance", finance.check)
    clock.pass_time(days=1)
    denied("books_do_not_balance", finance.close_finished_days)
    change(engine, "UPDATE vp_wallet SET available_micro=available_micro-:x", x=MICRO)
    wallet = "(SELECT wallet FROM vp_account_wallet WHERE account_id=:a)"
    change(engine, f"UPDATE vp_wallet SET available_micro=available_micro+1 WHERE wallet={wallet}", a=owner.account_id)
    change(engine, "INSERT INTO vp_history(seq,wallet,kind,reference,delta_micro,available_micro,created) "
                   f"VALUES (-1,{wallet},'topup','forged',1,1,'2026-12-07T13:00:00.000000+00:00')", a=owner.account_id)
    finance.check()
    denied("books_do_not_balance", finance.close_finished_days)
    if engine.dialect.name == "postgresql":  # takes the owner's rights; the API's role is refused
        change(owner_engine, "ALTER TABLE vp_day_close DISABLE TRIGGER USER")
    change(owner_engine, "UPDATE vp_day_close SET totals=REPLACE(totals,:old,:new)", old='"payments":2', new='"payments":3')
    denied("closed_day_changed", finance.closed_days)


def test_an_account_with_money_left_is_neither_closed_nor_deleted(accounts, ledger, finance, clock, engine):  # noqa: F811
    owner, other = member(accounts, ledger), member(accounts, ledger, "other")
    waiting = ledger.order(owner, MICRO, str(uuid4()))
    pay(ledger, owner, 1)
    refused("credit_left", finance.may_close, owner.account_id)
    asked, = finance.request_refund(owner)
    refused("credit_left", finance.may_close, owner.account_id)
    finance.decide(asked["request_id"], approve=True, operator="合成操作员", channel_reference="synthetic-1")
    finance.may_close(owner.account_id)
    for leaving in (owner, other):
        accounts.close(leaving.account_id)
    clock.pass_time(days=8)
    third = sign_up(accounts, "third@example.test").account_id
    accounts.close(third)
    clock.pass_time(days=8)
    refused("conflict", accounts.purge_due)  # credit switched off: nobody with a wallet is deleted, the others are
    refused("account_missing", accounts.profile, third)
    assert accounts.profile(owner.account_id) and accounts.profile(other.account_id)

    # The order that was open all along is paid after its owner asked to leave.
    ledger.credit_verified("fake", waiting["order_id"], "2" * 64, MICRO)
    assert accounts.purge_due(finance.before_purge) == 1  # the other account, which is owed nothing
    assert finance.return_credit_of_closing_accounts(accounts.now_ms()) == 1
    assert finance.return_credit_of_closing_accounts(accounts.now_ms()) == 0
    assert accounts.purge_due(finance.before_purge) == 0
    late, = finance.open_refunds()
    assert (late["order_id"], late["amount_micro"]) == (waiting["order_id"], MICRO)
    finance.decide(late["request_id"], approve=True, operator="合成操作员", channel_reference="synthetic-2")
    assert accounts.purge_due(finance.before_purge) == 1
    finance.check()
    with engine.connect() as db:
        assert db.execute(text("SELECT COUNT(*) FROM vp_account_wallet")).scalar_one() == 0
        assert db.execute(text("SELECT COUNT(*) FROM vp_refund")).scalar_one() == 2  # the books stay, without a person


def topped_up(site, yuan=10, email="someone@example.test"):  # noqa: F811
    browser, order_id = site.browser(), str(uuid4())
    browser.sign_in(email)
    browser.post(PREFIX + "/topup", order_id=order_id, yuan=yuan, accepted=AGREED_CREDIT)
    browser.post(PREFIX + "/preview-pay", order_id=order_id)
    return browser, order_id


def test_topping_up_takes_a_signed_in_account_and_one_agreement(site):  # noqa: F811
    browser, order_id = site.browser(), str(uuid4())
    assert site.browser().client.get("/public/v1/config").json()["accounts"]["voice_credit"]
    assert browser.get(PREFIX, 401) == "sign_in_required"
    for path, body in (("/topup", {"order_id": order_id, "yuan": 1}), ("/preview-pay", {"order_id": order_id}), ("/refund", {})):
        assert browser.post(PREFIX + path, 401, **body) == "sign_in_required"
    browser.sign_in()
    shown = browser.get()["credit"]
    assert (shown["available_micro"], shown["choices_yuan"], shown["minimum_yuan"], shown["maximum_yuan"],
            shown["daily_limit_micro"]) == (0, [1, 5, 10, 20, 50, 100], 1, 1000, 20 * MICRO)
    assert browser.get(PREFIX) == {"credit": shown, "entries": [], "next": None}
    assert browser.post(PREFIX + "/topup", 422, order_id=order_id, yuan=10) == "agreement_required"
    assert browser.post(PREFIX + "/topup", 422, order_id=order_id, yuan=10, accepted={"voice_credit": "2020-01-01"}) == "agreement_required"
    for _ in range(2):  # a repeated request is the same order
        assert browser.post(PREFIX + "/topup", order_id=order_id, yuan=10, accepted=AGREED_CREDIT)["order"]["status"] == "pending"
    assert browser.get()["credit"]["available_micro"] == 0
    for _ in range(2):  # so is a repeated payment notice
        assert browser.post(PREFIX + "/preview-pay", order_id=order_id)["credit"]["available_micro"] == 10 * MICRO
    assert browser.post(PREFIX + "/topup", 409, order_id=order_id, yuan=20) == "order_conflict"
    assert browser.post(PREFIX + "/topup", 422, order_id=str(uuid4()), yuan=1001) == "above_maximum_topup"
    assert browser.post(PREFIX + "/topup", order_id=str(uuid4()), yuan=7)["order"]["amount_micro"] == 7 * MICRO
    entry, = browser.get(PREFIX)["entries"]
    assert (entry["kind"], entry["delta_micro"], entry["reference"]) == ("topup", 10 * MICRO, order_id)


def test_nobody_reaches_another_accounts_credit(site):  # noqa: F811
    _, theirs = topped_up(site, 50, "other@example.test")
    visitor, _ = topped_up(site, 1)
    assert visitor.post(PREFIX + "/preview-pay", 409, order_id=theirs) == "order_not_found"
    assert visitor.post(PREFIX + "/topup", 409, order_id=theirs, yuan=50) == "order_conflict"
    page = visitor.get(PREFIX)
    assert page["credit"]["available_micro"] == MICRO and len(page["entries"]) == 1
    for extra in ("account_id", "wallet", "subject", "amount_micro", "channel", "status"):
        assert visitor.post(PREFIX + "/topup", 422, order_id=str(uuid4()), yuan=1, **{extra: "1"})


def test_only_a_server_talking_to_its_own_machine_takes_pretend_money(site):  # noqa: F811
    # No payment channel exists, so nothing on the site accepts a notice that money arrived.
    assert not [route.path for route in site.app.routes if any(word in getattr(route, "path", "") for word in (
        "callback", "webhook", "notify"))]
    browser, order_id = topped_up(site)
    elsewhere = TestClient(site.app, base_url=browser.origin, client=("203.0.113.9", 50000), cookies={SESSION: browser.cookie(SESSION)})
    for path, body in (("/topup", {"order_id": str(uuid4()), "yuan": 5}), ("/preview-pay", {"order_id": order_id})):
        reply = elsewhere.post(PREFIX + path, json=body, headers={"Origin": browser.origin})
        assert (reply.status_code, reply.json()["detail"]["code"]) == (503, "payment_unavailable")
    assert elsewhere.get(PREFIX).json()["credit"]["available_micro"] == 10 * MICRO


def test_history_comes_in_pages(site, monkeypatch):  # noqa: F811
    monkeypatch.setattr(routes, "PAGE", 2)
    browser, _ = topped_up(site, 1)
    for yuan in (2, 3, 4):
        order_id = str(uuid4())
        browser.post(PREFIX + "/topup", order_id=order_id, yuan=yuan)
        browser.post(PREFIX + "/preview-pay", order_id=order_id)
    seen, cursor = [], ""
    while cursor is not None:
        page = browser.get(PREFIX + (f"?before={cursor}" if cursor else ""))
        seen += [entry["delta_micro"] // MICRO for entry in page["entries"]]
        cursor = page["next"]
    assert seen == [4, 3, 2, 1]


def test_money_out_asks_who_you_are_and_closing_waits_for_it(site):  # noqa: F811
    browser, _ = topped_up(site)
    finance = Finance(Ledger(site.accounts.engine))
    site.clock.pass_time(hours=1)
    assert browser.post(PREFIX + "/refund", 403) == "confirmation_required"
    browser.confirm()
    assert browser.post(ACCOUNT + "/close", 409) == "credit_left"
    credit = browser.post(PREFIX + "/refund")["credit"]
    assert (credit["available_micro"], credit["refunds"][0]["status"]) == (0, "requested")
    assert browser.post(PREFIX + "/refund", 409) == "nothing_to_refund"
    assert browser.post(ACCOUNT + "/close", 409) == "credit_left"
    finance.decide(finance.open_refunds()[0]["request_id"], approve=True, operator="合成操作员", channel_reference="synthetic")
    assert browser.get()["credit"]["refunds"][0]["status"] == "done"
    browser.post(ACCOUNT + "/close")
    assert browser.post(PREFIX + "/topup", 403, order_id=str(uuid4()), yuan=1) == "account_closing"
    site.clock.pass_time(days=8)
    site.app.state.account_upkeep()
    with site.accounts.engine.connect() as db:
        assert db.execute(text("SELECT COUNT(*) FROM acct_account")).scalar_one() == 0


@pytest.mark.parametrize("value", [*HOSTILE, -1, 0, 1.5, "10", True, None, 10**30, [1], {"$gt": 0}])
def test_hostile_credit_requests_change_nothing(site, value):  # noqa: F811
    browser, order_id = topped_up(site)
    for path, body in (("/topup", {"order_id": value, "yuan": 1}), ("/topup", {"order_id": str(uuid4()), "yuan": value}),
                       ("/topup", {"order_id": str(uuid4()), "yuan": 1, "accepted": value}),
                       ("/topup", {"order_id": str(uuid4()), "yuan": 1, "accepted": {"voice_credit": value}}),
                       ("/preview-pay", {"order_id": value}), ("/refund", {"amount": value})):
        reply = browser.client.post(PREFIX + path, json=body, headers={"Origin": browser.origin})
        assert reply.status_code in {200, 422}, (path, reply.status_code, reply.text[:200])
        # Already agreed, so an odd agreement value is ignored and the order itself is ordinary.
        assert reply.status_code == 422 or body.get("yuan") == 1 and "accepted" in body
    assert browser.client.get(PREFIX, params={"before": str(value)}).status_code in {200, 422}
    forged = browser.client.post(PREFIX + "/preview-pay", json={"order_id": order_id}, headers={"Origin": "https://evil.example"})
    assert forged.status_code == 403
    assert browser.get(PREFIX)["credit"]["available_micro"] == 10 * MICRO
    assert len(browser.get(PREFIX)["entries"]) == 1


def test_an_outage_is_reported_as_one(site, monkeypatch):  # noqa: F811
    browser, _ = topped_up(site)

    def down(*args, **kwargs):
        raise OperationalError("synthetic", {}, Exception("down"))

    monkeypatch.setattr(Ledger, "balance", down)
    assert browser.get(PREFIX, 503) == "public_database_unavailable"


def test_credit_and_the_sites_own_model_lines_are_off_by_default(tmp_path):
    with TestClient(create_app(settings_for(tmp_path, voice_billing_v1=False))) as client:
        config = client.get("/public/v1/config")
        assert config.json()["accounts"]["voice_credit"] is False and "site1" not in config.text
        assert client.get(PREFIX).status_code == 404
        # The reserved handle opens nothing, whoever sends it.
        reply = client.post("/public/v1/byok/models", headers={"Origin": "http://testserver"},
                            json={"provider": "deepseek", "credential": f"site1.{uuid4()}", "request_id": str(uuid4())})
        assert (reply.status_code, reply.json()["detail"]["code"]) == (404, "line_unavailable")
    with pytest.raises(RuntimeError, match="PUBLIC_ACCOUNTS_V1"):
        create_app(replace(settings_for(tmp_path), accounts_v1=False))


OFFICE = "/public/v2/office"
BOSS = "boss@example.test"


def appoint(site, owner_engine, name=BOSS):  # noqa: F811
    """On PostgreSQL the site signs in with a role that cannot do this; the database owner can."""
    engine = owner_engine if owner_engine.dialect.name == "postgresql" else site.accounts.engine  # noqa: F811
    AccountStore(engine, site.accounts.keys, clock=site.clock).appoint(name)


def asked_back(site, yuan=10):  # noqa: F811
    """A visitor with one refund waiting and one line of speech nobody knows the outcome of."""
    visitor, _ = topped_up(site, yuan)
    ledger = Ledger(site.accounts.engine, clock=site.clock)
    lost = speak(ledger, AccountOwner(site.accounts.resolve(visitor.cookie(SESSION)).account_id, "s" * 64), outcome="unknown")
    visitor.post(PREFIX + "/refund")
    return visitor, lost


def test_only_the_admin_account_has_an_office(site, owner_engine):  # noqa: F811
    visitor, lost = asked_back(site)
    boss, stranger = site.browser(), site.browser()
    boss.sign_in(BOSS)
    request_id = visitor.get()["credit"]["refunds"][0]["request_id"]
    reads = ("", "/2026-12.csv")
    writes = ((f"/refunds/{request_id}", {"outcome": "paid_back", "channel_reference": "synthetic"}),
              ("/statements", {"wallet": "0" * 32, "request_id": lost, "billed_characters": 0, "evidence": "合成账单，没有计费"}),
              ("/transfers", {"transfer_id": str(uuid4()), "kind": "payout", "fen": 100, "day": "2026-12-07", "reference": "x"}))

    def closed_to(browser):
        """The answer is the one an address that never existed gives, whatever is sent."""
        for path in reads:
            assert browser.client.get(OFFICE + path).content == browser.client.get("/public/v2/nowhere" + path).content
        for path, body in writes:
            for sent in (body, {}):
                reply, unknown = (browser.client.post(base + path, json=sent, headers={"Origin": browser.origin})
                                  for base in (OFFICE, "/public/v2/nowhere"))
                assert (reply.status_code, reply.content) == (unknown.status_code, unknown.content) and reply.status_code == 405

    for browser in (visitor, boss, stranger):
        closed_to(browser)
    appoint(site, owner_engine)
    assert (boss.get()["account"]["role"], visitor.get()["account"]["role"]) == ("admin", "user")
    for browser in (visitor, stranger):
        closed_to(browser)
    assert len(boss.get(OFFICE)["refunds"]) == 1 and boss.client.get(OFFICE).headers["cache-control"] == "no-store"
    assert boss.post(ACCOUNT + "/close", 409) == "admin_account"

    site.clock.pass_time(minutes=16)  # an open session is not enough to move money
    assert boss.get(OFFICE, 403) == "confirmation_required"
    for path, body in writes:
        assert boss.post(OFFICE + path, 403, **body) == "confirmation_required"
    boss.confirm(BOSS)
    assert len(boss.get(OFFICE)["refunds"]) == 1

    appoint(site, owner_engine, "someone@example.test")  # there is one seat
    closed_to(boss)
    assert (boss.get()["account"]["role"], visitor.get()["account"]["role"]) == ("user", "admin")
    refused("account_missing", appoint, site, owner_engine, "nobody@example.test")


def test_the_office_decides_refunds_and_settles_statements(site, owner_engine):  # noqa: F811
    visitor, lost = asked_back(site)
    boss = site.browser()
    boss.sign_in(BOSS)
    appoint(site, owner_engine)
    seen = boss.get(OFFICE)
    asked, unclear = seen["refunds"][0], seen["unresolved"][0]
    assert (seen["today"]["paid_in_micro"], seen["problem"], unclear["request_id"]) == (10 * MICRO, None, lost)
    account_id = site.accounts.resolve(visitor.cookie(SESSION)).account_id
    assert "someone" not in str(seen) and account_id not in str(seen)
    decision = {"outcome": "paid_back", "channel_reference": "synthetic"}
    statement = {"wallet": unclear["wallet"], "request_id": lost, "billed_characters": 0, "evidence": "合成账单，这一条没有计费"}
    for value in HOSTILE:
        for path, body in ((f"/refunds/{asked['request_id']}", {**decision, "outcome": value}),
                           ("/statements", {**statement, "wallet": value}), ("/statements", {**statement, "request_id": value})):
            assert boss.post(OFFICE + path, 422, **body)
    for value in ("' OR '1'='1", "x; DROP TABLE vp_wallet", "refund-unknown"):
        assert boss.client.get(f"{OFFICE}/{value}.csv").status_code == 422
        assert boss.client.post(f"{OFFICE}/refunds/{value}", json=decision, headers={"Origin": boss.origin}).status_code == 422
    assert boss.post(f"{OFFICE}/refunds/refund-{'0' * 32}", 409, **decision) == "refund_not_found"
    assert boss.post(f"{OFFICE}/refunds/{asked['request_id']}", 409, outcome="paid_back", channel_reference=" ") == "channel_reference_required"
    assert boss.post(f"{OFFICE}/refunds/{asked['request_id']}", **decision)["refunds"] == []
    assert boss.post(f"{OFFICE}/refunds/{asked['request_id']}", 409, outcome="declined") == "refund_already_decided"
    assert boss.post(OFFICE + "/statements", **statement)["unresolved"] == []
    assert visitor.get()["credit"]["refunds"][0]["status"] == "done"
    with site.accounts.engine.connect() as db:  # who decided is written down by the session, not by a form
        assert db.execute(text("SELECT operator FROM vp_refund_request")).scalar_one() == site.accounts.resolve(boss.cookie(SESSION)).account_id
    site.clock.pass_time(days=1)
    finance = Finance(Ledger(site.accounts.engine, clock=site.clock))
    finance.close_finished_days()
    boss.confirm(BOSS)
    assert boss.get(OFFICE)["days"][0]["refunded_micro"] == asked["amount_micro"]
    export = boss.client.get(OFFICE + "/2026-12.csv")
    assert export.content.decode("utf-8-sig").startswith("日期,充值笔数") and "2026-12-07,1,10.000000" in export.text
    change(site.accounts.engine, "UPDATE vp_wallet SET available_micro=available_micro+1")
    assert boss.get(OFFICE)["problem"] == "books_do_not_balance"


def test_transfers_show_where_the_money_should_be(accounts, ledger, finance, clock, engine):  # noqa: F811
    def move(kind, fen, transfer_id=None, day="2026-12-07", reference="合成流水号", **more):
        finance.record_transfer(transfer_id=transfer_id or str(uuid4()), kind=kind, fen=fen, day=day, reference=reference,
                                note=more.get("note", ""), operator="boss")

    assert set(finance.cash().values()) == {0}
    owner = member(accounts, ledger)
    paid = pay(ledger, owner, 100)
    change(engine, "UPDATE vp_order SET fee_micro=600000 WHERE order_id=:o", o=paid)  # the channel kept 0.6 yuan
    speak(ledger, owner, "合" * 1000)  # 0.28 yuan
    assert finance.cash() == {"channel_micro": 99_400_000, "bank_micro": 0, "provider_micro": -280_000,
                              "owed_to_visitors_micro": 99_720_000, "short_micro": 600_000}
    move("payout", 5000)
    move("provider", 2000)
    assert finance.cash() == {"channel_micro": 49_400_000, "bank_micro": 30_000_000, "provider_micro": 19_720_000,
                              "owed_to_visitors_micro": 99_720_000, "short_micro": 600_000}
    sent = str(uuid4())
    for _ in range(2):  # the same form sent twice is one transfer
        move("float", 100, sent)
    denied("transfer_conflict", move, "float", 200, sent)
    move("float", -100, note="上一笔记错了")
    assert finance.cash()["channel_micro"] == 49_400_000
    finance.request_refund(owner)  # asked for, not yet paid: still the visitor's
    assert finance.cash()["owed_to_visitors_micro"] == 99_720_000
    finance.decide(finance.open_refunds()[0]["request_id"], approve=True, operator="boss", channel_reference="synthetic")
    assert (finance.cash()["owed_to_visitors_micro"], finance.cash()["channel_micro"]) == (0, -50_320_000)
    denied("invalid_reference", move, "payout", 1, day="2026-12-08")  # tomorrow
    denied("invalid_reference", move, "payout", 1, day="2026-02-30")
    denied("invalid_reference", move, "payout", 1, reference="  ")
    denied("invalid_amount", move, "payout", 0)
    assert sorted((row["kind"], row["amount_micro"]) for row in finance.transfers()) == [
        ("float", -MICRO), ("float", MICRO), ("payout", 50 * MICRO), ("provider", 20 * MICRO)]


def test_the_admin_is_named_on_the_server(accounts, owner_engine, engine, monkeypatch, capsys):  # noqa: F811
    sign_up(accounts, BOSS)
    target = owner_engine

    class Settings:
        database_url, account_keys = "synthetic", OLD_KEY
        from_environment = classmethod(lambda cls: cls())

    class Kept:
        """The command closes its own connection; these tests still need theirs."""
        def __getattr__(self, name):
            return (lambda: None) if name == "dispose" else getattr(target, name)

    monkeypatch.setattr(appoint_command, "PublicSettings", Settings)
    monkeypatch.setattr(appoint_command, "create_engine", lambda url: Kept())
    assert (appoint_command.main([]), appoint_command.main(["nobody@example.test"]), appoint_command.main(["不 行"])) == (2, 1, 1)
    assert appoint_command.main([BOSS]) == 0 and "已设为管理员" in capsys.readouterr().out
    with engine.connect() as db:
        assert db.execute(text("SELECT count(*) FROM acct_admin")).scalar_one() == 1
    if engine is not owner_engine:  # the site's own database role is turned away
        target = engine
        assert appoint_command.main([BOSS]) == 1 and "库主" in capsys.readouterr().out
    Settings.account_keys = {}
    assert appoint_command.main([BOSS]) == 2
