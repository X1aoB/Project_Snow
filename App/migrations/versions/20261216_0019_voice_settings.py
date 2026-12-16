"""Account-wide voice preference and short-lived duplicate purchase protection.

Expand only. These tables contain no text, sound, cookies, keys or provider IDs.
Older workers ignore both tables. The account foreign keys follow deletion.
"""
from alembic import op

revision = "20261216_0019"
down_revision = "20261213_0018"
branch_labels = None
depends_on = None

STATEMENTS = (
    """CREATE TABLE acct_voice_setting (
        account_id VARCHAR(36) PRIMARY KEY REFERENCES acct_account(account_id) ON DELETE CASCADE,
        automatic BOOLEAN NOT NULL,
        revision BIGINT NOT NULL)""",
    """CREATE TABLE acct_voice_dispatch (
        account_id VARCHAR(36) NOT NULL REFERENCES acct_account(account_id) ON DELETE CASCADE,
        line_hash VARCHAR(64) NOT NULL,
        attempt VARCHAR(36) NOT NULL,
        served BOOLEAN NOT NULL DEFAULT FALSE,
        expires_ms BIGINT NOT NULL,
        PRIMARY KEY (account_id,line_hash))""",
    "CREATE INDEX acct_voice_dispatch_expiry_idx ON acct_voice_dispatch (expires_ms)",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    raise RuntimeError("Roll back the application, retaining voice preferences and purchase guards.")
