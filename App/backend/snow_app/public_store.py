"""PostgreSQL-backed anonymous limits, idempotency and feedback storage."""

from __future__ import annotations

import hashlib
import json
import secrets
import unicodedata
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import bindparam, create_engine, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.pool import StaticPool

from .proactive_store import PROACTIVE_SCHEMA_SQL, ProactiveStoreMixin
from .voice_survey_store import VOICE_SURVEY_SCHEMA_SQL, VoiceSurveyStoreMixin


class PublicStoreUnavailable(RuntimeError):
    pass


class RateLimitExceeded(RuntimeError):
    def __init__(self, scope: str, limit: int, reset_at: datetime | None = None):
        super().__init__(scope)
        self.scope = scope
        self.limit = limit
        # When the refused bucket's window ends, so callers can say when to retry.
        self.reset_at = reset_at


class DuplicateFeedback(RuntimeError):
    pass


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _extend_cutoff(connection: Connection, subject: str, cutoff: datetime, expires: datetime) -> datetime:
    """Return the concurrent winner while preserving both high-water marks."""
    result = connection.execute(
        text("""INSERT INTO public_credential_revocation (subject_hash, revoked_before, expires_at)
            VALUES (:subject, :cutoff, :expires)
            ON CONFLICT (subject_hash) DO UPDATE SET
                revoked_before = CASE WHEN public_credential_revocation.revoked_before < EXCLUDED.revoked_before
                    THEN EXCLUDED.revoked_before ELSE public_credential_revocation.revoked_before END,
                expires_at = CASE WHEN public_credential_revocation.expires_at < EXCLUDED.expires_at
                    THEN EXCLUDED.expires_at ELSE public_credential_revocation.expires_at END
            RETURNING revoked_before"""),
        {"subject": subject, "cutoff": cutoff, "expires": expires},
    ).scalar_one()
    instant = datetime.fromisoformat(result) if isinstance(result, str) else result
    return instant.astimezone(UTC)


def pin_credential_cutoff(connection: Connection, subject_hash: str, expires_at: datetime) -> datetime:
    """Keep a later 2.0 revocation through this explicitly authorized envelope.

    2.0 only requests eight days, but honors a longer existing expiry. An
    epoch placeholder cannot revoke any issued envelope. The caller checks
    the returned cutoff before granting permission.
    """
    if not expires_at.tzinfo:
        raise ValueError("Credential expiry must be timezone-aware")
    return _extend_cutoff(connection, subject_hash, datetime(1970, 1, 1, tzinfo=UTC), expires_at.astimezone(UTC))


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def normalized_text_for_hash(value: str) -> str:
    """Use the same Unicode equivalence class for feedback de-duplication."""

    return unicodedata.normalize("NFKC", str(value or "")).casefold().strip()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS public_rate_limit (
    subject_hash VARCHAR(64) NOT NULL,
    scope VARCHAR(40) NOT NULL,
    bucket_start VARCHAR(32) NOT NULL,
    count INTEGER NOT NULL CHECK (count >= 0),
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (subject_hash, scope, bucket_start)
);
CREATE INDEX IF NOT EXISTS public_rate_limit_expiry_idx ON public_rate_limit (expires_at);

CREATE TABLE IF NOT EXISTS public_credential_revocation (
    subject_hash VARCHAR(64) PRIMARY KEY,
    revoked_before TIMESTAMP WITH TIME ZONE NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL
);
CREATE INDEX IF NOT EXISTS public_credential_revocation_expiry_idx
    ON public_credential_revocation (expires_at);

CREATE TABLE IF NOT EXISTS public_request_cache (
    request_id VARCHAR(128) PRIMARY KEY,
    subject_hash VARCHAR(64) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    status VARCHAR(16) NOT NULL CHECK (status IN ('processing', 'completed')),
    response_json TEXT,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL
);
CREATE INDEX IF NOT EXISTS public_request_expiry_idx ON public_request_cache (expires_at);

CREATE TABLE IF NOT EXISTS public_verification (
    subject_hash VARCHAR(64) NOT NULL,
    purpose VARCHAR(24) NOT NULL,
    verified_at TIMESTAMP WITH TIME ZONE NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (subject_hash, purpose)
);

CREATE TABLE IF NOT EXISTS public_feedback_attempt (
    attempt_id VARCHAR(36) PRIMARY KEY,
    subject_hash VARCHAR(64) NOT NULL,
    ip_fingerprint VARCHAR(64) NOT NULL,
    attempted_at TIMESTAMP WITH TIME ZONE NOT NULL
);
CREATE INDEX IF NOT EXISTS public_feedback_attempt_subject_idx
    ON public_feedback_attempt (subject_hash, attempted_at);
CREATE INDEX IF NOT EXISTS public_feedback_attempt_ip_idx
    ON public_feedback_attempt (ip_fingerprint, attempted_at);

CREATE TABLE IF NOT EXISTS public_feedback (
    feedback_id VARCHAR(36) PRIMARY KEY,
    public_code VARCHAR(40) NOT NULL UNIQUE,
    subject_hash VARCHAR(64) NOT NULL,
    content_hash VARCHAR(64) NOT NULL,
    body_text VARCHAR(1000) NOT NULL CHECK (length(body_text) BETWEEN 1 AND 1000),
    context_json TEXT NOT NULL,
    qq_cipher TEXT,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL
);
CREATE INDEX IF NOT EXISTS public_feedback_created_idx ON public_feedback (created_at DESC);
CREATE INDEX IF NOT EXISTS public_feedback_expiry_idx ON public_feedback (expires_at);
CREATE INDEX IF NOT EXISTS public_feedback_subject_dedupe_idx
    ON public_feedback (subject_hash, content_hash, created_at DESC);

CREATE TABLE IF NOT EXISTS public_feedback_dedupe (
    dedupe_id VARCHAR(64) PRIMARY KEY,
    subject_hash VARCHAR(64) NOT NULL,
    ip_fingerprint VARCHAR(64) NOT NULL,
    content_hash VARCHAR(64) NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL
);
CREATE INDEX IF NOT EXISTS public_feedback_dedupe_subject_idx
    ON public_feedback_dedupe (subject_hash, content_hash, expires_at);
CREATE INDEX IF NOT EXISTS public_feedback_dedupe_ip_idx
    ON public_feedback_dedupe (ip_fingerprint, content_hash, expires_at);

"""

# Historical Alembic revisions own frozen DDL. Local auto-create installs
# the current schema by executing each additive fragment after the base schema.
OUTBOX_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS public_feedback_email_outbox (
    outbox_id VARCHAR(36) PRIMARY KEY,
    feedback_id VARCHAR(36) NOT NULL UNIQUE REFERENCES public_feedback(feedback_id) ON DELETE CASCADE,
    status VARCHAR(16) NOT NULL CHECK (status IN ('pending', 'sending', 'retry', 'sent')),
    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    next_attempt_at TIMESTAMP WITH TIME ZONE NOT NULL,
    locked_until TIMESTAMP WITH TIME ZONE,
    last_error_code VARCHAR(120),
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    sent_at TIMESTAMP WITH TIME ZONE,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL
);
CREATE INDEX IF NOT EXISTS public_feedback_email_outbox_due_idx
    ON public_feedback_email_outbox (status, next_attempt_at);
"""


