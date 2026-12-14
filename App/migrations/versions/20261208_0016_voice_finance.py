"""Expand-only: voice credit belongs to an account, refunds wait for finance, and each day is closed once.

Money rows never reference a person. Deleting an account removes the link and leaves the books complete.
"""
from alembic import op

revision = "20261208_0016"
down_revision = "20261207_0015"
branch_labels = None
depends_on = None

STATEMENTS = (
    # Not a cascading child: an account cannot go while its wallet has not been settled and unlinked first.
    """CREATE TABLE vp_account_wallet (
        account_id VARCHAR(36) PRIMARY KEY REFERENCES acct_account(account_id),
        wallet VARCHAR(64) NOT NULL UNIQUE REFERENCES vp_wallet(wallet))""",
    # The amount leaves the spendable balance when it is asked for, and comes back if it is declined.
    """CREATE TABLE vp_refund_request (
        request_id VARCHAR(80) PRIMARY KEY,
        wallet VARCHAR(64) NOT NULL REFERENCES vp_wallet(wallet),
        order_id VARCHAR(80) NOT NULL REFERENCES vp_order(order_id),
        amount_micro BIGINT NOT NULL CHECK (amount_micro > 0),
        status VARCHAR(10) NOT NULL CHECK (status IN ('requested','done','declined')),
        created VARCHAR(32) NOT NULL,
        decided VARCHAR(32),
        operator VARCHAR(40),
        note VARCHAR(400) NOT NULL DEFAULT '',
        channel_reference VARCHAR(120),
        CHECK ((status = 'requested') = (decided IS NULL)))""",
    "CREATE INDEX vp_refund_request_open_idx ON vp_refund_request (status, created)",
    "CREATE INDEX vp_refund_request_order_idx ON vp_refund_request (order_id)",
    # Totals of one finished Hong Kong day. Each row carries the previous row's digest, so a later edit shows.
    """CREATE TABLE vp_day_close (
        day VARCHAR(10) PRIMARY KEY,
        totals TEXT NOT NULL,
        previous_digest VARCHAR(64) NOT NULL,
        digest VARCHAR(64) NOT NULL UNIQUE,
        closed VARCHAR(32) NOT NULL)""",
    # Money the owner moved outside the site, written down so the books can be compared with real balances.
    # A mistake is corrected by another row with the opposite sign.
    """CREATE TABLE vp_transfer (
        transfer_id VARCHAR(36) PRIMARY KEY,
        kind VARCHAR(8) NOT NULL CHECK (kind IN ('payout','float','provider')),
        amount_micro BIGINT NOT NULL CHECK (amount_micro <> 0),
        day VARCHAR(10) NOT NULL,
        reference VARCHAR(120) NOT NULL,
        note VARCHAR(400) NOT NULL,
        operator VARCHAR(40) NOT NULL,
        created VARCHAR(32) NOT NULL)""",
)

# Receipts and closed days are only ever added.
APPEND_ONLY = ("vp_history", "vp_payment_event", "vp_refund", "vp_day_close", "vp_transfer")


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)
    # PostgreSQL itself refuses to change or remove a receipt, whatever query asks for it.
    op.execute("CREATE FUNCTION vp_append_only() RETURNS trigger LANGUAGE plpgsql AS "
               "$$ BEGIN RAISE EXCEPTION 'receipts are append only'; END $$")
    for table in APPEND_ONLY:
        op.execute(f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON {table} "
                   "FOR EACH STATEMENT EXECUTE FUNCTION vp_append_only()")


def downgrade():
    # Receipts outlive a binary rollback.
    pass
