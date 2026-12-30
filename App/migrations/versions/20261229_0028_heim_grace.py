"""Protect surviving pre-favorite Heim roots until a separately announced cutover."""

from alembic import op

revision = "20261229_0028"
down_revision = "20261228_0027"
branch_labels = None
depends_on = None

# Empty until an operator verifies that the public favorite UI is available.
# Never use migration time, the first request, or a local process clock to start it.
STATEMENTS = (
    """CREATE TABLE acct_heim_grace (
        singleton SMALLINT PRIMARY KEY CHECK (singleton=1),
        started_ms BIGINT NOT NULL CHECK (started_ms>0))""",
    """CREATE TABLE acct_heim_legacy_post (
        account_id VARCHAR(36) NOT NULL,
        post_id VARCHAR(36) NOT NULL,
        PRIMARY KEY (account_id,post_id),
        FOREIGN KEY (account_id,post_id) REFERENCES acct_heim_entry(account_id,entry_id)
        ON DELETE CASCADE)""",
    # The pre-0027 author's identity is encrypted. Snapshot candidates, not
    # favorites. The normal account key is required to distinguish players.
    """INSERT INTO acct_heim_legacy_post (account_id,post_id)
        SELECT e.account_id,e.entry_id FROM acct_heim_entry e
        LEFT JOIN acct_heim_player_post m ON m.account_id=e.account_id AND m.post_id=e.entry_id
        LEFT JOIN acct_heim_favorite f ON f.account_id=e.account_id AND f.post_id=e.entry_id
        WHERE e.entry_id=e.post_id AND f.post_id IS NULL AND (m.player IS NULL OR m.player=0)""",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)
    if op.get_context().dialect.name == "postgresql":
        op.execute("REVOKE INSERT, UPDATE, DELETE ON acct_heim_grace FROM project_snow_api")
        op.execute("REVOKE UPDATE, DELETE ON acct_heim_legacy_post FROM project_snow_api")


def downgrade():
    raise RuntimeError("Retain the original Heim cutover and root markers on application rollback.")