LEASE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS public_request_leases (
    request_id VARCHAR(128) PRIMARY KEY REFERENCES public_request_cache(request_id) ON DELETE CASCADE,
    owner_token VARCHAR(64) NOT NULL,
    lease_expires_at TIMESTAMP WITH TIME ZONE NOT NULL
);
CREATE INDEX IF NOT EXISTS public_request_lease_expiry_idx ON public_request_leases (lease_expires_at);
"""


REQUEST_BLOCKS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS public_request_blocks (
    request_id VARCHAR(128) NOT NULL REFERENCES public_request_cache(request_id) ON DELETE CASCADE,
    sequence INTEGER NOT NULL CHECK (sequence BETWEEN 0 AND 7),
    block_id VARCHAR(64) NOT NULL,
    block_type VARCHAR(16) NOT NULL CHECK (block_type IN ('message', 'speech', 'action')),
    body_text VARCHAR(2000) NOT NULL CHECK (length(body_text) BETWEEN 1 AND 2000),
    PRIMARY KEY (request_id, sequence),
    UNIQUE (block_id)
);
"""


FEEDBACK_TRIAGE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS public_feedback_triage (
    event_id VARCHAR(64) PRIMARY KEY,
    feedback_id VARCHAR(36) NOT NULL REFERENCES public_feedback(feedback_id) ON DELETE CASCADE,
    status VARCHAR(32) NOT NULL CHECK (
        status IN (
            'pending_triage', 'planned', 'resolved', 'ignored',
            'open', 'needs_verification', 'fixed_verified',
            'not_reproduced', 'duplicate', 'superseded_by_architecture'
        )
    ),
    note VARCHAR(2000) NOT NULL DEFAULT '',
    created_at TIMESTAMP WITH TIME ZONE NOT NULL
);
CREATE INDEX IF NOT EXISTS public_feedback_triage_feedback_idx
    ON public_feedback_triage (feedback_id, created_at DESC, event_id DESC);
