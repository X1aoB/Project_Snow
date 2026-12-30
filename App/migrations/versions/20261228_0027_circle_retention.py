"""Separate explicit private favorites from reactions and bound rolling feed scans.

Existing ciphertext and the two original entry tables retain their shape. Older
writers may omit the classification. Read and upkeep paths handle those rows.
"""
from alembic import op

revision = "20261228_0027"
down_revision = "20261228_0026"
branch_labels = None
depends_on = None

STATEMENTS = (
    """CREATE TABLE acct_heim_favorite (
        account_id VARCHAR(36) NOT NULL,
        post_id VARCHAR(36) NOT NULL,
        created_ms BIGINT NOT NULL,
        PRIMARY KEY (account_id, post_id),
        FOREIGN KEY (account_id, post_id) REFERENCES acct_heim_entry(account_id, entry_id) """
    "ON DELETE CASCADE)",
    """CREATE TABLE acct_heim_player_post (
        account_id VARCHAR(36) NOT NULL,
        post_id VARCHAR(36) NOT NULL,
        player SMALLINT NOT NULL DEFAULT 1 CHECK (player IN (0,1)),
        PRIMARY KEY (account_id, post_id),
        FOREIGN KEY (account_id, post_id) REFERENCES acct_heim_entry(account_id, entry_id) """
    "ON DELETE CASCADE)",
    "CREATE INDEX acct_heim_expiry ON acct_heim_entry (created_ms,account_id,entry_id) "
    "WHERE entry_id=post_id",
    "CREATE INDEX acct_world_expiry ON acct_world_entry (created_ms,entry_id) WHERE entry_id=post_id",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    raise RuntimeError("Roll back the app while retaining favorites, classifications and existing receipts.")
