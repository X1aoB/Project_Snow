"""Opt-in server letters, encrypted inbox, and separately registered Apple devices.

A 2.0 binary has no rows to upgrade and can still delete sessions and replace
lines. In particular, never reference the mutable acct_line.line_id as an FK.
"""
from alembic import op

revision = "20261226_0021"
down_revision = "20261216_0020"
branch_labels = None
depends_on = None

STATEMENTS = (
    """CREATE TABLE acct_letter_grant (
        account_id VARCHAR(36) PRIMARY KEY REFERENCES acct_line(account_id) ON DELETE CASCADE,
        session_id VARCHAR(36) NOT NULL REFERENCES acct_session(session_id) ON DELETE CASCADE,
        grant_id VARCHAR(36) NOT NULL UNIQUE,
        binding VARCHAR(64) NOT NULL,
        notice_version VARCHAR(40) NOT NULL,
        zone VARCHAR(80) NOT NULL,
        quiet VARCHAR(11) NOT NULL,
        issued_ms BIGINT NOT NULL,
        expires_ms BIGINT NOT NULL,
        next_ms BIGINT NOT NULL)""",
    "CREATE INDEX acct_letter_due_idx ON acct_letter_grant (next_ms, account_id)",
    "CREATE INDEX acct_letter_session_idx ON acct_letter_grant (session_id)",
    """CREATE TABLE acct_letter_cursor (
        account_id VARCHAR(36) PRIMARY KEY REFERENCES acct_account(account_id) ON DELETE CASCADE,
        seq BIGINT NOT NULL CHECK (seq > 0))""",
    """CREATE TABLE acct_letter_inbox (
        event_id VARCHAR(36) PRIMARY KEY,
        account_id VARCHAR(36) NOT NULL REFERENCES acct_account(account_id) ON DELETE CASCADE,
        seq BIGINT NOT NULL,
        room_hash VARCHAR(64) NOT NULL,
        request_id VARCHAR(36) NOT NULL UNIQUE,
        key_id VARCHAR(16) NOT NULL,
        payload_cipher TEXT NOT NULL,
        expires_ms BIGINT NOT NULL,
        UNIQUE (account_id, seq))""",
    "CREATE INDEX acct_letter_inbox_expiry_idx ON acct_letter_inbox (expires_ms)",
    "CREATE INDEX acct_letter_inbox_room_idx ON acct_letter_inbox (account_id, room_hash, seq)",
    """CREATE TABLE acct_apns_device (
        registration_id VARCHAR(36) PRIMARY KEY,
        account_id VARCHAR(36) NOT NULL REFERENCES acct_account(account_id) ON DELETE CASCADE,
        session_id VARCHAR(36) NOT NULL REFERENCES acct_session(session_id) ON DELETE CASCADE,
        installation_hash VARCHAR(64) NOT NULL UNIQUE,
        token_hash VARCHAR(64) NOT NULL UNIQUE,
        environment VARCHAR(10) NOT NULL CHECK (environment IN ('sandbox', 'production')),
        key_id VARCHAR(16) NOT NULL,
        token_cipher TEXT NOT NULL)""",
    "CREATE INDEX acct_apns_account_idx ON acct_apns_device (account_id)",
    "CREATE INDEX acct_apns_session_idx ON acct_apns_device (session_id)",
    """CREATE TABLE acct_apns_dispatch (
        event_id VARCHAR(36) NOT NULL REFERENCES acct_letter_inbox(event_id) ON DELETE CASCADE,
        registration_id VARCHAR(36) NOT NULL REFERENCES acct_apns_device(registration_id) ON DELETE CASCADE,
        grant_id VARCHAR(36) NOT NULL REFERENCES acct_letter_grant(grant_id) ON DELETE CASCADE,
        expires_ms BIGINT NOT NULL,
        PRIMARY KEY (event_id, registration_id))""",
    "CREATE INDEX acct_apns_dispatch_expiry_idx ON acct_apns_dispatch (expires_ms)",
    "CREATE INDEX acct_apns_registration_idx ON acct_apns_dispatch (registration_id)",
    "CREATE INDEX acct_apns_grant_idx ON acct_apns_dispatch (grant_id)",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    raise RuntimeError("Roll back the application, retaining encrypted inboxes and delivery state.")
