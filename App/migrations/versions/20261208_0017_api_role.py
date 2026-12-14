"""A role for the API that reads and writes rows and can do nothing else to the database, and the code queue for the mail worker.

The owner keeps running migrations. The role cannot sign in until the host gives it a password and points the API at it.
"""
from alembic import op

revision = "20261208_0017"
down_revision = "20261208_0016"
branch_labels = None
depends_on = None

ROLE = "project_snow_api"
MAIL_WORKER = "project_snow_feedback_mailer"  # since 0004
ROWS = "SELECT, INSERT, UPDATE, DELETE"
RECEIPTS = ("vp_history", "vp_payment_event", "vp_refund", "vp_day_close", "vp_transfer")


def upgrade():
    # The schema is looked up by the database itself, so this also works when migrations are written out as a script.
    op.execute(f"""DO $$
        DECLARE here text := quote_ident(current_schema());
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{ROLE}') THEN CREATE ROLE {ROLE} NOLOGIN; END IF;
            EXECUTE 'GRANT USAGE ON SCHEMA ' || here || ' TO {ROLE}, {MAIL_WORKER}';
            EXECUTE 'GRANT {ROWS} ON ALL TABLES IN SCHEMA ' || here || ' TO {ROLE}';
            -- Tables of later migrations, which the same owner creates.
            EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA ' || here || ' GRANT {ROWS} ON TABLES TO {ROLE}';
        END $$""")
    # No request, not even an injected one, can change the schema version or make somebody the admin.
    op.execute(f"REVOKE INSERT, UPDATE, DELETE ON alembic_version, acct_admin FROM {ROLE}")
    for table in RECEIPTS:
        op.execute(f"REVOKE UPDATE, DELETE ON {table} FROM {ROLE}")
    # It takes a waiting code, counts the attempt and removes it. It sees nothing else of an account and cannot write a letter.
    op.execute(f"GRANT SELECT, DELETE, UPDATE (attempts, next_ms) ON acct_mail TO {MAIL_WORKER}")


def downgrade():
    # Nothing to take back: an older release signs in as the owner.
    pass
