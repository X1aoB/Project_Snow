"""Append-only history for the owner-controlled emergency world switch."""
from alembic import op

revision = "20261230_0030"
down_revision = "20261229_0029"
branch_labels = None
depends_on = None

# Empty means normal publishing. No actor names, session data or post contents.
STATEMENTS = (
    """CREATE TABLE acct_world_mode (
        revision BIGINT PRIMARY KEY CHECK (revision>0),
        read_only SMALLINT NOT NULL CHECK (read_only IN (0,1)),
        changed_ms BIGINT NOT NULL,
        operator VARCHAR(24) NOT NULL)""",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)
    if op.get_context().dialect.name == "postgresql":
        op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON acct_world_mode FROM project_snow_api")


def downgrade():
    raise RuntimeError("Disable the square before rolling back to code without the switch. Keep audit rows.")
