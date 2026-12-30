"""World forum additions. Existing cases, reports and sealed entries remain readable by 0023."""
from alembic import op

revision = "20261228_0026"
down_revision = "20261228_0025"
branch_labels = None
depends_on = None

STATEMENTS = (
    # Accepting the rules precedes the first nickname. Do not create a public identity as a side effect.
    """CREATE TABLE acct_world_acceptance (
        account_id VARCHAR(36) NOT NULL REFERENCES acct_account(account_id) ON DELETE CASCADE,
        version VARCHAR(48) NOT NULL,
        accepted_ms BIGINT NOT NULL,
        PRIMARY KEY (account_id,version))""",
    """CREATE TABLE acct_world_title (
        entry_id VARCHAR(35) PRIMARY KEY REFERENCES acct_world_entry(entry_id) ON DELETE CASCADE,
        key_id VARCHAR(16) NOT NULL,
        payload_cipher TEXT NOT NULL,
        CHECK (substr(entry_id,1,3)='wo_'))""",
    # Older releases see 'other'. A reporter may choose a different category from the first reporter.
    """CREATE TABLE acct_world_category (
        case_id VARCHAR(35) PRIMARY KEY REFERENCES acct_world_case(case_id) ON DELETE CASCADE,
        category VARCHAR(16) NOT NULL CHECK (category IN ('politics','sexual','illegal')),
        key_id VARCHAR(16) NOT NULL,
        payload_cipher TEXT NOT NULL)""",
    """CREATE TABLE acct_world_report_category (
        case_id VARCHAR(35) NOT NULL,
        player_id VARCHAR(15) NOT NULL,
        category VARCHAR(16) NOT NULL CHECK (category IN ('politics','sexual','illegal')),
        key_id VARCHAR(16) NOT NULL,
        payload_cipher TEXT NOT NULL,
        PRIMARY KEY (case_id,player_id),
        FOREIGN KEY (case_id,player_id) REFERENCES acct_world_report(case_id,player_id) ON DELETE CASCADE)""",
    # A sanction and the right to appeal outlive the post (including deletion of an ancestor).
    # No content, reporter identity or report is copied. Author account purge removes the record.
    """CREATE TABLE acct_world_penalty (
        case_id VARCHAR(35) PRIMARY KEY,
        player_id VARCHAR(15) NOT NULL REFERENCES acct_world_player(player_id) ON DELETE CASCADE,
        entry_id VARCHAR(35) NOT NULL,
        post_id VARCHAR(35) NOT NULL,
        seq BIGINT NOT NULL,
        created_ms BIGINT NOT NULL,
        status VARCHAR(10) NOT NULL CHECK (status IN ('removed','appealing','upheld','restored')),
        reason VARCHAR(16) NOT NULL CHECK (
            reason IN ('spam','abuse','privacy','other','politics','sexual','illegal')),
        penalty VARCHAR(16) NOT NULL CHECK (penalty IN ('warn','mute_7d','mute_30d','mute_forever')),
        violation_count INTEGER NOT NULL CHECK (violation_count>0),
        until_ms BIGINT,
        lifted_ms BIGINT,
        key_id VARCHAR(16) NOT NULL,
        payload_cipher TEXT NOT NULL,
        CHECK ((penalty IN ('mute_7d','mute_30d')) = (until_ms IS NOT NULL)))""",
    "CREATE INDEX acct_world_sanctions ON acct_world_penalty (player_id,status,seq)",
    "CREATE INDEX acct_world_appeals ON acct_world_penalty (status,seq)",
    # An opaque delivery ID and event type only. Delivery consumes the reference.
    """CREATE TABLE acct_world_email_outbox (
        mail_id VARCHAR(32) PRIMARY KEY,
        kind VARCHAR(6) NOT NULL CHECK (kind IN ('report','appeal')),
        attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts>=0),
        next_ms BIGINT NOT NULL)""",
    "CREATE INDEX acct_world_due_mail ON acct_world_email_outbox (next_ms,mail_id)",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)
    if op.get_context().dialect.name == "postgresql":
        op.execute("GRANT SELECT, DELETE, UPDATE (attempts, next_ms) ON acct_world_email_outbox "
                   "TO project_snow_feedback_mailer")


def downgrade():
    raise RuntimeError("Roll back the application with posting disabled and keep forum decisions intact.")
