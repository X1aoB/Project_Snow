"""Synthetic mailbox. No SMTP connection or application database."""
from dataclasses import replace

from sqlalchemy import event, text

from backend.snow_app import feedback_worker
from backend.snow_app.world_circle import contracts as api
from backend.snow_app.world_circle import moderation
from tests.test_account_mail_worker import ADMIN
from tests.test_accounts_store import accounts, clock, engine  # noqa: F401
from tests.test_public_api import _settings
from tests.test_world_store import decide, players, world_terms  # noqa: F401


def test_only_one_alert_per_report_and_appeal(
        accounts, engine, monkeypatch, caplog):  # noqa: F811
    author, reporter, _ = players(accounts)
    root = author.post("合成的秘密原文")
    report = api.Report(post_id=root, reason="politics", text="合成举报说明")
    case = reporter(moderation.report, report)["case_id"]
    assert reporter(moderation.report, report)["case_id"] == case
    decide(accounts, case, "mute_7d")
    appeal = api.Appeal(case_id=case, text="合成申诉理由")
    assert author(moderation.appeal, appeal) == author(moderation.appeal, appeal)
    settings = replace(_settings(), **ADMIN, feedback_email_to="owner@example.test")
    sent = []
    monkeypatch.setattr(feedback_worker, "smtp_sender", lambda *args: sent.append)
    assert feedback_worker.world_mailer(replace(settings, feedback_email_to=""), engine) is None
    mailer = feedback_worker.world_mailer(settings, engine)
    statements = []

    def collect(_db, _cursor, sql, *_):
        statements.append(sql)

    event.listen(engine, "before_cursor_execute", collect)
    try:
        assert mailer.run_once(now_ms=accounts.now_ms())
        assert mailer.run_once(now_ms=accounts.now_ms())
        assert not mailer.run_once(now_ms=accounts.now_ms())
    finally:
        event.remove(engine, "before_cursor_execute", collect)
    assert all("acct_world_email_outbox" in sql for sql in statements)
    assert len(sent) == 2 and {"举报", "申诉"} == {str(m["Subject"])[-2:] for m in sent}
    for message in sent:
        assert message["To"] == settings.feedback_email_to
        assert message["Auto-Submitted"] == "auto-generated"
        for secret in ("合成", "同名", "politics", "涉政", case, root, author.me["player_id"],
                       reporter.me["player_id"], report.text, appeal.text):
            assert secret not in str(message) + message.get_content() + caplog.text


def test_alert_retry_is_delayed_and_uses_same_message_id(
        accounts, engine, monkeypatch, caplog):  # noqa: F811
    now = accounts.now_ms()
    with engine.begin() as db:
        db.execute(text("""INSERT INTO acct_world_email_outbox (mail_id,kind,next_ms)
            VALUES ('synthetic','appeal',:now)"""), {"now": now})
    attempted = []

    def flaky(message):
        attempted.append(message["Message-ID"])
        if len(attempted) == 1:
            raise OSError("synthetic-private-error")

    monkeypatch.setattr(feedback_worker, "smtp_sender", lambda *args: flaky)
    settings = replace(_settings(), **ADMIN, feedback_email_to="owner@example.test")
    mailer = feedback_worker.world_mailer(settings, engine)
    assert mailer.run_once(now_ms=now)
    assert not mailer.run_once(now_ms=now + 59_999)
    assert mailer.run_once(now_ms=now + 60_000)
    assert not mailer.run_once(now_ms=now + 600_000)
    assert len(attempted) == 2 and attempted[0] == attempted[1]
    assert "synthetic-private-error" not in caplog.text
