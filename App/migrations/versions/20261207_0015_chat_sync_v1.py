"""Expand-only index for optional account sync. Chat text is never in these tables.

Records travel in sealed blocks kept in an object store; PostgreSQL holds their order, size and digest.
``sync_space`` does not cascade from ``acct_account``: an account can only be deleted after its stored
objects have been handed to the sweeper.
"""
from alembic import op

revision = "20261207_0015"
down_revision = "20261207_0014"
branch_labels = None
depends_on = None

# Shared with SQLite unit tests and the local preview, like the prepaid voice ledger.
STATEMENTS = (
    # pending: registered before the upload. live: a block uses it. garbage: waiting to be deleted.
    """CREATE TABLE sync_object (
        object_key VARCHAR(40) PRIMARY KEY,
        state VARCHAR(8) NOT NULL CHECK (state IN ('pending','live','garbage')),
        byte_size INTEGER NOT NULL CHECK (byte_size > 0),
        updated_ms BIGINT NOT NULL)""",
    "CREATE INDEX sync_object_state_idx ON sync_object (state, updated_ms)",
    # timeline changes when older cursors can no longer be trusted (sync switched off and on, or a restore).
    """CREATE TABLE sync_space (
        account_id VARCHAR(36) PRIMARY KEY REFERENCES acct_account(account_id),
        mode VARCHAR(8) NOT NULL CHECK (mode IN ('server','e2e')),
        timeline VARCHAR(16) NOT NULL,
        key_cipher VARCHAR(400) NOT NULL,
        key_id VARCHAR(16) NOT NULL,
        head_seq BIGINT NOT NULL DEFAULT 0 CHECK (head_seq >= 0),
        used_bytes BIGINT NOT NULL DEFAULT 0 CHECK (used_bytes >= 0),
        quota_bytes BIGINT NOT NULL CHECK (quota_bytes > 0),
        created_ms BIGINT NOT NULL,
        updated_ms BIGINT NOT NULL)""",
    # One stream per character, per group, and one for shared settings. Clearing a history starts a new epoch.
    """CREATE TABLE sync_stream (
        account_id VARCHAR(36) NOT NULL REFERENCES sync_space(account_id),
        stream_id VARCHAR(64) NOT NULL,
        epoch INTEGER NOT NULL DEFAULT 0 CHECK (epoch >= 0),
        cleared_seq BIGINT NOT NULL DEFAULT 0,
        cleared_ms BIGINT,
        deleted_ms BIGINT NOT NULL DEFAULT 0,
        stale_seq BIGINT NOT NULL DEFAULT 0,
        PRIMARY KEY (account_id, stream_id))""",
    "CREATE INDEX sync_stream_stale_idx ON sync_stream (stale_seq)",
    """CREATE TABLE sync_block (
        account_id VARCHAR(36) NOT NULL,
        seq BIGINT NOT NULL CHECK (seq > 0),
        block_id VARCHAR(36) NOT NULL,
        fingerprint VARCHAR(64) NOT NULL,
        stream_id VARCHAR(64) NOT NULL,
        origin VARCHAR(36) NOT NULL,
        object_key VARCHAR(40) NOT NULL UNIQUE REFERENCES sync_object(object_key),
        byte_size INTEGER NOT NULL CHECK (byte_size > 0),
        record_count INTEGER NOT NULL CHECK (record_count > 0),
        content_sha256 VARCHAR(64) NOT NULL,
        created_ms BIGINT NOT NULL,
        PRIMARY KEY (account_id, seq),
        UNIQUE (account_id, block_id),
        FOREIGN KEY (account_id, stream_id) REFERENCES sync_stream(account_id, stream_id))""",
    "CREATE INDEX sync_block_stream_idx ON sync_block (account_id, stream_id, seq)",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    # A binary rollback keeps synced history; dropping it is a separate, approved contract release.
    pass
