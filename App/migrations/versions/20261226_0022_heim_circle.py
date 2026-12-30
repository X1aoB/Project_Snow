"""Account-private feed. No reference to a player directory, chat or public feed.

The post is the root of its own tree. Both links include the owner, and
replies must stay inside the same tree. Deleting an entry removes its
descendants and notifications. Receipts outlive content to prevent a replay
from publishing it again or making another paid call.
"""
from alembic import op

revision = "20261226_0022"
down_revision = "20261226_0021"
branch_labels = None
depends_on = None

STATEMENTS = (
    """CREATE TABLE acct_heim_cursor (
        account_id VARCHAR(36) PRIMARY KEY REFERENCES acct_account(account_id) ON DELETE CASCADE,
        seq BIGINT NOT NULL CHECK (seq > 0))""",
    """CREATE TABLE acct_heim_entry (
        account_id VARCHAR(36) NOT NULL REFERENCES acct_account(account_id) ON DELETE CASCADE,
        entry_id VARCHAR(36) NOT NULL,
        post_id VARCHAR(36) NOT NULL,
        reply_to VARCHAR(36),
        seq BIGINT NOT NULL,
        created_ms BIGINT NOT NULL,
        key_id VARCHAR(16) NOT NULL,
        payload_cipher TEXT NOT NULL,
        PRIMARY KEY (account_id, entry_id),
        UNIQUE (account_id, post_id, entry_id),
        CHECK (reply_to IS NULL OR (entry_id <> post_id AND reply_to <> entry_id AND reply_to <> post_id)),
        FOREIGN KEY (account_id, post_id) REFERENCES acct_heim_entry(account_id, entry_id) ON DELETE CASCADE,
        FOREIGN KEY (account_id, post_id, reply_to)
            REFERENCES acct_heim_entry(account_id, post_id, entry_id) ON DELETE CASCADE)""",
    "CREATE INDEX acct_heim_feed ON acct_heim_entry (account_id, seq) WHERE entry_id = post_id",
    "CREATE INDEX acct_heim_replies ON acct_heim_entry (account_id, post_id, reply_to)",
    """CREATE TABLE acct_heim_notice (
        account_id VARCHAR(36) NOT NULL,
        notification_id VARCHAR(36) NOT NULL,
        entry_id VARCHAR(36) NOT NULL,
        seq BIGINT NOT NULL,
        created_ms BIGINT NOT NULL,
        read_ms BIGINT,
        key_id VARCHAR(16) NOT NULL,
        payload_cipher TEXT NOT NULL,
        PRIMARY KEY (account_id, notification_id),
        FOREIGN KEY (account_id, entry_id) REFERENCES acct_heim_entry(account_id, entry_id) ON DELETE CASCADE)""",
    "CREATE INDEX acct_heim_inbox ON acct_heim_notice (account_id, seq)",
    "CREATE INDEX acct_heim_unread ON acct_heim_notice (account_id) WHERE read_ms IS NULL",
    "CREATE INDEX acct_heim_target ON acct_heim_notice (account_id, entry_id)",
    """CREATE TABLE acct_heim_request (
        account_id VARCHAR(36) NOT NULL REFERENCES acct_account(account_id) ON DELETE CASCADE,
        request_id VARCHAR(36) NOT NULL,
        operation VARCHAR(10) NOT NULL CHECK (operation IN ('post','comment','generate')),
        started_ms BIGINT NOT NULL,
        status VARCHAR(10) NOT NULL CHECK (status IN ('pending','completed','failed','uncertain')),
        key_id VARCHAR(16) NOT NULL,
        payload_cipher TEXT NOT NULL,
        PRIMARY KEY (account_id, request_id))""",
    "CREATE INDEX acct_heim_budget ON acct_heim_request (account_id, operation, started_ms)",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    raise RuntimeError("Roll back the application, retaining private entries and payment receipts.")
