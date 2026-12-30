"""World cases stay in the app, including while the old mailbox still has outstanding rows."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

from sqlalchemy import text

from backend.snow_app import feedback_worker
from backend.snow_app.world_circle import contracts as api
from backend.snow_app.world_circle import moderation
from tests.test_account_mail_worker import ADMIN
from tests.test_accounts_store import accounts, clock, engine  # noqa: F401
from tests.test_public_api import _settings
from tests.test_world_store import decide, players, world_terms  # noqa: F401


def test_no_mail_queued_for_reports_or_appeals_even_on_legacy_repeat(accounts, engine):  # noqa: F811
    author, reporter, _ = players(accounts)
    root = author.post("合成的秘密原文")
    report = api.Report(post_id=root, reason="politics", text="合成举报说明")
    case = reporter(moderation.report, report)["case_id"]
    assert reporter(moderation.report, report)["case_id"] == case
    decide(accounts, case, "mute_7d")
    appeal = api.Appeal(case_id=case, text="合成申诉理由")
    assert author(moderation.appeal, appeal) == author(moderation.appeal, appeal)
    with engine.connect() as db:
        assert not db.execute(text("SELECT 1 FROM acct_world_email_outbox")).first()
        assert db.execute(text("SELECT status FROM acct_world_case")).scalar_one() == "appealing"


def test_feedback_worker_leaves_old_alerts_untouched(engine, monkeypatch):  # noqa: F811
    with engine.begin() as db:
        db.execute(text("""INSERT INTO acct_world_email_outbox (mail_id,kind,next_ms)
            VALUES ('old','report',1)"""))
    settings = replace(_settings(), **ADMIN, feedback_email_to="owner@example.test")
    stop = Mock()
    stop.is_set.side_effect = [False, True]
    feedback = Mock()
    smtp = Mock()
    monkeypatch.setattr(feedback_worker, "PublicSettings", SimpleNamespace(from_environment=lambda: settings))
    monkeypatch.setattr(feedback_worker, "PublicStore", lambda *_: SimpleNamespace(engine=engine))
    monkeypatch.setattr(feedback_worker, "FeedbackMailer", lambda *args: feedback)
    monkeypatch.setattr(feedback_worker, "code_mailer", lambda *args: None)
    monkeypatch.setattr(feedback_worker, "threading", SimpleNamespace(Event=lambda: stop))
    monkeypatch.setattr(feedback_worker.signal, "signal", lambda *_: None)
    monkeypatch.setattr(feedback_worker, "smtp_sender", smtp)
    feedback_worker.main()
    smtp.assert_not_called()
    feedback.run_once.assert_called_once_with(limit=10)
    with engine.connect() as db:
        assert db.execute(text("SELECT attempts FROM acct_world_email_outbox")).scalar_one() == 0
