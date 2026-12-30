"""Short-lived, single-use APNs registration permits. No token or device identifier in cleartext."""
from alembic import op

revision = "20261226_0024"
down_revision = "20261226_0023"
branch_labels = None
depends_on = None

STATEMENTS = (
    """CREATE TABLE acct_apns_permit (
        permit_hash VARCHAR(64) PRIMARY KEY,
        account_id VARCHAR(36) NOT NULL REFERENCES acct_account(account_id) ON DELETE CASCADE,
        session_id VARCHAR(36) NOT NULL REFERENCES acct_session(session_id) ON DELETE CASCADE,
        installation_hash VARCHAR(64) NOT NULL,
        proof_hash VARCHAR(64) NOT NULL,
        consent_hash VARCHAR(64) NOT NULL,
        key_id VARCHAR(16) NOT NULL,
        expires_ms BIGINT NOT NULL)""",
    "CREATE INDEX acct_apns_permit_account ON acct_apns_permit (account_id)",
    "CREATE INDEX acct_apns_permit_session ON acct_apns_permit (session_id)",
    "CREATE INDEX acct_apns_permit_install ON acct_apns_permit (installation_hash)",
    "CREATE INDEX acct_apns_permit_proof ON acct_apns_permit (proof_hash)",
    "CREATE INDEX acct_apns_permit_expiry ON acct_apns_permit (expires_ms)",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    raise RuntimeError("Roll back the application and retain the additive APNs permit table.")
