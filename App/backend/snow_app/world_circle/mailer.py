"""Content-free administrative alerts. The mail role cannot read any case or entry."""
from __future__ import annotations

import smtplib
import time
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import format_datetime

from sqlalchemy import text


class WorldMailer:
    def __init__(self, engine, sender, recipient, send):
        self.engine, self.sender, self.recipient, self.send = engine, sender, recipient, send

    def _compose(self, row):
        kind = {"report": "举报", "appeal": "申诉"}[row["kind"]]
        message = EmailMessage()
        message["From"], message["To"] = self.sender, self.recipient
        message["Subject"] = f"小吉终端 · 世界圈有新{kind}"
        message["Date"] = format_datetime(datetime.now(UTC))
        message["Auto-Submitted"] = "auto-generated"
        # The same opaque delivery reference is used if a mail worker loses its lease.
        message["Message-ID"] = f"<{row['mail_id']}@world.project-snow.invalid>"
        message.set_content(f"世界圈收到一条新的{kind}。请进入小吉终端私有管理端，在世界圈审核队列中查看。")
        return message

    def run_once(self, *, now_ms=None):
        now = time.time_ns() // 1_000_000 if now_ms is None else now_ms
        with self.engine.begin() as db:
            lock = " FOR UPDATE SKIP LOCKED" if db.dialect.name == "postgresql" else ""
            row = db.execute(text("""UPDATE acct_world_email_outbox SET attempts=attempts+1, next_ms=:lease
                WHERE mail_id=(SELECT mail_id FROM acct_world_email_outbox WHERE next_ms<=:now
                    ORDER BY next_ms,mail_id LIMIT 1""" + lock + ") RETURNING mail_id,kind,attempts"),
                {"lease": now + 120_000, "now": now}).mappings().first()
        if row is None:
            return False
        params = {"id": row["mail_id"], "attempt": row["attempts"]}
        try:
            self.send(self._compose(row))
        except (OSError, smtplib.SMTPException, ValueError):
            delay = min(3_600_000, 60_000 * 2 ** min(6, row["attempts"] - 1))
            with self.engine.begin() as db:
                db.execute(text("""UPDATE acct_world_email_outbox SET next_ms=:later
                    WHERE mail_id=:id AND attempts=:attempt"""), {**params, "later": now + delay})
        else:
            with self.engine.begin() as db:
                sql = "DELETE FROM acct_world_email_outbox WHERE mail_id=:id AND attempts=:attempt"
                db.execute(text(sql), params)
        return True
