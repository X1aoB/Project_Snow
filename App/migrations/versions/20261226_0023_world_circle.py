"""Logged-in public square. Account mapping lives in the profile table only.

No existing column or grant changes. 0017 grants the API row access on new
tables. No sequence privileges or owner code are needed for the write clock.
"""
from alembic import op

revision = "20261226_0023"
down_revision = "20261226_0022"
branch_labels = None
depends_on = None

STATEMENTS = (
    """CREATE TABLE acct_world_cursor (
        singleton INTEGER PRIMARY KEY CHECK (singleton=1),
        seq BIGINT NOT NULL CHECK (seq>0))""",
    """CREATE TABLE acct_world_player (
        player_id VARCHAR(15) PRIMARY KEY CHECK (substr(player_id,1,3)='wp_'),
        account_id VARCHAR(36) NOT NULL UNIQUE REFERENCES acct_account(account_id) ON DELETE CASCADE,
        key_id VARCHAR(16) NOT NULL,
        payload_cipher TEXT NOT NULL)""",
    """CREATE TABLE acct_world_entry (
        entry_id VARCHAR(35) PRIMARY KEY,
        post_id VARCHAR(35) NOT NULL CHECK (substr(post_id,1,3)='wo_'),
        reply_to VARCHAR(35),
        player_id VARCHAR(15) NOT NULL REFERENCES acct_world_player(player_id) ON DELETE CASCADE,
        seq BIGINT NOT NULL UNIQUE,
        created_ms BIGINT NOT NULL,
        key_id VARCHAR(16) NOT NULL,
        payload_cipher TEXT NOT NULL,
        UNIQUE (post_id, entry_id),
        CHECK (entry_id=post_id OR substr(entry_id,1,3)='wc_'),
        CHECK (reply_to IS NULL OR
            (entry_id<>post_id AND reply_to<>entry_id AND substr(reply_to,1,3)='wc_')),
        FOREIGN KEY (post_id) REFERENCES acct_world_entry(entry_id) ON DELETE CASCADE,
        FOREIGN KEY (post_id,reply_to) REFERENCES acct_world_entry(post_id,entry_id) ON DELETE CASCADE)""",
    "CREATE INDEX acct_world_feed ON acct_world_entry (seq) WHERE entry_id=post_id",
    "CREATE INDEX acct_world_own ON acct_world_entry (player_id,post_id)",
    "CREATE INDEX acct_world_replies ON acct_world_entry (post_id,reply_to)",
    # Include self and the post. One predicate can hide the entire branch in
    # lists, counts, notifications, details and checks before interacting.
    """CREATE TABLE acct_world_path (
        entry_id VARCHAR(35) NOT NULL REFERENCES acct_world_entry(entry_id) ON DELETE CASCADE,
        ancestor_id VARCHAR(35) NOT NULL REFERENCES acct_world_entry(entry_id) ON DELETE CASCADE,
        PRIMARY KEY (entry_id,ancestor_id))""",
    "CREATE INDEX acct_world_descendants ON acct_world_path (ancestor_id)",
    """CREATE TABLE acct_world_like (
        entry_id VARCHAR(35) NOT NULL REFERENCES acct_world_entry(entry_id) ON DELETE CASCADE,
        player_id VARCHAR(15) NOT NULL REFERENCES acct_world_player(player_id) ON DELETE CASCADE,
        PRIMARY KEY (entry_id,player_id))""",
    "CREATE INDEX acct_world_liker ON acct_world_like (player_id)",
    """CREATE TABLE acct_world_block (
        player_id VARCHAR(15) NOT NULL REFERENCES acct_world_player(player_id) ON DELETE CASCADE,
        target_id VARCHAR(15) NOT NULL REFERENCES acct_world_player(player_id) ON DELETE CASCADE,
        seq BIGINT NOT NULL,
        PRIMARY KEY (player_id,target_id),
        CHECK (target_id<>player_id))""",
    "CREATE INDEX acct_world_blocked ON acct_world_block (target_id,player_id)",
    "CREATE INDEX acct_world_blocks ON acct_world_block (player_id,seq)",
    """CREATE TABLE acct_world_notice (
        notification_id VARCHAR(35) PRIMARY KEY CHECK (substr(notification_id,1,3)='wn_'),
        player_id VARCHAR(15) NOT NULL REFERENCES acct_world_player(player_id) ON DELETE CASCADE,
        actor_id VARCHAR(15) NOT NULL REFERENCES acct_world_player(player_id) ON DELETE CASCADE,
        entry_id VARCHAR(35) NOT NULL REFERENCES acct_world_entry(entry_id) ON DELETE CASCADE,
        seq BIGINT NOT NULL,
        kind VARCHAR(7) NOT NULL CHECK (kind IN ('like','comment','reply')),
        created_ms BIGINT NOT NULL,
        read_ms BIGINT,
        CHECK (actor_id<>player_id),
        UNIQUE (entry_id,actor_id,kind))""",
    "CREATE INDEX acct_world_inbox ON acct_world_notice (player_id,seq)",
    "CREATE INDEX acct_world_unread ON acct_world_notice (player_id) WHERE read_ms IS NULL",
    "CREATE INDEX acct_world_actor ON acct_world_notice (actor_id)",
    # Publication receipts outlive entry deletion. Other rows meter actions
    # without retaining payloads or references to other players.
    """CREATE TABLE acct_world_action (
        player_id VARCHAR(15) NOT NULL REFERENCES acct_world_player(player_id) ON DELETE CASCADE,
        action_id VARCHAR(36) NOT NULL,
        operation VARCHAR(8) NOT NULL CHECK
            (operation IN ('profile','post','comment','like','block','report','appeal')),
        created_ms BIGINT NOT NULL,
        key_id VARCHAR(16),
        payload_cipher TEXT,
        PRIMARY KEY (player_id,action_id),
        CHECK ((operation IN ('post','comment')) = (key_id IS NOT NULL AND payload_cipher IS NOT NULL)))""",
    "CREATE INDEX acct_world_budget ON acct_world_action (player_id,operation,created_ms)",
    """CREATE TABLE acct_world_case (
        case_id VARCHAR(35) PRIMARY KEY CHECK (substr(case_id,1,3)='wr_'),
        entry_id VARCHAR(35) NOT NULL REFERENCES acct_world_entry(entry_id) ON DELETE CASCADE,
        seq BIGINT NOT NULL,
        created_ms BIGINT NOT NULL,
        status VARCHAR(10) NOT NULL CHECK
            (status IN ('pending','dismissed','removed','appealing','upheld','restored')),
        reason VARCHAR(7) NOT NULL CHECK (reason IN ('spam','abuse','privacy','other')),
        key_id VARCHAR(16) NOT NULL,
        payload_cipher TEXT NOT NULL)""",
    "CREATE INDEX acct_world_cases ON acct_world_case (entry_id,seq)",
    "CREATE INDEX acct_world_queue ON acct_world_case (status,seq)",
    """CREATE UNIQUE INDEX acct_world_open_case ON acct_world_case (entry_id)
        WHERE status IN ('pending','removed','appealing','upheld')""",
    """CREATE TABLE acct_world_report (
        case_id VARCHAR(35) NOT NULL REFERENCES acct_world_case(case_id) ON DELETE CASCADE,
        player_id VARCHAR(15) NOT NULL REFERENCES acct_world_player(player_id) ON DELETE CASCADE,
        reason VARCHAR(7) NOT NULL CHECK (reason IN ('spam','abuse','privacy','other')),
        created_ms BIGINT NOT NULL,
        key_id VARCHAR(16) NOT NULL,
        payload_cipher TEXT NOT NULL,
        PRIMARY KEY (case_id,player_id))""",
    "CREATE INDEX acct_world_reports ON acct_world_report (player_id,case_id)",
)


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    raise RuntimeError("Roll back the application while retaining world entries and moderation decisions.")
