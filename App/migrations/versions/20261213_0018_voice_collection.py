"""Optional encrypted voice credential and per-account selection, independent of the chat line."""
from alembic import op

revision = "20261213_0018"
down_revision = "20261208_0017"
branch_labels = None
depends_on = None

STATEMENTS = (
    """CREATE TABLE acct_voice (
        account_id VARCHAR(36) PRIMARY KEY REFERENCES acct_account(account_id) ON DELETE CASCADE,
        voice_line_id VARCHAR(36) NOT NULL UNIQUE,
        linked_line VARCHAR(36) NOT NULL DEFAULT '',
        data_cipher TEXT NOT NULL,
        key_id VARCHAR(16) NOT NULL,
        revision BIGINT NOT NULL,
        expires_ms BIGINT NOT NULL)""",
    "CREATE INDEX acct_voice_expiry_idx ON acct_voice (expires_ms)",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    # Old workers leave this optional table alone. Preserve unexpired choices on rollback.
    raise RuntimeError("Roll back application code only; retain encrypted voice selections until expiry.")
