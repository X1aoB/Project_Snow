"""Deliver sign-in codes from the sealed queue. Runs beside the API, never inside a request."""
from __future__ import annotations

import json
import smtplib
import ssl
from collections.abc import Callable
from email.headerregistry import Address
from email.message import EmailMessage

from sqlalchemy import text

from .store import AccountStore

RETRY_MS = (5_000, 20_000, 60_000)


ACTS = {"link": "绑定邮箱", "register": "注册", "sign_in": "登录"}


def compose(sender: str, payload: dict) -> EmailMessage:
    message = EmailMessage()
    # A bare address gets the site's name in front, so the code does not arrive from a mailbox with no name.
    message["From"] = sender if "<" in sender else Address("小吉终端", addr_spec=sender)
    message["To"], message["Subject"] = payload["to"], "小吉终端的验证码"
    message["Auto-Submitted"] = "auto-generated"  # RFC 3834: no out-of-office replies to a code
    message.set_content(f"你的{ACTS.get(payload['purpose'], '登录')}验证码是 {payload['code']}，10 分钟内有效。\n\n"
                        "如果不是你在操作，不用理会这封邮件。小吉终端不会向你索要验证码。\n")
    return message


def smtp_sender(host: str, port: int, username: str, password: str) -> Callable[[EmailMessage], None]:
    def send(message: EmailMessage) -> None:
        with smtplib.SMTP_SSL(host, port, timeout=15, context=ssl.create_default_context()) as server:
            server.login(username, password)
            server.send_message(message)
    return send


class CodeMailer:
    def __init__(self, accounts: AccountStore, sender_address: str, send: Callable[[EmailMessage], None]):
        self.accounts, self.address, self.send = accounts, sender_address, send

    def _update(self, sql: str, **params) -> None:
        with self.accounts.engine.begin() as db:
            db.execute(text(sql), params)

    def run_once(self) -> bool:
        """Deliver one code. Claiming moves its next attempt forward first, so two workers do not send twice."""
        now = self.accounts.now_ms()
        with self.accounts.engine.begin() as db:
            skip = " FOR UPDATE SKIP LOCKED" if db.dialect.name == "postgresql" else ""
            row = db.execute(text(
                "UPDATE acct_mail SET attempts=attempts+1,next_ms=:later WHERE mail_id=(SELECT mail_id FROM acct_mail "
                "WHERE next_ms<=:now AND expires_ms>:now AND attempts<:limit ORDER BY next_ms LIMIT 1" + skip + ") RETURNING *"),
                {"now": now, "later": now + 120_000, "limit": len(RETRY_MS) + 1}).mappings().first()
        if row is None:
            return False
        payload = json.loads(self.accounts.keys.open("mail", row["mail_id"], row["key_id"], row["payload_cipher"]))
        try:
            self.send(compose(self.address, payload))
        except (OSError, smtplib.SMTPException):
            if row["attempts"] <= len(RETRY_MS):
                self._update("UPDATE acct_mail SET next_ms=:next WHERE mail_id=:id",
                             next=now + RETRY_MS[row["attempts"] - 1], id=row["mail_id"])
            return True
        self._update("DELETE FROM acct_mail WHERE mail_id=:id", id=row["mail_id"])
        return True
