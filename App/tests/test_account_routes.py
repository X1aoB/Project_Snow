"""Accounts and cloud records through the real public application. Synthetic visitors, no mail, no provider."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import replace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import Request
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError

from backend.snow_app.accounts.keys import encode
from backend.snow_app.accounts.mailer import CodeMailer
from backend.snow_app.accounts.routes import DOCUMENTS, PREFIX
from backend.snow_app.public_main import DEVELOPMENT_ANONYMOUS_COOKIE, create_app
from tests.test_accounts_store import OLD_KEY, Clock
from tests.test_public_api import _settings

AGREED = {name: DOCUMENTS[name] for name in ("terms", "privacy")}
SESSION = "snow_session_dev"


def _subject(request: Request) -> dict:
    return {"subject": request.state.subject_hash}


class Site:
    """One running application and as many browsers as a test needs."""

    def __init__(self, settings, store=None):
        self.app = create_app(settings, store=store)
        # Which subject the conversation routes would act for.
        self.app.router.routes.insert(0, APIRoute("/public/v2/test-subject", _subject, methods=["POST"]))
        self.accounts = self.app.state.account_gate.accounts
        self.clock = self.accounts._clock = Clock()

    def browser(self, origin="http://testserver"):
        return Browser(self, origin)


class Browser:
    def __init__(self, site, origin):
        self.site, self.origin, self.client = site, origin, TestClient(site.app, base_url=origin)

    def post(self, path, status=200, /, headers=None, **body):
        reply = self.client.post(path, json=body, headers={"Origin": self.origin, **(headers or {})})
        assert reply.status_code == status, (path, reply.status_code, reply.text[:400])
        return reply.json() if status == 200 else reply.json()["detail"]["code"]

    def get(self, path=PREFIX, status=200):
        reply = self.client.get(path)
        assert reply.status_code == status, (path, reply.status_code, reply.text[:400])
        return reply.json() if status == 200 else reply.json()["detail"]["code"]

    def code(self, email, **extra):
        self.site.clock.pass_time(minutes=1)
        return self.post(PREFIX + "/code", email=email, turnstile_token="development-bypass", **extra)

    def sign_in(self, email="someone@example.test", name="合成名字"):
        """Sign in with a code. An address without an account signs up with the same code, as the page does."""
        sent = self.code(email)
        proof = {"challenge_id": sent["challenge_id"], "code": sent["preview_code"], "accepted": AGREED, "device": "合成浏览器"}
        reply = self.client.post(PREFIX + "/sign-in", json={"method": "code", **proof}, headers={"Origin": self.origin})
        if reply.status_code == 422 and reply.json()["detail"]["code"] == "email_unregistered":
            return self.post(PREFIX + "/register", email=email, username=name, password="synthetic password 1", **proof)
        assert reply.status_code == 200, (reply.status_code, reply.text[:400])
        return reply.json()

    def confirm(self, email="someone@example.test"):
        sent = self.code(email)
        return self.post(PREFIX + "/sign-in", method="code", challenge_id=sent["challenge_id"], code=sent["preview_code"],
                         confirm=True)

    def cookie(self, name):
        return self.client.cookies.get(name)


def settings_for(tmp_path, **changes):
    base = {"accounts_v1": True, "account_keys": OLD_KEY, "cloud_records_v1": True, "cloud_object_root": tmp_path / "objects",
            "development_origins": ("http://testserver", "http://localhost:8080"), "auto_create_schema": True,
            "enabled_providers": ("deepseek", "moonshot")}
    return replace(_settings(), **{**base, **changes})


@pytest.fixture
def site(tmp_path):
    site = Site(settings_for(tmp_path))
    with TestClient(site.app):
        yield site


def test_record_requests_follow_the_displayed_session_or_fail_closed(site):
    one, two = site.browser(), site.browser()
    one.sign_in()
    two.sign_in("second@example.test")
    path = "/public/v2/records"
    stale = {"X-Snow-Record-Session": one.get()["session_id"]}
    assert two.post(path + "/enable", 409, headers=stale) == "record_session_changed"
    owner = one.post(path + "/enable", headers=stale)["records"]["owner_tag"]
    other = two.post(path + "/enable")["records"]["owner_tag"]
    assert len(owner) == 64 and owner != other
    assert two.client.get(path, headers=stale).status_code == 409
    assert two.post(path + "/push", 409, headers=stale, block_id=str(uuid4()), stream_id="shared", epoch=0,
                    records=[{"id": "sample", "v": 1, "data": {}}]) == "record_session_changed"
    assert two.post(path + "/clear", 409, headers=stale, stream_id="shared") == "record_session_changed"
    assert two.post(path + "/disable", 409, headers=stale) == "record_session_changed"
    assert two.get(path)["blocks"] == [] and two.get(path)["clears"] == []
    three = site.browser()
    three.sign_in()
    assert three.get()["records"]["owner_tag"] == owner
    assert three.client.get(path, headers=stale).status_code == 409
    assert three.get(path)["blocks"] == []


def test_remember_this_device_decides_how_long_the_cookie_lasts(site):
    for remember, lasts in ((True, "Max-Age=2592000"), (False, "")):
        browser = site.browser()
        sent = browser.code(f"device-{remember}@example.test")
        reply = browser.client.post(PREFIX + "/register", headers={"Origin": browser.origin}, json={
            "email": f"device-{remember}@example.test", "username": "合成名字", "password": "synthetic password 1",
            "challenge_id": sent["challenge_id"], "code": sent["preview_code"], "accepted": AGREED, "remember": remember})
        assert reply.status_code == 200, reply.text[:300]
        session = next(value for value in reply.headers.get_list("set-cookie") if value.startswith(SESSION))
        if lasts:
            assert lasts in session
        else:  # ends with the browser
            assert "max-age" not in session.lower() and "expires" not in session.lower()
        assert browser.get()["signed_in"]


def test_signing_up_opens_an_account_and_signing_out_leaves_a_different_visitor(site):
    browser = site.browser()
    assert browser.get() == {"signed_in": False, "documents": DOCUMENTS, "passkeys": True}
    sent = browser.code("Some.One@Example.test")
    visitor = browser.cookie(DEVELOPMENT_ANONYMOUS_COOKIE)
    assert browser.post(PREFIX + "/sign-in", 422, method="code", challenge_id=sent["challenge_id"],
                        code=sent["preview_code"]) == "agreement_required"
    # 12-09: a code alone no longer opens an account. Signing up needs a name; the same code finishes it.
    assert browser.post(PREFIX + "/sign-in", 422, method="code", challenge_id=sent["challenge_id"],
                        code=sent["preview_code"], accepted=AGREED) == "email_unregistered"
    reply = browser.client.post(PREFIX + "/register", headers={"Origin": browser.origin}, json={
        "email": "Some.One@Example.test", "username": "合成名字", "password": "synthetic password 1",
        "challenge_id": sent["challenge_id"], "code": sent["preview_code"], "accepted": AGREED})
    assert reply.json()["created"] and reply.json()["account"]["email"] == "some.one@example.test"
    assert reply.json()["account"]["username"] == "合成名字"
    cookies = reply.headers.get_list("set-cookie")
    assert any(value.startswith(SESSION) and "HttpOnly" in value and "SameSite=lax" in value for value in cookies)
    assert reply.headers["cache-control"] == "no-store"
    assert browser.cookie(DEVELOPMENT_ANONYMOUS_COOKIE) != visitor
    token = browser.cookie(SESSION)
    assert site.accounts.resolve(token).subject_id == visitor  # scene state and the day's schedule carry over

    view = browser.get()
    assert view["signed_in"] and view["accepted"] == {"terms": True, "privacy": True, "key_hosting": False}
    assert token not in json.dumps(view)
    after = browser.cookie(DEVELOPMENT_ANONYMOUS_COOKIE)
    assert browser.post(PREFIX + "/sign-out") == {"ended": 1}
    assert browser.cookie(SESSION) is None and browser.cookie(DEVELOPMENT_ANONYMOUS_COOKIE) not in {visitor, after}
    assert not browser.get()["signed_in"]
    assert not browser.sign_in("some.one@example.test")["created"]


def test_registration_check_proves_only_its_email_and_shares_attempts_without_opening_a_session(site):
    browser = site.browser()
    email = "signup@example.test"
    sent = browser.code(email)
    check = PREFIX + "/check-registration"
    proof = dict(email=email, challenge_id=sent["challenge_id"], code=sent["preview_code"])
    wrong = {**proof, "code": "101010" if proof["code"] != "101010" else "202020"}
    for _ in range(4):
        assert browser.post(check, 422, **wrong) == "code_wrong"
    assert browser.post(check, 422, **{**proof, "email": "other@example.test"}) == "code_wrong"
    assert browser.post(check, **proof) == {"available": True}
    assert not browser.get()["signed_in"] and not browser.cookie(SESSION)
    fields = dict(username="合成名字", password="synthetic password 1", accepted=AGREED)
    assert browser.post(PREFIX + "/register", **proof, **fields)["created"]
    other = site.browser()
    assert other.post(check, 422, **proof, turnstile_token="development-bypass") == "code_expired"
    new = other.code(email)
    current = dict(challenge_id=new["challenge_id"], code=new["preview_code"])
    assert other.post(check, email=email, **current) == {"available": False}
    assert not other.get()["signed_in"]
    assert other.post(PREFIX + "/sign-in", method="code", **current, accepted=AGREED)["signed_in"]


def test_registration_check_resend_expiry_and_exhaustion(site):
    browser = site.browser()
    email = "resend@example.test"
    endpoint = PREFIX + "/check-registration"

    def request():
        sent = browser.code(email)
        return dict(email=email, challenge_id=sent["challenge_id"], code=sent["preview_code"])

    old = request()
    assert browser.post(endpoint, **old)["available"]
    new = request()
    fields = dict(username="合成名字", password="synthetic password 1", accepted=AGREED)
    assert browser.post(PREFIX + "/register", 422, **old, **fields) == "code_expired"
    wrong = {**new, "code": "111111" if new["code"] != "111111" else "222222"}
    for _ in range(5):
        assert browser.post(endpoint, 422, **wrong) == "code_wrong"
    assert browser.post(PREFIX + "/register", 422, **new, **fields) == "code_expired"
    expired = request()
    assert browser.post(endpoint, **expired)["available"]
    site.clock.pass_time(minutes=11)
    assert browser.post(PREFIX + "/register", 422, **expired, **fields) == "code_expired"


def test_connected_preview_real_mail_is_sealed_and_never_displayed(site):
    site.app.state.local_code_delivery = lambda target: "test" if target.endswith("@example.test") else "smtp"
    browser = site.browser()
    sent = browser.code("synthetic@example.org")
    assert "preview_code" not in sent
    assert "preview_code" in browser.code("synthetic@example.test")
    outbox = []
    mailer = CodeMailer(site.accounts, "mail@example.test", outbox.append)
    assert mailer.run_once() and not mailer.run_once() and len(outbox) == 1
    value = re.search(r"\d{6}", outbox[0].get_content()).group()
    assert browser.post(PREFIX + "/check-registration", email="synthetic@example.org",
                        challenge_id=sent["challenge_id"], code=value)["available"]
    site.app.state.local_code_delivery = lambda _: "unavailable"
    assert browser.post(PREFIX + "/code", 503, email="another@example.org") == "local_mail_unavailable"
    assert not mailer.run_once()


def test_production_never_shows_a_code_and_mails_it_instead(tmp_path):
    settings = settings_for(tmp_path, allow_insecure_dev=False, auto_create_schema=True, public_origin="https://snow.example.test",
                            turnstile_hostname="snow.example.test", development_origins=())
    silent = Site(replace(settings, cloud_object_root=tmp_path / "silent"))
    with TestClient(silent.app):  # without a mailbox there is no code to wait for
        browser = silent.browser("https://snow.example.test")
        assert browser.client.get("/public/v1/config").json()["accounts"]["email"] is False
        assert browser.post(PREFIX + "/code", 503, email="a@example.test") == "email_unavailable"
        assert browser.post(PREFIX + "/register", 503, email="a@example.test", username="合成名字", password="synthetic password 1",
                            accepted=AGREED) == "email_unavailable"
    site = Site(replace(settings, account_email_from="小吉终端 <code@example.test>"))
    site.app.state.local_code_delivery = lambda _: "test"  # local flags have no effect outside development
    with TestClient(site.app):
        browser = site.browser("https://snow.example.test")
        assert browser.client.get("/public/v1/config").json()["accounts"]["email"] is True
        assert site.app.state.account_gate.cookie == "__Host-snow_session"
        assert browser.post(PREFIX + "/code", 403, email="a@example.test", turnstile_token="development-bypass") == "turnstile_required"
        site.app.state.async_store.store.mark_verified(
            hashlib.sha256(f"project-snow-public\x1f{browser.cookie('__Host-snow_anon')}".encode()).hexdigest(), "account")
        sent = browser.post(PREFIX + "/code", email="a@example.test")
        assert set(sent) == {"challenge_id", "expires_ms", "resend_after_ms"}
        delivered, failures = [], [OSError("synthetic outage")]

        def send(message):
            if failures:
                raise failures.pop()
            delivered.append(message)

        mailer = CodeMailer(site.accounts, "小吉终端 <code@example.test>", send)
        with site.accounts.engine.connect() as db:
            stored = str(db.execute(text("SELECT * FROM acct_mail")).all())
        assert "example.test" not in stored
        assert mailer.run_once() and not delivered and not mailer.run_once()  # waits before trying again
        site.clock.pass_time(seconds=6)
        assert mailer.run_once() and not mailer.run_once()
        code = re.search(r"\d{6}", delivered[0].get_content()).group()
        assert delivered[0]["To"] == "a@example.test" and code not in stored
        reply = browser.client.post(PREFIX + "/register", headers={"Origin": browser.origin}, json={
            "email": "a@example.test", "username": "合成名字", "password": "synthetic password 1",
            "challenge_id": sent["challenge_id"], "code": code, "accepted": AGREED})
        assert reply.status_code == 200, reply.text[:300]
        assert any(v.startswith("__Host-snow_session=") and "Secure" in v and "Path=/" in v and "Domain" not in v
                   for v in reply.headers.get_list("set-cookie"))


def test_an_address_with_and_without_an_account_get_the_same_answer(site):
    site.browser().sign_in("known@example.test")
    answers = []
    for address in ("known@example.test", "unknown@example.test"):
        reply = site.browser().code(address)
        answers.append({key: type(value).__name__ for key, value in reply.items()})
    assert answers[0] == answers[1]
    for name in ("known", "nobody"):
        assert site.browser().post(PREFIX + "/sign-in", 422, method="password", username=name, password="synthetic password 9",
                                   accepted=AGREED, turnstile_token="development-bypass") == "password_wrong"


def test_codes_and_guesses_are_limited(site):
    browser = site.browser()
    for _ in range(5):
        browser.code("target@example.test")
    site.clock.pass_time(minutes=1)
    assert browser.post(PREFIX + "/code", 429, email="target@example.test") == "rate_limit_exceeded"
    for _ in range(5):  # the address allowance does not depend on which browser asks
        site.clock.pass_time(minutes=1)
        assert site.browser().post(PREFIX + "/code", 429, email="target@example.test",
                                   turnstile_token="development-bypass") == "rate_limit_exceeded"
    guesser = site.browser()
    outcomes = [guesser.client.post(PREFIX + "/sign-in", headers={"Origin": guesser.origin}, json={
        "method": "password", "username": "victim", "password": f"synthetic guess {n}", "accepted": AGREED,
        "turnstile_token": "development-bypass"}).status_code for n in range(14)]
    assert outcomes == [422] * 10 + [429] * 4


@pytest.fixture
def everyone_passes_for_human(monkeypatch):
    """Listed before ``site``: the application takes the checker when it is built."""
    monkeypatch.setattr("backend.snow_app.public_main.verify_turnstile", AsyncMock(return_value=True))


def test_the_whole_site_mails_only_so_many_codes_a_day(everyone_passes_for_human, site, monkeypatch):
    # Codes leave through the admin mailbox, which stops sending for up to a day after 500 letters (Gmail, 12-10).
    monkeypatch.setattr("backend.snow_app.accounts.routes.CODES_PER_DAY", 3)

    def ask(n):  # every request from another network, for another address
        client = TestClient(site.app, base_url="http://testserver", client=(f"198.51.100.{n}", 50000))
        return client.post(PREFIX + "/code", headers={"Origin": "http://testserver"}, json={"email": f"person{n}@example.test"})

    replies = [ask(n) for n in range(5)]
    assert [reply.status_code for reply in replies] == [200] * 3 + [429] * 2
    assert replies[-1].json()["detail"]["code"] == "rate_limit_exceeded"


def test_password_lists_are_stopped_per_name_and_per_address(everyone_passes_for_human, site):
    def guess(address, name, attempt):
        client = TestClient(site.app, base_url="http://testserver", client=(address, 50000))
        return client.post(PREFIX + "/sign-in", headers={"Origin": "http://testserver"}, json={
            "method": "password", "username": name, "password": f"synthetic guess {attempt}", "accepted": AGREED}).status_code

    # One name from many addresses, then many names from one address. Each request is a new visitor.
    assert [guess(f"198.51.100.{n}", "victim", n) for n in range(13)] == [422] * 10 + [429] * 3
    assert [guess("203.0.113.7", f"name{n}", n) for n in range(32)] == [422] * 30 + [429] * 2


def test_nothing_private_reaches_the_log(site, caplog):
    caplog.set_level(1)
    browser = site.browser()
    sent = browser.code("private.person@example.test")
    browser.post(PREFIX + "/register", email="private.person@example.test", username="private-name", password="synthetic password 1",
                 challenge_id=sent["challenge_id"], code=sent["preview_code"], accepted=AGREED)
    browser.post(PREFIX + "/password", username="private-name", password="synthetic password 1")
    codes = browser.post(PREFIX + "/recovery-codes")["recovery_codes"]
    browser.post("/public/v1/byok/session", provider="deepseek", api_key="sk-synthetic-private-key-000000", store="account",
                 accepted_transit_notice=True, accepted_cost_notice=True, accepted_local_history_notice=True,
                 accepted_key_hosting=DOCUMENTS["key_hosting"], turnstile_token="development-bypass")
    browser.post("/public/v2/records/enable")
    browser.post("/public/v2/records/push", block_id=str(uuid4()), stream_id="shared", epoch=0,
                 records=[{"id": "m1", "v": 1, "data": {"text": "只有本人能看的话"}}])
    browser.post(PREFIX + "/sign-in", 422, method="password", username="private-name", password="synthetic wrong 1", confirm=True)
    browser.post(PREFIX + "/sign-in", 422, method="password", email="private.person@example.test", password="synthetic wrong 1", confirm=True)
    written = caplog.text + "".join(str(vars(record)) for record in caplog.records)
    for private in ("private.person", sent["preview_code"], "private-name", "synthetic password 1", "synthetic wrong 1", codes[0],
                    "sk-synthetic-private-key", "只有本人能看的话", browser.cookie(SESSION)):
        assert private not in written, private


def test_sensitive_changes_need_a_recent_proof_of_identity(site):
    browser = site.browser()
    browser.sign_in()
    site.clock.pass_time(minutes=16)
    for path, body in (("/recovery-codes", {}), ("/close", {}), ("/password", {"username": "name", "password": "synthetic password 1"}),
                       ("/code", {"email": "new@example.test", "purpose": "link"}), ("/passkey/options", {"purpose": "register"})):
        assert browser.post(PREFIX + path, 403, **body) == "confirmation_required"
    assert browser.post("/public/v2/records/disable", 403) == "confirmation_required"
    other = site.browser()
    other.sign_in("other@example.test")
    sent = browser.code("other@example.test")
    assert browser.post(PREFIX + "/sign-in", 422, method="code", challenge_id=sent["challenge_id"], code=sent["preview_code"],
                        confirm=True) == "confirmation_mismatch"
    assert browser.post(PREFIX + "/close", 403) == "confirmation_required"
    assert browser.confirm()["confirmed"] and len(browser.get(PREFIX + "/sessions")["sessions"]) == 1
    codes = browser.post(PREFIX + "/recovery-codes")["recovery_codes"]
    phone = site.browser()
    assert phone.post(PREFIX + "/sign-in", method="recovery", recovery_code=codes[0], accepted=AGREED,
                      turnstile_token="development-bypass")["signed_in"]
    browser.post(PREFIX + "/password", username="name", password="synthetic password 1")
    assert phone.post(PREFIX + "/recovery-codes", 401) == "session_expired"  # changing the password ended other sessions
    assert browser.post(PREFIX + "/close")["purge_after_ms"] and browser.get()["account"]["purge_after_ms"]
    assert browser.post(PREFIX + "/reopen")["account"]["purge_after_ms"] is None


def test_signing_up_needs_a_proved_address_and_a_name_that_may_repeat(site):
    browser, form = site.browser(), {"username": "分析员一号", "password": "synthetic password 1", "accepted": AGREED,
                                     "turnstile_token": "development-bypass"}
    sent = browser.code("first@example.test")
    wrong = "111111" if sent["preview_code"] != "111111" else "222222"
    assert browser.post(PREFIX + "/register", 422, email="first@example.test", **form) == "code_expired"  # no code, no address
    assert browser.post(PREFIX + "/register", 422, email="first@example.test", challenge_id=sent["challenge_id"], code=wrong,
                        **form) == "code_wrong"
    made = browser.post(PREFIX + "/register", email="first@example.test", challenge_id=sent["challenge_id"], code=sent["preview_code"], **form)
    assert made["created"] and made["account"]["username"] == "分析员一号" and "recovery_codes" not in made
    assert browser.post(PREFIX + "/register", 409, email="x@example.test", username="x", password="synthetic password 1",
                        accepted=AGREED) == "already_signed_in"
    assert site.browser().sign_in("second@example.test", name="分析员一号")["created"]  # the same name again is fine
    again = site.browser()
    sent = again.code("first@example.test")
    assert again.post(PREFIX + "/register", 409, email="first@example.test", challenge_id=sent["challenge_id"],
                      code=sent["preview_code"], **form) == "email_taken"
    # The refusal did not use the code up: it signs in.
    assert not again.post(PREFIX + "/sign-in", method="code", challenge_id=sent["challenge_id"], code=sent["preview_code"],
                          accepted=AGREED)["created"]
    # A password signs in with the address, never with a name others may share.
    assert site.browser().post(PREFIX + "/sign-in", method="password", email="First@Example.test", password="synthetic password 1",
                               accepted=AGREED, turnstile_token="development-bypass")["signed_in"]
    assert site.browser().post(PREFIX + "/sign-in", 422, method="password", username="分析员一号", password="synthetic password 1",
                               accepted=AGREED, turnstile_token="development-bypass") == "password_wrong"


def test_an_ended_session_is_told_so_instead_of_becoming_a_stranger(site):
    browser, admin = site.browser(), site.browser()
    browser.sign_in()
    subject = browser.post("/public/v2/test-subject")["subject"]
    admin.sign_in()
    sessions = admin.get(PREFIX + "/sessions")
    target = next(row["session_id"] for row in sessions["sessions"] if row["session_id"] != sessions["current"])
    assert admin.post(PREFIX + "/sign-out", scope="one", session_id=target) == {"ended": 1}
    assert browser.post("/public/v2/test-subject", 401) == "session_expired" and browser.cookie(SESSION) is None
    # What is bound to the account stays valid on its other devices and means nothing to a stranger.
    assert admin.post("/public/v2/test-subject")["subject"] == subject
    assert browser.post("/public/v2/test-subject")["subject"] != subject


def test_writes_from_other_sites_are_refused(site):
    browser = site.browser()
    browser.sign_in()
    for headers in ({}, {"Origin": "https://evil.example"}, {"Origin": "null"}):
        assert browser.client.post(PREFIX + "/sign-out", json={}, headers=headers).status_code == 403
    form = browser.client.post(PREFIX + "/sign-out", data={"scope": "this"}, headers={"Origin": browser.origin})
    assert form.status_code == 415 and browser.get()["signed_in"]
    read = browser.client.get(PREFIX, headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in read.headers


def test_a_hosted_key_works_for_its_own_account_only_and_never_comes_back(site, monkeypatch):
    seen = []

    async def discover(spec, key, client=None):
        seen.append((spec.provider_id, key))
        return {"models": [{"id": "synthetic-chat"}], "default_model": "synthetic-chat"}

    monkeypatch.setattr("backend.snow_app.public_main.discover_model_catalogue", discover)
    key = "sk-synthetic-account-key-0001"
    body = {"provider": "deepseek", "api_key": key, "accepted_transit_notice": True, "accepted_cost_notice": True,
            "accepted_local_history_notice": True, "turnstile_token": "development-bypass", "store": "account",
            "accepted_key_hosting": DOCUMENTS["key_hosting"]}
    stranger = site.browser()
    assert stranger.post("/public/v1/byok/session", 401, **body) == "sign_in_required"
    laptop, phone, other = site.browser(), site.browser(), site.browser()
    laptop.sign_in(), phone.sign_in(), other.sign_in("other@example.test")
    assert laptop.post("/public/v1/byok/session", 422, **{**body, "accepted_key_hosting": ""}) == "agreement_required"
    saved = laptop.post("/public/v1/byok/session", **body)
    assert saved["stored"] and saved["credential"].startswith("acct1.") and laptop.get()["accepted"]["key_hosting"]
    line = phone.get()["line"]
    assert line["credential"] == saved["credential"] and line["provider"] == "deepseek"
    ask = {"provider": "deepseek", "credential": line["credential"], "request_id": str(uuid4())}
    assert phone.post("/public/v1/byok/models", **ask)["default_model"] == "synthetic-chat" and seen == [("deepseek", key)]
    assert phone.post(PREFIX + "/line", action="model", model="synthetic-chat")["line"]["model"] == "synthetic-chat"
    assert other.post("/public/v1/byok/models", 401, **ask) == "line_expired"
    assert stranger.post("/public/v1/byok/models", 401, **ask) == "sign_in_required"
    assert laptop.post("/public/v1/byok/models", 401, **{**ask, "provider": "moonshot"}) == "line_expired"
    with site.accounts.engine.connect() as db:
        rows = "".join(str(tuple(row)) for table in inspect(db).get_table_names() for row in db.execute(text(f"SELECT * FROM {table}")))
    assert key not in rows and key not in json.dumps(phone.get())

    assert laptop.post(PREFIX + "/line", action="withdraw") == {"line": None}
    assert not laptop.get()["accepted"]["key_hosting"]
    assert phone.post("/public/v1/byok/models", 401, **ask) == "line_expired"
    laptop.post("/public/v1/byok/session", **{**body, "retention": "tab"})
    site.clock.pass_time(hours=13)
    assert laptop.get()["line"] is None
    laptop.post("/public/v1/byok/session", **body)
    laptop.post("/public/v1/byok/revoke")
    assert phone.get()["line"] is None


def test_hosted_model_length_preserves_the_selected_name_and_saved_line(site):
    """This also runs under the PostgreSQL API role via test_accounts_sync_postgres."""
    browser = site.browser()
    browser.sign_in()
    browser.post("/public/v1/byok/session", provider="deepseek", api_key="synthetic-fixture",
                 accepted_transit_notice=True, accepted_cost_notice=True, accepted_local_history_notice=True,
                 turnstile_token="development-bypass", store="account", accepted_key_hosting=DOCUMENTS["key_hosting"])
    model = "chat-" + "雪" * 154 + "🌨"
    assert len(model) == 160
    current = browser.post(PREFIX + "/line", action="model", model=model)["line"]
    assert current["model"] == model
    for length in (161, 200):
        name = model + "x" * (length - len(model))
        error = browser.post(PREFIX + "/line", 422, action="model", model=name)
        assert error == "hosted_model_too_long"
        assert browser.get()["line"] == current
    assert browser.post(PREFIX + "/line", 422, action="model", model="abc\x00def") == "invalid_request"


class Authenticator:
    """A software passkey that signs whatever page asks, so the server has to notice."""

    def __init__(self, rp_id="localhost"):
        self.key, self.rp_id, self.id, self.count = ec.generate_private_key(ec.SECP256R1()), rp_id, uuid4().bytes + b"cred", 0

    def _client(self, kind, challenge, origin, **extra):
        return json.dumps({"type": kind, "challenge": challenge, "origin": origin, **extra}).encode()

    def _data(self, flags, tail=b""):
        self.count += 1
        return hashlib.sha256(self.rp_id.encode()).digest() + bytes([flags]) + self.count.to_bytes(4, "big") + tail

    def create(self, challenge, origin="http://localhost:8080", flags=0x45):
        tail = bytes(16) + len(self.id).to_bytes(2, "big") + self.id + b"cose"
        spki = self.key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
        return {"credential_id": encode(self.id), "client_data": encode(self._client("webauthn.create", challenge, origin)),
                "authenticator_data": encode(self._data(flags, tail)), "public_key": encode(spki)}

    def get(self, challenge, origin="http://localhost:8080", flags=0x05, **extra):
        client, data = self._client("webauthn.get", challenge, origin, **extra), self._data(flags)
        signature = self.key.sign(data + hashlib.sha256(client).digest(), ec.ECDSA(SHA256()))
        return {"credential_id": encode(self.id), "client_data": encode(client), "authenticator_data": encode(data),
                "signature": encode(signature)}


def test_passkeys_answer_one_challenge_from_this_site_for_this_visitor(site):
    origin = "http://localhost:8080"
    owner, token = site.browser(origin), Authenticator()
    owner.sign_in()

    def options(browser, purpose):
        return browser.post(PREFIX + "/passkey/options", purpose=purpose)["challenge"]

    for bad in ({"origin": "https://evil.example"}, {"flags": 0x41}):  # another page; no user verification
        assert owner.post(PREFIX + "/passkey", 422, passkey=token.create(options(owner, "register"), **bad)) == "passkey_rejected"
    challenge = options(owner, "register")
    assert owner.post(PREFIX + "/passkey", passkey=token.create(challenge), label="手机")["account"]["passkeys"] == 1
    assert owner.post(PREFIX + "/passkey", 422, passkey=Authenticator().create(challenge)) == "challenge_used"
    assert owner.post(PREFIX + "/passkey", 422, passkey=Authenticator().create(options(site.browser(origin), "sign_in"))) == "challenge_expired"

    def enter(browser, answer, status=200):
        return browser.post(PREFIX + "/sign-in", status, method="passkey", passkey=answer, accepted=AGREED,
                            turnstile_token="development-bypass")

    visitor, thief = site.browser(origin), site.browser(origin)
    visitor.code("warm-up@example.test"), thief.code("warm-up2@example.test")  # both now have a visitor cookie
    stolen = token.get(options(visitor, "sign_in"))
    assert enter(thief, stolen, 422) == "challenge_expired"
    for bad in ({"origin": "https://evil.example"}, {"flags": 0x01}, {"crossOrigin": True}):
        assert enter(visitor, token.get(options(visitor, "sign_in"), **bad), 422) == "passkey_rejected"
    forged = Authenticator()
    forged.id = token.id
    assert enter(visitor, forged.get(options(visitor, "sign_in")), 422) == "passkey_rejected"
    late = options(visitor, "sign_in")
    site.clock.pass_time(minutes=6)
    assert enter(visitor, token.get(late), 422) == "challenge_expired"
    good = token.get(options(visitor, "sign_in"))
    assert enter(visitor, good)["signed_in"]
    assert enter(site.browser(origin), good, 422) in {"challenge_expired", "challenge_used"}


def test_records_follow_the_account_between_browsers(site):
    laptop, phone, other = site.browser(), site.browser(), site.browser()
    laptop.sign_in(), phone.sign_in(), other.sign_in("other@example.test")
    records = "/public/v2/records"
    assert laptop.get(records, 409) == "sync_off" and not laptop.get()["records"]["enabled"]
    assert laptop.post(records + "/enable")["records"]["enabled"]
    other.post(records + "/enable")
    big = "字" * 100_000  # far above the ordinary request limit
    now = site.clock.now.timestamp() * 1000
    sync = {"block_id": str(uuid4()), "stream_id": "thread:character_001", "epoch": 0,
            "records": [{"id": "m1", "v": int(now) - 5, "data": {"text": big}}]}
    assert laptop.post(records + "/push", **sync)["seq"] == 1 and laptop.post(records + "/push", **sync)["duplicate"]
    page = phone.get(records)
    assert page["blocks"][0]["records"][0]["data"]["text"] == big
    assert other.get(records)["blocks"] == [] and other.get(records + "?cursor=" + page["cursor"])["reset"]
    assert laptop.get()["records"]["streams"][0]["records"] == 1
    clear = {"stream_id": "thread:character_001", "expected_epoch": 0, "cursor": page["cursor"]}
    assert phone.post(records + "/clear", 409, **{**clear, "cursor": "old.0"}) == "record_space_changed"
    assert phone.post(records + "/clear", **clear)["epoch"] == 1
    assert phone.post(records + "/clear", **clear)["epoch"] == 1
    assert phone.post(records + "/clear", stream_id="shared")["epoch"] == 1  # legacy client
    assert laptop.post(records + "/push", 409, **{**sync, "block_id": str(uuid4())}) == "stream_cleared"
    assert laptop.post(records + "/push", 422, **{**sync, "block_id": str(uuid4()), "epoch": 1, "records": [
        {"id": "m2", "v": 1, "data": {"api_key": "synthetic"}}]}) == "private_field"
    assert site.browser().post(records + "/push", 413, **sync) == "request_too_large"  # only a signed-in page may send blocks
    assert site.browser().get(records, 401) == "sign_in_required"
    assert laptop.post(records + "/disable") == {"records": {"enabled": False}}


def test_upkeep_removes_a_closed_account_with_its_records(site, tmp_path):
    browser = site.browser()
    browser.sign_in()
    browser.post("/public/v2/records/enable")
    browser.post("/public/v2/records/push", block_id=str(uuid4()), stream_id="shared", epoch=0,
                 records=[{"id": "m1", "v": 1, "data": {"text": "合成"}}])
    browser.post(PREFIX + "/close")
    site.clock.pass_time(days=8)
    site.app.state.account_upkeep()
    with site.accounts.engine.connect() as db:
        assert db.execute(text("SELECT COUNT(*) FROM acct_account")).scalar_one() == 0
        assert db.execute(text("SELECT COUNT(*) FROM sync_space")).scalar_one() == 0
        assert db.execute(text("SELECT COUNT(*) FROM sync_object WHERE state='garbage'")).scalar_one() == 1


def test_a_failing_upkeep_job_is_reported_after_the_others_had_their_turn(site):
    browser = site.browser()
    browser.sign_in()
    browser.post(PREFIX + "/close")
    site.clock.pass_time(days=8)
    first = [True]

    def clock():
        if first:
            first.clear()
            raise RuntimeError("synthetic")
        return site.clock()

    site.accounts._clock = clock
    with pytest.raises(RuntimeError, match="synthetic"):
        site.app.state.account_upkeep()
    with site.accounts.engine.connect() as db:
        assert db.execute(text("SELECT COUNT(*) FROM acct_account")).scalar_one() == 0


def test_a_database_outage_is_not_mistaken_for_a_signed_out_visitor(site, monkeypatch):
    browser = site.browser()
    browser.sign_in()

    def down(*args, **kwargs):
        raise OperationalError("synthetic", {}, Exception("down"))

    with monkeypatch.context() as broken:
        broken.setattr(site.accounts.engine, "begin", down)
        assert browser.get(status=503) == "public_database_unavailable"
    assert browser.get()["signed_in"]


HOSTILE = ["' OR '1'='1", "'; DROP TABLE acct_account; --", "\" OR 1=1 --", "1); DELETE FROM acct_session; --", "%' OR '%'='",
           "\\'; SELECT pg_sleep(5); --", "admin'/*", "${7*7}{{7*7}}", "\u0000", "﹪＇ OR 1=1", "../../etc/passwd", "a" * 5000]


@pytest.mark.parametrize("value", HOSTILE)
def test_hostile_text_is_data_everywhere(site, value):
    """Every text field of every account and record route: refused or stored, never executed, never a server error."""
    witness = site.browser()
    witness.sign_in("witness@example.test")
    witness.post("/public/v2/records/enable")
    visitor = site.browser()
    visitor.sign_in("visitor@example.test")
    visitor.post("/public/v2/records/enable")
    anonymous = site.browser()
    device = {"accepted": AGREED, "turnstile_token": "development-bypass"}
    attempts = [
        (anonymous, PREFIX + "/code", {"email": value, "turnstile_token": "development-bypass"}),
        (anonymous, PREFIX + "/code", {"email": f"{value}@example.test", "turnstile_token": "development-bypass"}),
        (anonymous, PREFIX + "/sign-in", {"method": "code", "challenge_id": value, "code": value, **device}),
        (anonymous, PREFIX + "/sign-in", {"method": "password", "username": value, "password": value, **device}),
        (anonymous, PREFIX + "/sign-in", {"method": "recovery", "recovery_code": value, **device}),
        (anonymous, PREFIX + "/sign-in", {"method": "passkey", "passkey": dict.fromkeys(
            ("credential_id", "client_data", "authenticator_data", "signature"), value), **device}),
        (anonymous, PREFIX + "/register", {"username": value, "password": value + "padding", "device": value, **device}),
        (visitor, PREFIX + "/sign-out", {"scope": "one", "session_id": value}),
        (visitor, PREFIX + "/line", {"action": "model", "model": value}),
        (visitor, PREFIX + "/password", {"username": value, "password": "synthetic password 1"}),
        (visitor, PREFIX + "/email", {"challenge_id": value, "code": value}),
        (visitor, "/public/v2/records/clear", {"stream_id": value}),
        (visitor, "/public/v2/records/push", {"block_id": value, "stream_id": value, "epoch": 0, "records": [{"id": value, "v": 1, "data": {}}]}),
        (visitor, "/public/v2/records/push", {"block_id": str(uuid4()), "stream_id": "shared", "epoch": 0,
                                              "records": [{"id": "m1", "v": 1, "data": {"text": value, value[:40]: value}}]}),
        (visitor, "/public/v1/byok/models", {"provider": "deepseek", "credential": "acct1." + value, "request_id": str(uuid4())}),
    ]
    for browser, path, body in attempts:
        reply = browser.client.post(path, json=body, headers={"Origin": browser.origin})
        assert reply.status_code < 500, (path, reply.status_code, reply.text[:200])
        site.clock.pass_time(minutes=1)
    for query in (value, "x" + value):
        assert visitor.client.get("/public/v2/records", params={"cursor": query}).status_code == 200
    visitor.client.cookies.set(SESSION, re.sub(r"[^\x21-\x7e]|[;,\"\\]", "_", value)[:3000])
    assert visitor.client.get(PREFIX).status_code == 200
    assert witness.get()["account"]["email"] == "witness@example.test" and witness.get()["records"]["enabled"]
    with site.accounts.engine.connect() as db:
        assert {"acct_account", "acct_session", "sync_space"} <= set(inspect(db).get_table_names())


def test_retired_billing_is_absent_even_with_legacy_environment(site, monkeypatch):
    from backend.snow_app.config import PublicSettings
    monkeypatch.setenv("PUBLIC_VOICE_BILLING_V1", "true")
    assert "voice_billing_v1" not in PublicSettings.__dataclass_fields__
    retired = ("/public/v2/credit", "/public/v2/office", "/public/v2/voice/speak")
    assert not any(getattr(route, "path", "").startswith(retired) for route in site.app.routes)
    client = site.browser().client
    config = client.get("/public/v1/config").json()
    assert "voice_credit" not in config["accounts"] and "voice" not in config
    assert not hasattr(site.app.state, "speech")
    for endpoint in (*retired, "/public/v2/credit/topup", "/public/v2/credit/refund"):
        assert client.post(endpoint, json={}, headers={"Origin": "http://testserver"}).status_code in (404, 405)


def test_the_switch_is_off_by_default(tmp_path):
    with TestClient(create_app(_settings())) as client:
        assert "accounts" not in client.get("/public/v1/config").json()
        assert client.get(PREFIX).status_code == 404
        assert client.post(PREFIX + "/code", json={"email": "a@example.test"}, headers={"Origin": "http://testserver"}).status_code in {404, 405}
    with pytest.raises(RuntimeError, match="PUBLIC_ACCOUNT_KEYS"):
        create_app(replace(_settings(), accounts_v1=True))
    with pytest.raises(RuntimeError, match="PUBLIC_CLOUD_OBJECT_ROOT"):
        create_app(replace(settings_for(tmp_path), cloud_object_root=None))


def test_new_terms_do_not_auto_accept_or_end_an_existing_session(site, monkeypatch):
    old = {"terms": "2026-12-20", "privacy": "2026-12-20"}
    device, later = site.browser(), site.browser()
    with monkeypatch.context() as previous:
        for key, value in old.items():
            previous.setitem(DOCUMENTS, key, value)
            previous.setitem(AGREED, key, value)
        device.sign_in("existing@example.test")
        before = device.get()
        assert before["accepted"]["terms"] and before["accepted"]["privacy"]
    current = device.get()
    assert current["signed_in"] and current["session_id"] == before["session_id"]
    assert current["accepted"] == {"terms": False, "privacy": False, "key_hosting": False}
    assert current["documents"]["privacy"] == current["documents"]["terms"] == "2026-12-30"
    assert current["documents"]["key_hosting"] == "2026-12-30"
    code = later.code("existing@example.test")
    proof = dict(method="code", challenge_id=code["challenge_id"], code=code["preview_code"])
    assert later.post(PREFIX + "/sign-in", 422, **proof, accepted=old) == "agreement_required"
    assert not later.get()["signed_in"] and device.get()["accepted"] == current["accepted"]
    # Checking the version precedes consuming the challenge. Explicit confirmation can finish the login.
    assert later.post(PREFIX + "/sign-in", **proof, accepted=AGREED)["signed_in"]
    assert later.get()["history_scope"] == current["history_scope"]
    assert device.get()["accepted"] == {"terms": True, "privacy": True, "key_hosting": False}
