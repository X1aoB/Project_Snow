"""Sparse per-account group speaking preferences. No titles, members or messages.

The previous release ignores this table. Account deletion removes its rows.
"""
from alembic import op

revision = "20261216_0020"
down_revision = "20261216_0019"
branch_labels = None
depends_on = None

STATEMENTS = (
    """CREATE TABLE acct_group_speech (
        account_id VARCHAR(36) NOT NULL REFERENCES acct_account(account_id) ON DELETE CASCADE,
        room VARCHAR(36) NOT NULL,
        enabled BOOLEAN NOT NULL,
        muted BOOLEAN NOT NULL,
        minutes INTEGER NOT NULL CHECK (minutes IN (0,120,240,360,720)),
        revision BIGINT NOT NULL,
        changed_ms BIGINT NOT NULL,
        PRIMARY KEY (account_id,room))""",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    raise RuntimeError("Roll back the application, retaining group preferences.")