"""


PUBLIC_FEEDBACK_TRIAGE_STATUSES = {
    "pending_triage",
    "planned",
    "resolved",
    "ignored",
    "open",
    "needs_verification",
    "fixed_verified",
    "not_reproduced",
    "duplicate",
    "superseded_by_architecture",
}


class PublicStore(ProactiveStoreMixin, VoiceSurveyStoreMixin):
    def __init__(self, database_url: str, *, engine: Engine | None = None):
        self.database_url = database_url
        if engine is not None:
            self.engine = engine
        elif not database_url:
            self.engine = None
        elif database_url.startswith("sqlite"):
            # Tests use one in-memory database across request threads. This is
            # not a production path; production always uses PostgreSQL.
            self.engine = create_engine(
                database_url,
                connect_args={"check_same_thread": False},
                poolclass=StaticPool,
            )
        else:
            self.engine = create_engine(
                database_url,
                pool_pre_ping=True,
                pool_size=5,
                max_overflow=0,
                pool_timeout=2,
                connect_args={
                    "connect_timeout": 3,
                    "options": "-c statement_timeout=5000 -c lock_timeout=2000",
                },
            )

    @contextmanager
    def begin(self) -> Iterator[Connection]:
        if self.engine is None:
            raise PublicStoreUnavailable("PUBLIC_DATABASE_URL is not configured")
        try:
            with self.engine.begin() as connection:
                yield connection
        except (RateLimitExceeded, DuplicateFeedback):
            raise
        except Exception as exc:
            raise PublicStoreUnavailable("public database operation failed") from exc

    def create_schema(self) -> None:
        with self.begin() as connection:
            for statement in (
                SCHEMA_SQL + OUTBOX_SCHEMA_SQL + LEASE_SCHEMA_SQL
                + FEEDBACK_TRIAGE_SCHEMA_SQL + REQUEST_BLOCKS_SCHEMA_SQL + PROACTIVE_SCHEMA_SQL
                + VOICE_SURVEY_SCHEMA_SQL
            ).split(";"):
                if statement.strip():
                    connection.execute(text(statement))

    def health(self) -> bool:
        try:
            with self.begin() as connection:
                return connection.execute(text("SELECT 1")).scalar_one() == 1
        except PublicStoreUnavailable:
            return False

    def schema_ready(self) -> bool:
        try:
            with self.begin() as connection:
                connection.execute(text("SELECT request_id FROM public_request_leases LIMIT 0"))
                connection.execute(text("SELECT request_id FROM public_request_blocks LIMIT 0"))
                connection.execute(text("SELECT event_id FROM public_feedback_triage LIMIT 0"))
                connection.execute(text("SELECT request_id FROM public_proactive_attempt LIMIT 0"))
                connection.execute(text("SELECT subject_hash FROM public_credential_revocation LIMIT 0"))
                return True
        except PublicStoreUnavailable:
            return False

    @staticmethod
    def _bucket(period: str, now: datetime) -> tuple[str, datetime]:
        if period == "hour":
            start = now.replace(minute=0, second=0, microsecond=0)
            return start.isoformat(), start + timedelta(hours=2)
        if period == "day":
            start = now.replace(hour=0, minute=0, second=0, microsecond=0)
            return start.isoformat(), start + timedelta(days=2)
        raise ValueError(f"unsupported rate period: {period}")

    def reserve_group_round(self, subject: str, room: str, minutes: int, *, now: datetime):
        """Reserve both day caps and real elapsed gaps in one transaction.

        'rolling' is a distinct bucket from the site-day key. A fixed 12-hour
        retention horizon lets a longer interval take effect after a change.
        Even a simultaneous request across a calendar boundary can't pass it.
        """
        limits = [("group_proactive", "day", 2), ("gpr:" + room, "day", 2 if minutes else 1)]
        instant = now.astimezone(UTC)
        expires = instant + timedelta(hours=12)
        with self.begin() as db:
            self._consume_limits(db, subject, limits, now)
            for scope, gap in (("group_proactive", 30), ("gpr:" + room, minutes or 60)):
                changed = db.execute(text("""
                    INSERT INTO public_rate_limit (subject_hash,scope,bucket_start,count,expires_at)
                    VALUES (:subject,:scope,'rolling',1,:expires)
                    ON CONFLICT (subject_hash,scope,bucket_start) DO UPDATE
                    SET expires_at=:expires
                    WHERE public_rate_limit.expires_at<=:cutoff
                    RETURNING count
                """), {"scope": scope, "subject": subject, "expires": expires,
                        "cutoff": expires - timedelta(minutes=gap)}).first()
                if not changed:
                    raise RateLimitExceeded("group_proactive", 1)

    def consume_limits(
        self,
        subject_hash: str,
        limits: list[tuple[str, str, int]],
        *,
        now: datetime | None = None,
    ) -> dict[str, int]:
        with self.begin() as connection:
            return self._consume_limits(connection,subject_hash,limits,now or _utcnow())

    def _consume_limits(self,connection,subject_hash,limits,now):
        counts = {}
        for scope, period, limit in limits:
            bucket_start, expires_at = self._bucket(period, now)
            count = connection.execute(
                text(
                    """
                    INSERT INTO public_rate_limit
                        (subject_hash, scope, bucket_start, count, expires_at)
                    VALUES (:subject_hash, :scope, :bucket_start, 1, :expires_at)
                    ON CONFLICT (subject_hash, scope, bucket_start)
                    DO UPDATE SET count = public_rate_limit.count + 1
                    RETURNING count
                    """
                ),
                {
                    "subject_hash": subject_hash,
                    "scope": scope,
                    "bucket_start": bucket_start,
                    "expires_at": expires_at,
                },
            ).scalar_one()
            if int(count) > limit:
                # The failed attempt must not consume quota.  Raising from
                # inside this transaction rolls back every increment made
                # for this request, including any earlier hour/day bucket.
                window = timedelta(hours=1) if period == "hour" else timedelta(days=1)
                raise RateLimitExceeded(scope, limit, datetime.fromisoformat(bucket_start) + window)
            counts[scope] = int(count)
        return counts

    def pin_credential_cutoff(self, subject_hash: str, expires_at: datetime) -> datetime:
        with self.begin() as connection:
            return pin_credential_cutoff(connection, subject_hash, expires_at)

    def revoke_credentials(self, subject_hash: str, *, revoked_before: datetime | None = None) -> datetime:
        """Invalidate credentials issued at or before a content-free cutoff."""

        revoked_before = revoked_before or _utcnow()
        # A retained envelope can live for 30 days. Older clients and workers
        # share this content-free cutoff and delete rows at their stored expiry.
        expires_at = revoked_before + timedelta(days=31)
        with self.begin() as connection:
            _extend_cutoff(connection, subject_hash, revoked_before, expires_at)
        return revoked_before

    def credential_revoked_before(self, subject_hash: str) -> datetime | None:
        with self.begin() as connection:
            value = connection.execute(
                text("SELECT revoked_before FROM public_credential_revocation WHERE subject_hash = :subject AND expires_at > :now"),
                {"subject": subject_hash, "now": _utcnow()},
            ).scalar_one_or_none()
        if isinstance(value, str):
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if value.tzinfo is None:
                value = value.replace(tzinfo=UTC)
        return value

    @staticmethod
    def _matches_image(connection, request_id, subject_hash, binding, now):
        if binding is None:
            return True
        key, digest = binding
        return connection.execute(text("""
            SELECT 1 FROM public_request_cache WHERE request_id=:key AND subject_hash=:subject
              AND request_hash=:digest AND response_json=:source AND expires_at>:now
        """), {"key": key, "subject": subject_hash, "digest": digest,
               "source": _json({"source": request_id}), "now": now}).first() is not None

    def claim_request(
        self, request_id: str, subject_hash: str, request_hash: str, *, owner_token: str | None = None,
        image_binding: tuple[str, str] | None = None, image_line: str | None = None,
    ) -> tuple[str, dict | None]:
        now = _utcnow()
        expires_at = now + (timedelta(days=1) if owner_token else timedelta(minutes=10))
        with self.begin() as connection:
            self._recover_expired(connection, now)
            connection.execute(
                text(
                    "DELETE FROM public_request_blocks WHERE request_id IN "
                    "(SELECT request_id FROM public_request_cache WHERE expires_at <= :now)"
                ),
                {"now": now},
            )
            connection.execute(
                text(
                    "DELETE FROM public_request_leases WHERE request_id IN (SELECT request_id FROM public_request_cache WHERE expires_at <= :now)"
                ),
                {"now": now},
            )
            connection.execute(
                text("DELETE FROM public_request_cache WHERE expires_at <= :now"), {"now": now}
            )
            inserted = connection.execute(
                text(
                    """
                    INSERT INTO public_request_cache
                        (request_id, subject_hash, request_hash, status, response_json, created_at, expires_at)
                    VALUES (:request_id, :subject_hash, :request_hash, 'processing', NULL, :now, :expires_at)
                    ON CONFLICT (request_id) DO NOTHING
                    RETURNING request_id
                    """
                ),
                {
                    "request_id": request_id,
                    "subject_hash": subject_hash,
                    "request_hash": request_hash,
                    "now": now,
                    "expires_at": expires_at,
                },
            ).first()
            if inserted:
                # Preserve the old business hash for text-only recovery, stop
                # and rollback. A second row in this transaction commits the
                # one-use upload or synthetic check without storing its bytes.
                if image_binding is not None:
                    key, digest = image_binding
                    marker = text("""
                        INSERT INTO public_request_cache
                            (request_id, subject_hash, request_hash, status, response_json, created_at, expires_at)
                        VALUES (:key,:subject,:digest,'completed',:source,:now,:expires)
                        ON CONFLICT (request_id) DO NOTHING RETURNING request_id
                    """)
                    values = {"key": key, "subject": subject_hash, "digest": digest,
                              "source": _json({"source": request_id}), "now": now,
                              "expires": now + timedelta(days=1)}
                    bound = connection.execute(marker, values).first()
                    if bound and image_line:
                        # A refreshed BYOK envelope must not pay again for an
                        # unresolved probe against the same actual API key.
                        bound = connection.execute(marker, {**values, "key": image_line}).first()
                        if not bound:
                            connection.execute(text("DELETE FROM public_request_cache WHERE request_id=:key"), values)
                elif len(request_id) == 36 or request_id.startswith("group-chat:"):
                    # An expired image reply may never be regenerated as a
                    # plain-text request by a client that lost its attachment.
                    bound = not connection.execute(text(
                        "SELECT 1 FROM public_request_cache WHERE request_id=:key"
                    ), {"key": "image-input:" + request_id.removeprefix("group-chat:")}).first()
                else:
                    bound = True
                if not bound:
                    connection.execute(text("DELETE FROM public_request_cache WHERE request_id=:id"),
                                       {"id": request_id})
                    return "conflict", None
                if owner_token:
                    connection.execute(
                        text(
                            "INSERT INTO public_request_leases (request_id, owner_token, lease_expires_at) VALUES (:request_id, :owner, :expires)"
                        ),
                        {
                            "request_id": request_id,
                            "owner": owner_token,
                            "expires": now + timedelta(seconds=45),
                        },
                    )
                return "claimed", None
            existing = (
                connection.execute(
                    text(
                        """
                    SELECT subject_hash, request_hash, status, response_json
                    FROM public_request_cache WHERE request_id = :request_id
                    """
                    ),
                    {"request_id": request_id},
                )
                .mappings()
                .one()
            )
            if existing["subject_hash"] != subject_hash or existing["request_hash"] != request_hash:
                return "conflict", None
            if not self._matches_image(connection, request_id, subject_hash, image_binding, now):
                return "conflict", None
            if existing["status"] == "completed" and existing["response_json"]:
                return "completed", json.loads(existing["response_json"])
            return "processing", None

    @staticmethod
    def _recover_expired(connection: Connection, now: datetime) -> int:
        # Preserve uncertain attempts as terminal results, never automatically
        # make another paid call for the same request after worker loss.
        result = connection.execute(
            text("""
            UPDATE public_request_cache SET status = 'completed', response_json =
                CASE WHEN request_id LIKE 'group-chat:%' THEN COALESCE(response_json,:response) ELSE :response END
            WHERE status = 'processing' AND EXISTS (
                SELECT 1 FROM public_request_leases AS lease
                WHERE lease.request_id = public_request_cache.request_id
                  AND lease.lease_expires_at <= :now)
        """),
            {
                "now": now,
                "response": _json(
                    {"terminal_error": "generation_interrupted", "answer": "", "content_blocks": []}
                ),
            },
        )
        connection.execute(
            text("DELETE FROM public_request_leases WHERE lease_expires_at <= :now"), {"now": now}
        )
        return int(result.rowcount)

    def recover_expired_requests(self) -> int:
        """Reconcile expired owners before rollback, without fencing live work.

        Run from the trusted new application after draining/stopping its workers
        and allowing the 45-second lease to expire. Old binaries can read the
        terminal cache result but cannot themselves recover the new lease table.
        """
        with self.begin() as connection:
            return self._recover_expired(connection, _utcnow())

    def renew_leases(self, owner_token: str, request_ids: Sequence[str] = ()) -> int:
        """Renew only requests still owned by live tasks in this worker.

        An empty snapshot still reconciles expired leases. A process being
        alive is insufficient: a failed result write can leave a cache claim
        behind after its generating task has already ended.
        """
        now = _utcnow()
        with self.begin() as connection:
            self._recover_expired(connection, now)
            if not request_ids:
                return 0
            result = connection.execute(
                text(
                    "UPDATE public_request_leases SET lease_expires_at = :expires "
                    "WHERE owner_token = :owner AND request_id IN :request_ids"
                ).bindparams(bindparam("request_ids", expanding=True)),
                {
                    "owner": owner_token, "expires": now + timedelta(seconds=45),
                    "request_ids": tuple(set(request_ids)),
                },
            )
            return int(result.rowcount)

    def interrupt_owned_requests(self, owner_token: str) -> int:
        with self.begin() as connection:
            connection.execute(
                text("UPDATE public_request_leases SET lease_expires_at = :now WHERE owner_token = :owner"),
                {"now": _utcnow(), "owner": owner_token},
            )
            return self._recover_expired(connection, _utcnow())

    @staticmethod
    def _lock_request(connection: Connection, request_id: str) -> None:
        # The parent row serializes publishers, completion and deletion. SQLite
        # test calls are serialized by AsyncPublicStore; production uses PG.
        query = "SELECT request_id FROM public_request_cache WHERE request_id = :request_id"
        if connection.dialect.name == "postgresql":
            query += " FOR UPDATE"
        connection.execute(text(query), {"request_id": request_id}).first()

    @staticmethod
    def _block_events(connection: Connection, request_id: str) -> list[dict[str, Any]]:
        rows = connection.execute(
            text(
                "SELECT sequence, block_id, block_type, body_text FROM public_request_blocks "
                "WHERE request_id = :request_id ORDER BY sequence"
            ),
            {"request_id": request_id},
        ).mappings().all()
        return [
            {
                "sequence": int(row["sequence"]),
                "block_id": row["block_id"],
                "block": {"type": row["block_type"], "text": row["body_text"]},
            }
            for row in rows
        ]

    def commit_request_blocks(
        self,
        request_id: str,
        subject_hash: str,
        blocks: Sequence[dict[str, str]],
        *,
        owner_token: str | None = None,
    ) -> list[dict[str, Any]]:
        """Durably append a validated cumulative prefix before publishing it.

        Callers must perform content/security checks before this boundary. This
        transaction provides ownership fencing and immutable ordered delivery;
        it never exposes raw provider deltas or alters an acknowledged block.
        """
        if not owner_token or not isinstance(blocks, (list, tuple)) or len(blocks) > 8:
            raise PublicStoreUnavailable("invalid request block publication")
        canonical: list[dict[str, str]] = []
        for block in blocks:
            if (
                not isinstance(block, dict)
                or set(block) != {"type", "text"}
                or block.get("type") not in {"message", "speech", "action"}
                or not isinstance(block.get("text"), str)
                or not block["text"].strip()
                or len(block["text"]) > 2000
                or "\x00" in block["text"]
            ):
                raise PublicStoreUnavailable("invalid request block publication")
            canonical.append({"type": block["type"], "text": block["text"]})
        if len("\n".join(block["text"] for block in canonical)) > 2000:
            raise PublicStoreUnavailable("request block publication exceeds text limit")
        with self.begin() as connection:
            self._lock_request(connection, request_id)
            now = _utcnow()
            owned = connection.execute(
                text(
                    "SELECT 1 FROM public_request_cache AS cache "
                    "JOIN public_request_leases AS lease ON lease.request_id = cache.request_id "
                    "WHERE cache.request_id = :request_id AND cache.subject_hash = :subject_hash "
                    "AND cache.status = 'processing' AND cache.expires_at > :now "
                    "AND lease.owner_token = :owner AND lease.lease_expires_at > :now"
                ),
                {"request_id": request_id, "subject_hash": subject_hash, "owner": owner_token, "now": now},
            ).first()
            if not owned:
                raise PublicStoreUnavailable("request ownership was lost before block publication")
            existing = self._block_events(connection, request_id)
            if len(canonical) < len(existing) or any(
                event["sequence"] != index or event["block"] != canonical[index]
                for index, event in enumerate(existing)
            ):
                raise PublicStoreUnavailable("request block prefix does not match confirmed content")
            for sequence in range(len(existing), len(canonical)):
                block = canonical[sequence]
                block_id = hashlib.sha256(f"{request_id}\x1f{sequence}".encode()).hexdigest()
                connection.execute(
                    text(
                        "INSERT INTO public_request_blocks "
                        "(request_id, sequence, block_id, block_type, body_text) "
                        "VALUES (:request_id, :sequence, :block_id, :block_type, :body_text)"
                    ),
                    {
                        "request_id": request_id, "sequence": sequence, "block_id": block_id,
                        "block_type": block["type"], "body_text": block["text"],
                    },
                )
                existing.append({"sequence": sequence, "block_id": block_id, "block": block})
            return existing

    def request_blocks(self, request_id: str, subject_hash: str) -> list[dict[str, Any]]:
        """Read confirmed content for this subject, including interrupted turns."""
        if not request_id:
            return []
        with self.begin() as connection:
            rows = connection.execute(
                text(
                    "SELECT block.sequence, block.block_id, block.block_type, block.body_text "
                    "FROM public_request_blocks AS block JOIN public_request_cache AS cache "
                    "ON cache.request_id = block.request_id "
                    "WHERE cache.request_id = :request_id AND cache.subject_hash = :subject_hash "
                    "AND cache.expires_at > :now ORDER BY block.sequence"
                ),
                {"request_id": request_id, "subject_hash": subject_hash, "now": _utcnow()},
            ).mappings().all()
        return [
            {
                "sequence": int(row["sequence"]), "block_id": row["block_id"],
                "block": {"type": row["block_type"], "text": row["body_text"]},
            }
            for row in rows
        ]

    def stop_group(self, request_id, subject_hash, request_hash, initial):
        """Serialize cancellation with each HTTP reservation, even across workers."""
        now = _utcnow()
        args = {"id": request_id, "subject": subject_hash, "digest": request_hash, "now": now,
                "expires": now + timedelta(minutes=10), "initial": _json({**initial, "disposition": "stopped"})}
        with self.begin() as connection:
            self._recover_expired(connection, now)
            connection.execute(text("DELETE FROM public_request_cache WHERE request_id=:id AND expires_at<=:now"), args)
            # Stop may arrive before the original HTTP request. Its immutable hash
            # fences that later arrival without opening the credential or billing.
            created = connection.execute(text("""
                INSERT INTO public_request_cache(request_id,subject_hash,request_hash,status,response_json,created_at,expires_at)
                VALUES (:id,:subject,:digest,'completed',:initial,:now,:expires)
                ON CONFLICT (request_id) DO NOTHING RETURNING request_id
            """), args).first()
            if created:
                return "completed", {**initial, "disposition":"stopped"}
            self._lock_request(connection, request_id)
            row = connection.execute(text("""
                SELECT subject_hash,request_hash,status,response_json FROM public_request_cache WHERE request_id=:id
            """), args).mappings().one()
            if row["subject_hash"] != subject_hash or row["request_hash"] != request_hash:
                return "conflict", None
            document = json.loads(row["response_json"]) if row["response_json"] else initial
            if row["status"] == "completed" or document.get("disposition") == "stopped":
                return row["status"], document
            document = {**document, "disposition":"stopped"}
            connection.execute(text("UPDATE public_request_cache SET response_json=:doc WHERE request_id=:id"),
                               {"id":request_id,"doc":_json(document)})
            return "processing", document

    def checkpoint_group(self,request_id,subject_hash,request_hash,document,*,charge=False,withdraw_revision=None,owner_token=None):
        """Advance the existing short-lived recovery record and reserve each paid HTTP exactly once."""
        if not owner_token or not request_id.startswith("group-chat:") or document.get("delivery_version")!=2:
            raise PublicStoreUnavailable("invalid group checkpoint")
        now=_utcnow()
        args={"id":request_id,"subject":subject_hash,"digest":request_hash,"owner":owner_token,"now":now}
        with self.begin() as connection:
            self._lock_request(connection,request_id)
            row=connection.execute(text("""
                SELECT response_json FROM public_request_cache AS cache
                JOIN public_request_leases AS lease ON lease.request_id=cache.request_id
                WHERE cache.request_id=:id AND cache.subject_hash=:subject AND cache.request_hash=:digest
                AND cache.status='processing' AND cache.expires_at>:now
                AND lease.owner_token=:owner AND lease.lease_expires_at>:now
            """),args).mappings().first()
            if row is None:
                raise PublicStoreUnavailable("group checkpoint lease lost")
            old=json.loads(row["response_json"]) if row["response_json"] else {}
            if withdraw_revision is not None:
                # Only the lease owner which has not entered HTTP may undo its
                # unacknowledged reservation. An expired lease retains unknown usage.
                calls = old.get("usage", {}).get("calls", [])
                if (old.get("disposition") != "stopped" or old.get("_group_revision") != withdraw_revision
                        or not calls or calls[-1]["accounting_status"] != "unknown"
                        or calls[:-1] != document["usage"]["calls"]):
                    return old
                refund = connection.execute(text("""
                    UPDATE public_rate_limit SET count=count-1 WHERE subject_hash=:subject
                    AND scope='chat_day' AND bucket_start=:bucket AND count>0
                """), {"subject":subject_hash, "bucket":old["_group_charge_bucket"]})
                if refund.rowcount != 1:
                    raise PublicStoreUnavailable("missing group charge reservation")
                old.update(usage=document["usage"], _group_revision=withdraw_revision+1)
                connection.execute(text("UPDATE public_request_cache SET response_json=:doc WHERE request_id=:id"),
                                   {"id":request_id, "doc":_json(old)})
                return old
            if old.get("disposition") == "stopped":
                # No new call, utterance or memory may be added after cancellation.
                # A previously reserved physical HTTP may still report its usage.
                if charge or document.get("usage") == old["usage"]:
                    return old
                document = {**old, "usage":document["usage"], "_group_revision":document["_group_revision"]}
            if old==document:
                return
            revision=old.get("_group_revision",0)
            prefix=old.get("utterances",[])
            old_calls=old.get("usage",{}).get("provider_calls",0)
            if (document.get("_group_revision")!=revision+1 or document["utterances"][:len(prefix)]!=prefix
                    or document["usage"]["provider_calls"]!=old_calls+int(charge)):
                raise PublicStoreUnavailable("group checkpoint conflict")
            if charge:
                self._consume_limits(connection,subject_hash,[("chat_day","day",600)],now)
                document["_group_charge_bucket"] = self._bucket("day", now)[0]
            connection.execute(text("""
                UPDATE public_request_cache SET response_json=:document, expires_at=:expires WHERE request_id=:id
            """),{"id":request_id,"document":_json(document),"expires":now+timedelta(minutes=10)})
            return document

    def complete_request(
        self, request_id: str, response: dict[str, Any], *, owner_token: str | None = None,
        rendezvous_change: dict[str, Any] | None = None,
    ) -> None:
        with self.begin() as connection:
            self._recover_expired(connection, _utcnow())
            self._lock_request(connection, request_id)
            if request_id.startswith("group-chat:"):
                stored=connection.execute(text("SELECT response_json FROM public_request_cache WHERE request_id=:id"),
                                          {"id":request_id}).scalar_one_or_none()
                previous=json.loads(stored) if stored else {}
                if previous.get("disposition") == "stopped":
                    response = previous
                if previous.get("delivery_version")==2 and (
                        not owner_token or previous.get("utterances",[])!=response.get("utterances",[])
                        or previous["usage"]!=response.get("usage")):
                    raise PublicStoreUnavailable("completed group result changed its confirmed prefix or accounting")
            confirmed = self._block_events(connection, request_id)
            if confirmed:
                if not owner_token:
                    raise PublicStoreUnavailable("request block completion requires its lease owner")
                if not response.get("terminal_error"):
                    final_blocks = response.get("content_blocks")
                    if not isinstance(final_blocks, list) or len(final_blocks) < len(confirmed) or any(
                        not isinstance(final_blocks[index], dict)
                        or {key: final_blocks[index].get(key) for key in ("type", "text")} != event["block"]
                        for index, event in enumerate(confirmed)
                    ):
                        raise PublicStoreUnavailable("completed response changed confirmed request blocks")
                    answer = response.get("answer")
                    rendered = "\n".join(
                        str(block.get("text") or "").strip() for block in final_blocks
                        if isinstance(block, dict) and str(block.get("text") or "").strip()
                    ).strip()
                    if answer != rendered:
                        raise PublicStoreUnavailable("completed answer does not match confirmed request blocks")
            result = connection.execute(
                text("""
                UPDATE public_request_cache SET status = 'completed', response_json = :response_json, expires_at = :expires
                WHERE request_id = :request_id AND status = 'processing' AND expires_at > :now
                  AND (CAST(:owner AS VARCHAR(64)) IS NULL OR EXISTS (SELECT 1 FROM public_request_leases AS lease
                       WHERE lease.request_id = public_request_cache.request_id AND lease.owner_token = :owner
                         AND lease.lease_expires_at > :now))
            """),
                {
                    "request_id": request_id,
                    "response_json": _json(response),
                    "owner": owner_token,
                    "now": _utcnow(),
                    "expires": _utcnow() + timedelta(minutes=10),
                },
            )
            if result.rowcount != 1:
                raise PublicStoreUnavailable("request ownership was lost before completion")
            if request_id.startswith("image-check:"):
                # A check contains only usage counters and the verdict. Retain
                # its UUID fence and receipt even after the capability expires.
                connection.execute(text("""
                    UPDATE public_request_cache SET expires_at=:expires WHERE request_id=:id
                """), {"id": request_id, "expires": _utcnow() + timedelta(days=1)})
                if response.get("_image_scope") and response.get("terminal_error") != "image_check_uncertain":
                    connection.execute(text("""
                        UPDATE public_request_cache SET expires_at=:expires
                        WHERE request_id=:key AND response_json=:source
                    """), {"key": response["_image_scope"], "source": _json({"source": request_id}),
                           "expires": _utcnow() + timedelta(minutes=10)})
                    if response.get("_image_line"):
                        connection.execute(text("""
                            DELETE FROM public_request_cache WHERE request_id=:line AND response_json=:source
                        """), {"line": response["_image_line"], "source": _json({"source": request_id})})
            self._record_rendezvous(connection, rendezvous_change)
            connection.execute(
                text("DELETE FROM public_request_leases WHERE request_id = :request_id"),
                {"request_id": request_id},
            )

    def release_request(self, request_id: str, *, owner_token: str | None = None,
                        image_scope: str | None = None, image_line: str | None = None) -> None:
        with self.begin() as connection:
            # Only pre-generation failures may release a claim. Unknown provider
            # outcomes must instead be completed with generation_interrupted.
            condition = "request_id = :request_id AND status = 'processing' AND response_json IS NULL AND (CAST(:owner AS VARCHAR(64)) IS NULL OR EXISTS (SELECT 1 FROM public_request_leases AS lease WHERE lease.request_id = public_request_cache.request_id AND lease.owner_token = :owner))"
            removed = connection.execute(
                text("DELETE FROM public_request_cache WHERE " + condition),
                {"request_id": request_id, "owner": owner_token},
            )
            if removed.rowcount:
                if image_scope or len(request_id) == 36 or request_id.startswith("group-chat:"):
                    key = image_scope or "image-input:" + request_id.removeprefix("group-chat:")
                    connection.execute(text("""
                        DELETE FROM public_request_cache WHERE request_id IN (:key, :line) AND response_json=:source
                    """), {"key": key, "line": image_line or key, "source": _json({"source": request_id})})
                connection.execute(
                    text("DELETE FROM public_request_blocks WHERE request_id = :request_id"),
                    {"request_id": request_id},
                )
                connection.execute(
                    text("DELETE FROM public_request_leases WHERE request_id = :request_id"),
                    {"request_id": request_id},
                )

    def request_result(self, request_id: str, subject_hash: str) -> dict[str, Any] | None:
        """Return a still-live terminal result owned by this anonymous subject."""

        if not request_id:
            return None
        now = _utcnow()
        with self.begin() as connection:
            row = (
                connection.execute(
                    text(
                        """
                    SELECT response_json FROM public_request_cache
                    WHERE request_id = :request_id
                      AND subject_hash = :subject_hash
                      AND status = 'completed'
                      AND expires_at > :now
                    """
                    ),
                    {"request_id": request_id, "subject_hash": subject_hash, "now": now},
                )
                .mappings()
                .first()
            )
        if not row or not row["response_json"]:
            return None
        try:
            payload = json.loads(row["response_json"])
        except (TypeError, json.JSONDecodeError):
            return None
        return payload if isinstance(payload, dict) else None

    def lookup_request(
        self, request_id: str, subject_hash: str, request_hash: str, *,
        image_binding: tuple[str, str] | None = None,
    ) -> tuple[str, dict[str, Any] | None]:
        """Reconcile an existing UUID without claiming, deleting, or generating.

        In particular, a completed cache entry that expired ten minutes ago
        must not be recreated by a recovery request. Ownership and its exact
        business snapshot are checked even on this read-only path.
        """
        with self.begin() as connection:
            row = connection.execute(text("""
                SELECT cache.subject_hash, cache.request_hash, cache.status,
                       cache.response_json, cache.expires_at, lease.lease_expires_at
                FROM public_request_cache AS cache
                LEFT JOIN public_request_leases AS lease ON lease.request_id = cache.request_id
                WHERE cache.request_id = :request_id
            """), {"request_id": request_id}).mappings().first()
            if row and not self._matches_image(connection, request_id, subject_hash, image_binding, _utcnow()):
                return "conflict", None
        if not row:
            return "missing", None
        if row["subject_hash"] != subject_hash or row["request_hash"] != request_hash:
            return "conflict", None

        def expired(value: Any) -> bool:
            if value is None:
                return False
            parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed <= _utcnow()

        if expired(row["expires_at"]):
            return "missing", None
        if row["status"] == "completed" and row["response_json"]:
            try:
                response = json.loads(row["response_json"])
            except (ValueError, TypeError):
                return "missing", None
            return ("completed", response) if isinstance(response, dict) else ("missing", None)
        if row["status"] == "processing" and request_id.startswith("group-chat:") and row["response_json"]:
            document=json.loads(row["response_json"])
            if document.get("delivery_version")==2:
                return ("completed" if expired(row["lease_expires_at"]) else "processing"),document
        if row["status"] == "processing" and expired(row["lease_expires_at"]):
            return "completed", {
                "request_id": request_id, "terminal_error": "generation_interrupted",
                "answer": "", "content_blocks": [],
            }
        return "processing", None

    def verification_required(self, subject_hash: str, purpose: str) -> bool:
        now = _utcnow()
        with self.begin() as connection:
            value = connection.execute(
                text(
                    """
                    SELECT 1 FROM public_verification
                    WHERE subject_hash = :subject_hash AND purpose = :purpose AND expires_at > :now
                    """
                ),
                {"subject_hash": subject_hash, "purpose": purpose, "now": now},
            ).first()
        return value is None

    def mark_verified(
        self, subject_hash: str, purpose: str, lifetime: timedelta = timedelta(days=30)
    ) -> None:
        now = _utcnow()
        with self.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO public_verification (subject_hash, purpose, verified_at, expires_at)
                    VALUES (:subject_hash, :purpose, :verified_at, :expires_at)
                    ON CONFLICT (subject_hash, purpose)
                    DO UPDATE SET verified_at = excluded.verified_at, expires_at = excluded.expires_at
                    """
                ),
                {
                    "subject_hash": subject_hash,
                    "purpose": purpose,
                    "verified_at": now,
                    "expires_at": now + lifetime,
                },
            )

    def record_feedback_attempt(self, subject_hash: str, ip_fingerprint: str) -> dict[str, int]:
        now = _utcnow()
        subject_cutoff = now - timedelta(minutes=10)
        day_cutoff = now.replace(hour=0, minute=0, second=0, microsecond=0)
        with self.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO public_feedback_attempt
                        (attempt_id, subject_hash, ip_fingerprint, attempted_at)
                    VALUES (:attempt_id, :subject_hash, :ip_fingerprint, :attempted_at)
                    """
                ),
                {
                    "attempt_id": str(secrets.token_hex(16)),
                    "subject_hash": subject_hash,
                    "ip_fingerprint": ip_fingerprint,
                    "attempted_at": now,
                },
            )
            subject_attempts = int(
                connection.execute(
                    text(
                        """
                        SELECT count(*) FROM public_feedback_attempt
                        WHERE subject_hash = :subject_hash AND attempted_at >= :cutoff
                        """
                    ),
                    {"subject_hash": subject_hash, "cutoff": subject_cutoff},
                ).scalar_one()
            )
            identities = int(
                connection.execute(
                    text(
                        """
                        SELECT count(DISTINCT subject_hash) FROM public_feedback_attempt
                        WHERE ip_fingerprint = :ip_fingerprint AND attempted_at >= :cutoff
                        """
                    ),
                    {"ip_fingerprint": ip_fingerprint, "cutoff": day_cutoff},
                ).scalar_one()
            )
        return {"subject_attempts": subject_attempts, "ip_identities": identities}

    def insert_feedback(
        self,
        *,
        subject_hash: str,
        ip_fingerprint: str,
        body_text: str,
        context: dict[str, Any],
        qq_cipher: str | None,
    ) -> str:
        now = _utcnow()
        content_hash = hashlib.sha256(normalized_text_for_hash(body_text).encode()).hexdigest()
        public_code = "snow-" + secrets.token_urlsafe(12).replace("_", "").replace("-", "")[:16]
        feedback_id = secrets.token_hex(16)
        with self.begin() as connection:
            try:
                if connection.dialect.name == "postgresql":
                    # Serialize equivalent feedback checks without retaining
                    # a raw address or relying on a permanent unique index.
                    lock_digest = hashlib.sha256(
                        f"{subject_hash}\x1f{ip_fingerprint}\x1f{content_hash}".encode()
                    ).digest()[:8]
                    lock_key = int.from_bytes(lock_digest, "big", signed=True)
                    connection.execute(
                        text("SELECT pg_advisory_xact_lock(:lock_key)"),
                        {"lock_key": lock_key},
                    )
                duplicate = connection.execute(
                    text(
                        """
                        SELECT 1 FROM public_feedback_dedupe
                        WHERE expires_at > :now
                          AND content_hash = :content_hash
                          AND (subject_hash = :subject_hash OR ip_fingerprint = :ip_fingerprint)
                        LIMIT 1
                        """
                    ),
                    {
                        "now": now,
                        "content_hash": content_hash,
                        "subject_hash": subject_hash,
                        "ip_fingerprint": ip_fingerprint,
                    },
                ).first()
                if duplicate:
                    raise DuplicateFeedback("duplicate feedback")
                connection.execute(
                    text(
                        """
                        INSERT INTO public_feedback
                            (feedback_id, public_code, subject_hash, content_hash,
                             body_text, context_json, qq_cipher, created_at, expires_at)
                        VALUES
                            (:feedback_id, :public_code, :subject_hash, :content_hash,
                             :body_text, :context_json, :qq_cipher, :created_at, :expires_at)
                        """
                    ),
                    {
                        "feedback_id": feedback_id,
                        "public_code": public_code,
                        "subject_hash": subject_hash,
                        "content_hash": content_hash,
                        "body_text": body_text,
                        "context_json": _json(context),
                        "qq_cipher": qq_cipher,
                        "created_at": now,
                        "expires_at": now + timedelta(days=30),
                    },
                )
                connection.execute(
                    text(
                        """
                        INSERT INTO public_feedback_email_outbox
                            (outbox_id, feedback_id, status, attempt_count,
                             next_attempt_at, created_at, expires_at)
                        VALUES
                            (:outbox_id, :feedback_id, 'pending', 0,
                             :next_attempt_at, :created_at, :expires_at)
                        ON CONFLICT (feedback_id) DO NOTHING
                        """
                    ),
                    {
                        "outbox_id": secrets.token_hex(18),
                        "feedback_id": feedback_id,
                        "next_attempt_at": now,
                        "created_at": now,
                        "expires_at": now + timedelta(days=30),
                    },
                )
                connection.execute(
                    text(
                        """
                        INSERT INTO public_feedback_dedupe
                            (dedupe_id, subject_hash, ip_fingerprint, content_hash, created_at, expires_at)
                        VALUES
                            (:dedupe_id, :subject_hash, :ip_fingerprint, :content_hash, :created_at, :expires_at)
                        """
                    ),
                    {
                        "dedupe_id": secrets.token_hex(32),
                        "subject_hash": subject_hash,
                        "ip_fingerprint": ip_fingerprint,
                        "content_hash": content_hash,
                        "created_at": now,
                        "expires_at": now + timedelta(hours=24),
                    },
                )
            except DuplicateFeedback:
                raise
            except Exception as exc:
                message = str(exc).casefold()
                if "unique" in message or "duplicate" in message:
                    raise DuplicateFeedback("duplicate feedback") from exc
                raise
        return public_code

    def claim_feedback_email(self, limit: int = 10) -> list[dict[str, Any]]:
        """Claim due mail rows with only the fields used by the email worker.

        The worker needs the submitted feedback body and encrypted optional QQ
        contact to render the operator notification.  Conversation context,
        diagnostics and other request state remain excluded from this query.
        """

        now = _utcnow()
        locked_until = now + timedelta(minutes=10)
        with self.begin() as connection:
            rows = (
                connection.execute(
                    text(
                        """
                    SELECT o.outbox_id, o.feedback_id, o.attempt_count,
                           f.public_code, f.created_at, f.body_text, f.qq_cipher
                    FROM public_feedback_email_outbox o
                    JOIN public_feedback f ON f.feedback_id = o.feedback_id
                    WHERE f.expires_at > :now
                      AND (
                        (o.status IN ('pending', 'retry') AND o.next_attempt_at <= :now)
                        OR (o.status = 'sending' AND o.locked_until <= :now)
                      )
                    ORDER BY o.next_attempt_at ASC
                    LIMIT :limit
                    """
                    ),
                    {"now": now, "limit": max(1, min(int(limit), 50))},
                )
                .mappings()
                .all()
            )
            claimed: list[dict[str, Any]] = []
            for row in rows:
                updated = connection.execute(
                    text(
                        """
                        UPDATE public_feedback_email_outbox
                        SET status = 'sending', attempt_count = attempt_count + 1,
                            locked_until = :locked_until
                        WHERE outbox_id = :outbox_id
                          AND (
                            (status IN ('pending', 'retry') AND next_attempt_at <= :now)
                            OR (status = 'sending' AND locked_until <= :now)
                          )
                        """
                    ),
                    {"outbox_id": row["outbox_id"], "now": now, "locked_until": locked_until},
                )
                if int(updated.rowcount or 0) != 1:
                    continue
                item = dict(row)
                item["attempt_count"] = int(row["attempt_count"] or 0) + 1
                claimed.append(item)
            return claimed

    def mark_feedback_email_sent(self, outbox_id: str) -> None:
        now = _utcnow()
        with self.begin() as connection:
            connection.execute(
                text(
                    """
                    UPDATE public_feedback_email_outbox
                    SET status = 'sent', sent_at = :sent_at, locked_until = NULL,
                        last_error_code = NULL
                    WHERE outbox_id = :outbox_id
                    """
                ),
                {"outbox_id": outbox_id, "sent_at": now},
            )

    def mark_feedback_email_retry(
        self,
        outbox_id: str,
        error_code: str,
        *,
        delay_seconds: int,
    ) -> None:
        now = _utcnow()
        with self.begin() as connection:
            connection.execute(
                text(
                    """
                    UPDATE public_feedback_email_outbox
                    SET status = 'retry', next_attempt_at = :next_attempt_at,
                        locked_until = NULL, last_error_code = :last_error_code
                    WHERE outbox_id = :outbox_id
                    """
                ),
                {
                    "outbox_id": outbox_id,
                    "next_attempt_at": now + timedelta(seconds=max(30, min(delay_seconds, 86400))),
                    "last_error_code": str(error_code or "mail_send_failed")[:120],
                },
            )

    def feedback_email_status(self) -> dict[str, int]:
        with self.begin() as connection:
            rows = (
                connection.execute(
                    text("SELECT status, count(*) AS count FROM public_feedback_email_outbox GROUP BY status")
                )
                .mappings()
                .all()
            )
        return {str(row["status"]): int(row["count"] or 0) for row in rows}

    def queue_feedback_email(self, identifier: str, *, force: bool = False) -> dict[str, Any] | None:
        """Queue one feedback email by feedback ID or public receipt code.

        The operation is intentionally idempotent while a delivery is pending.
        A sent receipt is only queued again when an explicitly authenticated
        operator requests ``force``; the mailer still receives receipt fields
        only and never reads feedback context or diagnostics.
        """

        identifier = str(identifier or "").strip()
        if not identifier:
            return None
        now = _utcnow()
        with self.begin() as connection:
            row = connection.execute(
                text(
                    """
                    SELECT f.feedback_id, f.public_code, f.created_at,
                           o.outbox_id, o.status, o.next_attempt_at, o.sent_at
                    FROM public_feedback f
                    LEFT JOIN public_feedback_email_outbox o ON o.feedback_id = f.feedback_id
                    WHERE f.feedback_id = :identifier OR f.public_code = :identifier
                    LIMIT 1
                    """
                ),
                {"identifier": identifier},
            ).mappings().first()
            if not row:
                return None

            outbox_id = str(row["outbox_id"] or "")
            status = str(row["status"] or "")
            queued = False
            if not outbox_id:
                outbox_id = secrets.token_hex(18)
                connection.execute(
                    text(
                        """
                        INSERT INTO public_feedback_email_outbox
                            (outbox_id, feedback_id, status, attempt_count,
                             next_attempt_at, created_at, expires_at)
                        SELECT :outbox_id, feedback_id, 'pending', 0,
                               :now, :now, expires_at
                        FROM public_feedback
                        WHERE feedback_id = :feedback_id
                        ON CONFLICT (feedback_id) DO NOTHING
                        """
                    ),
                    {
                        "outbox_id": outbox_id,
                        "feedback_id": row["feedback_id"],
                        "now": now,
                    },
                )
                status = "pending"
                queued = True
            elif status == "sent" and force:
                updated = connection.execute(
                    text(
                        """
                        UPDATE public_feedback_email_outbox
                        SET status = 'pending', next_attempt_at = :now,
                            locked_until = NULL, last_error_code = NULL, sent_at = NULL
                        WHERE outbox_id = :outbox_id AND status = 'sent'
                        """
                    ),
                    {"outbox_id": outbox_id, "now": now},
                )
                queued = int(updated.rowcount or 0) == 1
                if queued:
                    status = "pending"

            return {
                "feedback_id": str(row["feedback_id"]),
                "public_code": str(row["public_code"]),
                "created_at": row["created_at"],
                "outbox_id": outbox_id,
                "email_status": status or "pending",
                "queued": queued,
            }

    def triage_feedback(
        self,
        identifier: str,
        status: str,
        note: str = "",
    ) -> dict[str, Any] | None:
        """Append an auditable resolution event for one public feedback row."""

        identifier = str(identifier or "").strip()
        status = str(status or "").strip()
        if status not in PUBLIC_FEEDBACK_TRIAGE_STATUSES:
            raise ValueError("unsupported feedback triage status")
        if not identifier:
            return None
        now = _utcnow()
        event_id = "public_feedback_triage_" + secrets.token_hex(24)
        with self.begin() as connection:
            row = connection.execute(
                text(
                    """
                    SELECT feedback_id, public_code
                    FROM public_feedback
                    WHERE feedback_id = :identifier OR public_code = :identifier
                    LIMIT 1
                    """
                ),
                {"identifier": identifier},
            ).mappings().first()
            if not row:
                return None
            connection.execute(
                text(
                    """
                    INSERT INTO public_feedback_triage
                        (event_id, feedback_id, status, note, created_at)
                    VALUES (:event_id, :feedback_id, :status, :note, :created_at)
                    """
                ),
                {
                    "event_id": event_id,
                    "feedback_id": row["feedback_id"],
                    "status": status,
                    "note": str(note or "").strip()[:2000],
                    "created_at": now,
                },
            )
        return {
            "event_id": event_id,
            "feedback_id": str(row["feedback_id"]),
            "public_code": str(row["public_code"]),
            "status": status,
            "note": str(note or "").strip()[:2000],
            "created_at": now,
        }

    def feedback_rows(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.begin() as connection:
            rows = (
                connection.execute(
                    text(
                        """
                    SELECT f.feedback_id, f.public_code, f.body_text, f.context_json,
                           f.qq_cipher, f.created_at, f.expires_at,
                           COALESCE(
                               (SELECT o.status
                                FROM public_feedback_email_outbox o
                                WHERE o.feedback_id = f.feedback_id),
                               'pending'
                           ) AS email_status,
                           COALESCE(
                               (SELECT t.status
                                FROM public_feedback_triage t
                                WHERE t.feedback_id = f.feedback_id
                                ORDER BY t.created_at DESC, t.event_id DESC
                                LIMIT 1),
                               'pending_triage'
                           ) AS resolution_status,
                           COALESCE(
                               (SELECT t.note
                                FROM public_feedback_triage t
                                WHERE t.feedback_id = f.feedback_id
                                ORDER BY t.created_at DESC, t.event_id DESC
                                LIMIT 1),
                               ''
                           ) AS resolution_note,
                           (SELECT t.created_at
                            FROM public_feedback_triage t
                            WHERE t.feedback_id = f.feedback_id
                            ORDER BY t.created_at DESC, t.event_id DESC
                            LIMIT 1) AS resolution_updated_at
                    FROM public_feedback f
                    ORDER BY f.created_at DESC LIMIT :limit
                    """
                    ),
                    {"limit": max(1, min(limit, 500))},
                )
                .mappings()
                .all()
            )
        return [
            {
                **dict(row),
                "context": json.loads(row["context_json"]),
                "context_json": None,
                "has_qq": bool(row["qq_cipher"]),
                "qq_cipher": row["qq_cipher"],
                "email_status": str(row["email_status"] or "pending"),
                "resolution_status": str(row["resolution_status"] or "pending_triage"),
                "resolution_note": str(row["resolution_note"] or ""),
                "resolution_updated_at": row["resolution_updated_at"],
            }
            for row in rows
        ]

    def cleanup(self) -> dict[str, int]:
        now = _utcnow()
        deleted: dict[str, int] = {}
        with self.begin() as connection:
            result = connection.execute(
                text(
                    "DELETE FROM public_request_blocks WHERE request_id IN "
                    "(SELECT request_id FROM public_request_cache WHERE expires_at <= :now)"
                ),
                {"now": now},
            )
            deleted["public_request_blocks"] = max(0, int(result.rowcount or 0))
            connection.execute(
                text(
                    "DELETE FROM public_request_leases WHERE request_id IN (SELECT request_id FROM public_request_cache WHERE expires_at <= :now)"
                ),
                {"now": now},
            )
            for table, column in (
                ("public_feedback", "expires_at"),
                ("public_request_cache", "expires_at"),
                ("public_rate_limit", "expires_at"),
                ("public_verification", "expires_at"),
                ("public_feedback_dedupe", "expires_at"),
                ("public_feedback_email_outbox", "expires_at"),
                ("public_proactive_attempt", "expires_at"),
                ("public_proactive_day", "expires_at"),
                ("public_rendezvous_authority", "expires_at"),
                ("public_credential_revocation", "expires_at"),
                ("public_voice_survey_response", "expires_at"),
            ):
                result = connection.execute(text(f"DELETE FROM {table} WHERE {column} <= :now"), {"now": now})
                deleted[table] = max(0, int(result.rowcount or 0))
            result = connection.execute(
                text("DELETE FROM public_feedback_attempt WHERE attempted_at <= :cutoff"),
                {"cutoff": now.replace(hour=0, minute=0, second=0, microsecond=0)},
            )
            deleted["public_feedback_attempt"] = max(0, int(result.rowcount or 0))
        return deleted
