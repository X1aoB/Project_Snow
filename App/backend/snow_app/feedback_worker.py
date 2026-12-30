"""The only process that sends feedback, world moderation notices, and sealed sign-in codes.

Its database role sees only the mail queues and feedback text, never cases, accounts or conversations.
"""

from __future__ import annotations

import logging
import signal
import threading

from sqlalchemy.exc import SQLAlchemyError

from .accounts.keys import KeyRing, KeyRingError
from .accounts.mailer import CodeMailer, smtp_sender
from .accounts.store import AccountStore
from .config import PublicSettings
from .feedback_mailer import FeedbackMailer
from .public_store import PublicStore, PublicStoreUnavailable
from .world_circle.mailer import WorldMailer

LOGGER = logging.getLogger("snow.mail")


def code_mailbox(settings: PublicSettings) -> tuple[tuple[str, int, str, str], str] | None:
    """The mailbox sign-in codes leave from, and the sender they show.

    Without a mailbox of their own, codes go out
    through the one that already sends feedback notices. A mailbox of their own that is only partly set sends
    nothing, rather than quietly falling back.
    """
    own = (settings.account_smtp_host, settings.account_smtp_port,
           settings.account_smtp_username, settings.account_smtp_password)
    if any((settings.account_smtp_host, settings.account_smtp_username, settings.account_smtp_password)):
        return (own, settings.account_email_from) if all(own) and settings.account_email_from else None
    admin = (settings.feedback_smtp_host, settings.feedback_smtp_port,
             settings.feedback_smtp_username, settings.feedback_smtp_password)
    sender = settings.account_email_from or settings.feedback_email_from
    return (admin, sender) if all(admin) and sender else None


def code_mailer(settings: PublicSettings, engine) -> CodeMailer | None:
    found = code_mailbox(settings) if settings.account_keys else None
    if found is None:
        return None
    mailbox, sender = found
    return CodeMailer(AccountStore(engine, KeyRing(settings.account_keys)), sender, smtp_sender(*mailbox))


def world_mailer(settings: PublicSettings, engine) -> WorldMailer | None:
    # The dedicated mail service has only the feedback mailbox settings. The API
    # enqueues an event only on a new report or appeal while the forum is enabled.
    mailbox = (settings.feedback_smtp_host, settings.feedback_smtp_port,
               settings.feedback_smtp_username, settings.feedback_smtp_password)
    if engine is None or not (all(mailbox) and settings.feedback_email_from and settings.feedback_email_to):
        return None
    return WorldMailer(engine, settings.feedback_email_from, settings.feedback_email_to,
                       smtp_sender(*mailbox))


def deliver_codes(mailer: CodeMailer, stopped: threading.Event) -> None:
    """Somebody is looking at the sign-in page and waiting, so this looks every second."""
    while not stopped.is_set():
        try:
            if mailer.run_once():
                continue
        except (SQLAlchemyError, KeyRingError) as error:
            LOGGER.warning("account_mail_%s", type(error).__name__)  # never the address, never the code
        stopped.wait(1)


def main() -> None:
    settings = PublicSettings.from_environment()
    store = PublicStore(settings.database_url)
    mailer, codes = FeedbackMailer(settings, store), code_mailer(settings, store.engine)
    world = world_mailer(settings, store.engine)
    stopped = threading.Event()

    def stop(_signum: int, _frame: object) -> None:
        stopped.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    # Which mailbox, never its address: whoever reads the log can tell whether codes go out at all.
    LOGGER.info("sign-in codes: %s",
                "off" if codes is None else "own mailbox" if settings.account_smtp_host else "admin mailbox")
    if codes:
        threading.Thread(target=deliver_codes, args=(codes, stopped),
                         name="sign-in-codes", daemon=True).start()
    while not stopped.is_set():
        try:
            mailer.run_once(limit=10)
        except PublicStoreUnavailable:
            pass
        if world:
            try:
                for _ in range(10):
                    if stopped.is_set() or not world.run_once():
                        break
            except SQLAlchemyError:
                LOGGER.warning("world_mail_queue_unavailable")
        stopped.wait(30)


if __name__ == "__main__":
    main()
