"""Owner-only world review grant. Existing accounts, login cookies and cases keep their shape."""
from alembic import op

revision = "20261229_0029"
down_revision = "20261229_0028"
branch_labels = None
depends_on = None

# An empty grant table is intentional. Neither migration nor login appoints an operator.
STATEMENTS = (
    """CREATE TABLE acct_world_reviewer (
        seat SMALLINT PRIMARY KEY CHECK (seat=1),
        grant_id VARCHAR(32) NOT NULL UNIQUE,
        account_id VARCHAR(36) NOT NULL REFERENCES acct_account(account_id) ON DELETE CASCADE,
        admin_since_ms BIGINT NOT NULL,
        granted_ms BIGINT NOT NULL)""",
    # At most one current exchange or private review session. Logout and revocation cascade.
    """CREATE TABLE acct_world_review_access (
        grant_id VARCHAR(32) PRIMARY KEY REFERENCES acct_world_reviewer(grant_id) ON DELETE CASCADE,
        session_id VARCHAR(36) NOT NULL REFERENCES acct_session(session_id) ON DELETE CASCADE,
        phase VARCHAR(8) NOT NULL CHECK (phase IN ('pair','review')),
        secret_hash VARCHAR(64) NOT NULL UNIQUE,
        verified_ms BIGINT NOT NULL,
        expires_ms BIGINT NOT NULL CHECK (expires_ms>verified_ms))""",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)
    if op.get_context().dialect.name == "postgresql":
        op.execute("REVOKE INSERT, UPDATE, DELETE ON acct_world_reviewer FROM project_snow_api")


def downgrade():
    raise RuntimeError(
        "Roll back the application with review disabled. Keep the grant and original receipts."
    )
