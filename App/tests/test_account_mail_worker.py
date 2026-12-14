"""The mail process: it only sends codes with a complete mailbox, and it survives the database going away."""
from __future__ import annotations

import logging
import smtplib
import threading
import time
from dataclasses import replace

import pytest
from sqlalchemy.exc import OperationalError

from backend.snow_app import feedback_worker
from backend.snow_app.accounts.mailer import CodeMailer, compose
from tests.test_accounts_store import OLD_KEY, accounts, clock, engine  # noqa: F401
from tests.test_public_api import _settings

MAILBOX = {"account_keys": OLD_KEY, "account_email_from": "小吉终端 <code@example.test>", "account_smtp_host": "smtp.example.test",
           "account_smtp_username": "code@example.test", "account_smtp_password": "synthetic"}


ADMIN = {"feedback_email_from": "admin@example.test", "feedback_smtp_host": "smtp.admin.example.test",
         "feedback_smtp_username": "owner@example.test", "feedback_smtp_password": "synthetic-admin"}


@pytest.mark.parametrize("missing", [name for name in MAILBOX])
def test_an_incomplete_mailbox_sends_nothing(engine, missing):  # noqa: F811
    settings = replace(_settings(), **{**MAILBOX, missing: type(MAILBOX[missing])()})
    assert feedback_worker.code_mailer(settings, engine) is None
    # Not even with the admin mailbox ready: a mailbox of their own that is half set is a mistake to see.
    assert feedback_worker.code_mailer(replace(settings, **ADMIN), engine) is None


def test_without_a_mailbox_of_their_own_codes_leave_through_the_admin_mailbox(engine):  # noqa: F811
    settings = replace(_settings(), account_keys=OLD_KEY, **ADMIN)
    assert feedback_worker.code_mailbox(settings) == (("smtp.admin.example.test", 465, "owner@example.test", "synthetic-admin"),
                                                      "admin@example.test")
    assert feedback_worker.code_mailer(settings, engine) is not None
    assert feedback_worker.code_mailbox(replace(settings, account_email_from="小吉终端 <code@example.test>"))[1] == "小吉终端 <code@example.test>"
    assert feedback_worker.code_mailbox(replace(settings, **MAILBOX))[0][0] == "smtp.example.test"  # their own wins
    for missing in ADMIN:
        assert feedback_worker.code_mailer(replace(settings, **{missing: ""}), engine) is None
    assert feedback_worker.code_mailer(replace(settings, account_keys={}), engine) is None


def test_release_worker_explicitly_uses_the_admin_sender_even_if_smtp_sign_in_differs(engine, monkeypatch):
    import yaml
    from pathlib import Path
    compose_path = Path(__file__).parents[1] / "compose.prod.yml"
    service = yaml.safe_load(compose_path.read_text(encoding="utf8"))["services"]["feedback-mailer"]
    sender = service["environment"]["PUBLIC_ACCOUNT_EMAIL_FROM"]
    assert sender == "admin@xiaob.dev"
    deliveries = []
    monkeypatch.setattr(feedback_worker, "smtp_sender", lambda *args: deliveries.append)
    settings = replace(_settings(), account_keys=OLD_KEY, account_email_from=sender,
                       **{**ADMIN, "feedback_email_from": "other@example.test"})
    worker = feedback_worker.code_mailer(settings, engine)
    assert worker is not None
    worker.accounts.start_code("test@example.test", mail=True)
    assert worker.run_once() and not worker.run_once()
    assert len(deliveries) == 1 and deliveries[0]["From"].addresses[0].addr_spec == sender
    assert deliveries[0]["To"].addresses[0].addr_spec == "test@example.test"


def test_the_letter_says_what_the_code_is_for_and_comes_from_the_site(accounts):  # noqa: F811
    letters = []
    mailer = CodeMailer(accounts, "admin@example.test", letters.append)
    accounts.register("known@example.test", "合成名字", "synthetic password 1", check_code=False, platform="desktop")
    for address in ("new@example.test", "known@example.test"):
        accounts.start_code(address, mail=True)
        assert mailer.run_once()
    first, second = letters
    assert "你的注册验证码是" in first.get_content() and "你的登录验证码是" in second.get_content()
    assert str(first["From"]) == "小吉终端 <admin@example.test>" and first["Auto-Submitted"] == "auto-generated"
    linked = compose("小吉终端 <code@example.test>", {"to": "a@example.test", "code": "123456", "purpose": "link"})
    assert str(linked["From"]) == "小吉终端 <code@example.test>" and "你的绑定邮箱验证码是 123456" in linked.get_content()


def test_a_code_goes_out_within_seconds_and_leaves_no_trace_in_the_log(accounts, engine, monkeypatch, caplog):  # noqa: F811
    sent, arrived = [], threading.Event()

    class Server:
        def __init__(self, host, port, **_options):
            self.where = (host, port)

        def __enter__(self):
            return self

        def __exit__(self, *_error):
            return False

        def login(self, name, password):
            self.who = (name, password)

        def send_message(self, message):
            sent.append((self.where, self.who, message["To"], message.get_content()))
            arrived.set()

    monkeypatch.setattr(smtplib, "SMTP_SSL", Server)
    mailer, stopped = feedback_worker.code_mailer(replace(_settings(), **MAILBOX), engine), threading.Event()
    mailer.accounts._clock = accounts._clock
    real, failures = mailer.run_once, [OperationalError("SELECT", {}, Exception("someone@example.test"))]

    def run_once():
        if failures:
            raise failures.pop()
        return real()
    mailer.run_once = run_once
    worker = threading.Thread(target=feedback_worker.deliver_codes, args=(mailer, stopped), daemon=True)
    with caplog.at_level(logging.INFO):
        worker.start()
        code = accounts.start_code("someone@example.test", mail=True).code
        assert arrived.wait(8)
        time.sleep(.1)
        stopped.set()
        worker.join(5)
    (where, who, to, words), = sent
    assert (where, who, to) == (("smtp.example.test", 465), ("code@example.test", "synthetic"), "someone@example.test") and code in words
    assert "account_mail_OperationalError" in caplog.text and "example.test" not in caplog.text and code not in caplog.text
    assert not worker.is_alive()
