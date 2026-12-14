"""Synthetic, in-memory SMTP substitutes. Never contact a real mailbox."""
import os
import threading

import pytest
from sqlalchemy import create_engine

from backend.snow_app.accounts.keys import KeyRing
from backend.snow_app.accounts.runtime import create_local_schema
from backend.snow_app.accounts.store import AccountStore
from scripts import local_preview_mail as preview
from tests.test_accounts_store import OLD_KEY


def sample():
    return preview.Mailbox("smtp.example.test", 465, "synthetic", "artificial-secret", "mail@example.test")


def test_preview_sends_mail_only_after_setup_and_only_to_non_test_addresses(tmp_path, monkeypatch):
    path = tmp_path / "sender"
    engine = create_engine("sqlite:///" + (tmp_path / "fixture.sqlite").as_posix())
    create_local_schema(engine)
    accounts = AccountStore(engine, KeyRing(OLD_KEY))
    mail = preview.PreviewMail(accounts, path)
    received, done = [], threading.Event()

    def sender(*_):
        def send(message):
            received.append(message)
            done.set()
        return send

    monkeypatch.setattr("backend.snow_app.accounts.mailer.smtp_sender", sender)
    monkeypatch.setattr(preview, "read_mailbox", lambda _: sample())
    try:
        assert mail.status() == "test"
        assert mail.delivery("admin@local.test") == "unavailable"
        assert mail.delivery("a@example.test") == "test"
        assert mail.delivery("a@example.org") == "unavailable"
        path.touch()
        assert mail.status() == "ready"
        assert mail.delivery("a@example.org") == "smtp"
        proof = accounts.start_code("a@example.org", mail=True)
        assert done.wait(8) and len(received) == 1 and proof.code in received[0].get_content()
        assert mail.delivery("admin@local.test") == "unavailable"
    finally:
        mail.stop()
        engine.dispose()


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI")
def test_preview_mailbox_can_be_changed_without_plaintext_or_restarting(tmp_path):
    pytest.importorskip("win32crypt")
    path = tmp_path / "sender"
    box, previewer = sample(), preview.PreviewMail(None, path)
    preview.save_mailbox(path, box)
    assert preview.read_mailbox(path) == box and previewer.status() == "ready"
    assert box.password.encode() not in path.read_bytes() and box.password not in repr(box)
    path.write_bytes(b"not a protected file")
    assert previewer.status() == "locked" and previewer.delivery("a@example.org") == "unavailable"
    preview.save_mailbox(path, box)
    assert previewer.status() == "ready"
