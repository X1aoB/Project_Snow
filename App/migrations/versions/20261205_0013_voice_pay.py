"""Expand-only prepaid voice wallet, fake payment orders and immutable financial events."""
from alembic import op

revision = "20261205_0013"
down_revision = "20261109_0012"
branch_labels = None
depends_on = None

# Shared with the standalone SQLite loopback preview, which has no public application DB.
STATEMENTS = (
    """CREATE TABLE vp_guard (id INTEGER PRIMARY KEY CHECK(id=1), seq BIGINT NOT NULL)""",
    "INSERT INTO vp_guard (id,seq) VALUES (1,0)",
    """CREATE TABLE vp_wallet (
        wallet VARCHAR(64) PRIMARY KEY, code_hash VARCHAR(64) UNIQUE NOT NULL,
        available_micro BIGINT NOT NULL DEFAULT 0 CHECK(available_micro>=0))""",
    """CREATE TABLE vp_order (
        order_id VARCHAR(80) PRIMARY KEY, wallet VARCHAR(64) NOT NULL REFERENCES vp_wallet(wallet),
        amount_micro BIGINT NOT NULL CHECK(amount_micro>0), fee_micro BIGINT NOT NULL CHECK(fee_micro>=0),
        gross_micro BIGINT NOT NULL CHECK(gross_micro>=amount_micro), channel VARCHAR(16) NOT NULL,
        status VARCHAR(10) NOT NULL CHECK(status IN ('pending','paid')),
        created VARCHAR(32) NOT NULL)""",
    """CREATE TABLE vp_refund (
        refund_id VARCHAR(80) PRIMARY KEY, order_id VARCHAR(80) NOT NULL REFERENCES vp_order(order_id),
        amount_micro BIGINT NOT NULL CHECK(amount_micro>0))""",
    """CREATE TABLE vp_payment_event (
        event_hash VARCHAR(64) PRIMARY KEY, order_id VARCHAR(80) NOT NULL REFERENCES vp_order(order_id),
        gross_micro BIGINT NOT NULL)""",
    """CREATE TABLE vp_request (
        wallet VARCHAR(64) NOT NULL REFERENCES vp_wallet(wallet), request_id VARCHAR(80) NOT NULL,
        fingerprint VARCHAR(64) NOT NULL, status VARCHAR(12) NOT NULL
          CHECK(status IN ('held','unknown','settled','failed','cancelled')),
        characters INTEGER NOT NULL CHECK(characters>0), billable_characters INTEGER NOT NULL,
        model VARCHAR(80) NOT NULL, effective_date VARCHAR(10) NOT NULL,
        rate_micro_per_10000 BIGINT NOT NULL, reserved_micro BIGINT NOT NULL CHECK(reserved_micro>0),
        charged_micro BIGINT NOT NULL DEFAULT 0 CHECK(charged_micro>=0 AND charged_micro<=reserved_micro),
        provider_micro BIGINT NOT NULL DEFAULT 0 CHECK(provider_micro>=0),
        created VARCHAR(32) NOT NULL, booked_month VARCHAR(7), evidence_sha256 VARCHAR(64),
        actual_billable_characters BIGINT CHECK(actual_billable_characters>=0),
        PRIMARY KEY(wallet,request_id))""",
    "CREATE INDEX vp_request_wallet_day ON vp_request(wallet,created)",
    "CREATE INDEX vp_request_month ON vp_request(booked_month,status)",
    """CREATE TABLE vp_history (
        seq BIGINT PRIMARY KEY, wallet VARCHAR(64) NOT NULL REFERENCES vp_wallet(wallet),
        kind VARCHAR(16) NOT NULL, reference VARCHAR(80) NOT NULL, delta_micro BIGINT NOT NULL,
        available_micro BIGINT NOT NULL CHECK(available_micro>=0), created VARCHAR(32) NOT NULL)""",
    "CREATE INDEX vp_history_wallet ON vp_history(wallet,seq)",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    # Binary rollback leaves receipts and monetary state available to the next upgrade.
    pass
