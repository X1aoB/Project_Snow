"""Additive Heim automation. The original request table remains the cost ledger.

Only unclaimed work sits in the schedule. Deleting a target cancels pending
work, but never deletes a previous charge. Older applications can still purge
the account and settle their own requests.
"""
from alembic import op

revision = "20261228_0025"
down_revision = "20261226_0024"
branch_labels = None
depends_on = None

STATEMENTS = (
    """CREATE TABLE acct_heim_auto (
        account_id VARCHAR(36) PRIMARY KEY REFERENCES acct_account(account_id) ON DELETE CASCADE,
        grant_id VARCHAR(36) NOT NULL UNIQUE,
        invalidated INTEGER NOT NULL DEFAULT 0 CHECK (invalidated IN (0,1)),
        next_ms BIGINT,
        key_id VARCHAR(16) NOT NULL,
        payload_cipher TEXT NOT NULL)""",
    "CREATE INDEX acct_heim_worker ON acct_heim_auto (next_ms,account_id) WHERE next_ms IS NOT NULL",
    """CREATE TABLE acct_heim_schedule (
        account_id VARCHAR(36) NOT NULL REFERENCES acct_heim_auto(account_id) ON DELETE CASCADE,
        task_id VARCHAR(36) NOT NULL,
        post_id VARCHAR(36),
        target_id VARCHAR(36),
        priority INTEGER NOT NULL CHECK (priority BETWEEN 0 AND 2),
        due_ms BIGINT NOT NULL,
        key_id VARCHAR(16) NOT NULL,
        payload_cipher TEXT NOT NULL,
        PRIMARY KEY (account_id, task_id),
        CHECK ((post_id IS NULL AND target_id IS NULL AND priority=1) OR
               (post_id IS NOT NULL AND target_id IS NOT NULL AND priority<>1)),
        FOREIGN KEY (account_id,post_id,target_id)
            REFERENCES acct_heim_entry(account_id,post_id,entry_id) ON DELETE CASCADE)""",
    "CREATE INDEX acct_heim_due ON acct_heim_schedule (account_id,due_ms,priority)",
    "CREATE INDEX acct_heim_origin ON acct_heim_schedule (account_id,post_id,target_id)",
    """CREATE TABLE acct_heim_auto_call (
        account_id VARCHAR(36) NOT NULL,
        request_id VARCHAR(36) NOT NULL,
        seq BIGINT NOT NULL,
        player INTEGER NOT NULL CHECK (player IN (0,1)),
        PRIMARY KEY (account_id,request_id),
        FOREIGN KEY (account_id,request_id)
            REFERENCES acct_heim_request(account_id,request_id) ON DELETE CASCADE)""",
    "CREATE INDEX acct_heim_calls ON acct_heim_auto_call (account_id,seq)",
    """CREATE TABLE acct_heim_auto_post (
        account_id VARCHAR(36) NOT NULL,
        post_id VARCHAR(36) NOT NULL,
        touched INTEGER NOT NULL DEFAULT 0 CHECK (touched IN (0,1)),
        PRIMARY KEY (account_id,post_id),
        FOREIGN KEY (account_id,post_id)
            REFERENCES acct_heim_entry(account_id,entry_id) ON DELETE CASCADE)""",
    """CREATE TABLE acct_heim_page (
        account_id VARCHAR(36) NOT NULL REFERENCES acct_account(account_id) ON DELETE CASCADE,
        seq BIGINT NOT NULL,
        created_ms BIGINT NOT NULL,
        expires_ms BIGINT NOT NULL,
        PRIMARY KEY (account_id,seq))""",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    raise RuntimeError("Roll back the application while retaining the private schedule and payment receipts.")
