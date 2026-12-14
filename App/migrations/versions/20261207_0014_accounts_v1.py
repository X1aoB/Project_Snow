"""Expand-only optional accounts: ways to sign in, sessions, consents, and the model key a visitor asked us to keep.

Anonymous use keeps working without any of these rows. Times are UTC epoch milliseconds. Values that
identify a person are stored as a keyed digest for lookup plus a sealed copy; nothing here is a bearer
secret in clear.
"""
from alembic import op

revision = "20261207_0014"
down_revision = "20261205_0013"
branch_labels = None
depends_on = None

# Shared with SQLite unit tests and the local preview, like the prepaid voice ledger.
STATEMENTS = (
    """CREATE TABLE acct_account (
        account_id VARCHAR(36) PRIMARY KEY,
        subject_hash VARCHAR(64) NOT NULL UNIQUE,
        subject_cipher VARCHAR(160) NOT NULL,
        key_id VARCHAR(16) NOT NULL,
        status VARCHAR(8) NOT NULL CHECK (status IN ('active','closing')),
        created_ms BIGINT NOT NULL,
        purge_after_ms BIGINT,
        CHECK ((status = 'closing') = (purge_after_ms IS NOT NULL)))""",
    "CREATE INDEX acct_account_purge_idx ON acct_account (purge_after_ms)",
    """CREATE TABLE acct_identity (
        kind VARCHAR(8) NOT NULL CHECK (kind IN ('email','username')),
        lookup_hash VARCHAR(64) NOT NULL,
        account_id VARCHAR(36) NOT NULL REFERENCES acct_account(account_id) ON DELETE CASCADE,
        value_cipher VARCHAR(600) NOT NULL,
        key_id VARCHAR(16) NOT NULL,
        created_ms BIGINT NOT NULL,
        PRIMARY KEY (kind, lookup_hash),
        UNIQUE (account_id, kind))""",
    """CREATE TABLE acct_password (
        account_id VARCHAR(36) PRIMARY KEY REFERENCES acct_account(account_id) ON DELETE CASCADE,
        password_hash VARCHAR(160) NOT NULL,
        updated_ms BIGINT NOT NULL)""",
    """CREATE TABLE acct_passkey (
        credential_hash VARCHAR(64) PRIMARY KEY,
        account_id VARCHAR(36) NOT NULL REFERENCES acct_account(account_id) ON DELETE CASCADE,
        credential_id VARCHAR(1400) NOT NULL,
        public_key VARCHAR(1400) NOT NULL,
        sign_count BIGINT NOT NULL CHECK (sign_count >= 0),
        label VARCHAR(60) NOT NULL,
        created_ms BIGINT NOT NULL,
        last_used_ms BIGINT)""",
    "CREATE INDEX acct_passkey_account_idx ON acct_passkey (account_id)",
    """CREATE TABLE acct_recovery_code (
        code_hash VARCHAR(64) PRIMARY KEY,
        account_id VARCHAR(36) NOT NULL REFERENCES acct_account(account_id) ON DELETE CASCADE,
        created_ms BIGINT NOT NULL,
        used_ms BIGINT)""",
    "CREATE INDEX acct_recovery_code_account_idx ON acct_recovery_code (account_id)",
    """CREATE TABLE acct_session (
        session_id VARCHAR(36) PRIMARY KEY,
        token_hash VARCHAR(64) NOT NULL UNIQUE,
        account_id VARCHAR(36) NOT NULL REFERENCES acct_account(account_id) ON DELETE CASCADE,
        platform VARCHAR(8) NOT NULL CHECK (platform IN ('web','android','desktop')),
        label VARCHAR(60) NOT NULL,
        created_ms BIGINT NOT NULL,
        confirmed_ms BIGINT NOT NULL,
        last_used_ms BIGINT NOT NULL,
        expires_ms BIGINT NOT NULL)""",
    "CREATE INDEX acct_session_account_idx ON acct_session (account_id)",
    "CREATE INDEX acct_session_expiry_idx ON acct_session (expires_ms)",
    """CREATE TABLE acct_challenge (
        challenge_id VARCHAR(36) PRIMARY KEY,
        purpose VARCHAR(8) NOT NULL CHECK (purpose IN ('sign_in','link')),
        target_hash VARCHAR(64) NOT NULL,
        target_cipher VARCHAR(600) NOT NULL,
        key_id VARCHAR(16) NOT NULL,
        code_hash VARCHAR(64) NOT NULL,
        account_id VARCHAR(36) REFERENCES acct_account(account_id) ON DELETE CASCADE,
        attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 5),
        created_ms BIGINT NOT NULL,
        expires_ms BIGINT NOT NULL,
        UNIQUE (purpose, target_hash),
        CHECK ((purpose = 'link') = (account_id IS NOT NULL)))""",
    "CREATE INDEX acct_challenge_expiry_idx ON acct_challenge (expires_ms)",
    # Codes wait here, sealed, for the mail worker. A row lives no longer than its code.
    """CREATE TABLE acct_mail (
        mail_id VARCHAR(36) PRIMARY KEY,
        payload_cipher VARCHAR(900) NOT NULL,
        key_id VARCHAR(16) NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        next_ms BIGINT NOT NULL,
        expires_ms BIGINT NOT NULL)""",
    "CREATE INDEX acct_mail_due_idx ON acct_mail (next_ms)",
    # A passkey challenge is signed, short-lived and recorded here when used, so it answers once.
    """CREATE TABLE acct_used_challenge (
        challenge_hash VARCHAR(64) PRIMARY KEY,
        expires_ms BIGINT NOT NULL)""",
    "CREATE INDEX acct_used_challenge_expiry_idx ON acct_used_challenge (expires_ms)",
    """CREATE TABLE acct_consent (
        account_id VARCHAR(36) NOT NULL REFERENCES acct_account(account_id) ON DELETE CASCADE,
        document VARCHAR(16) NOT NULL CHECK (document IN ('terms','privacy','key_hosting','voice_credit')),
        version VARCHAR(32) NOT NULL,
        accepted_ms BIGINT NOT NULL,
        withdrawn_ms BIGINT,
        PRIMARY KEY (account_id, document, version))""",
    # The model line an account uses. The key is sealed, never returned, and removed when it expires.
    """CREATE TABLE acct_line (
        account_id VARCHAR(36) PRIMARY KEY REFERENCES acct_account(account_id) ON DELETE CASCADE,
        line_id VARCHAR(36) NOT NULL UNIQUE,
        provider VARCHAR(32) NOT NULL,
        model VARCHAR(160) NOT NULL DEFAULT '',
        secret_cipher TEXT NOT NULL,
        key_id VARCHAR(16) NOT NULL,
        retention VARCHAR(8) NOT NULL,
        created_ms BIGINT NOT NULL,
        expires_ms BIGINT NOT NULL)""",
    "CREATE INDEX acct_line_expiry_idx ON acct_line (expires_ms)",
    # One seat: every other account is an ordinary user. The role the API signs in with may only read it.
    """CREATE TABLE acct_admin (
        seat INTEGER PRIMARY KEY CHECK (seat = 1),
        account_id VARCHAR(36) NOT NULL UNIQUE REFERENCES acct_account(account_id),
        since_ms BIGINT NOT NULL)""",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    # A binary rollback keeps accounts; dropping them is a separate, approved contract release.
    pass
