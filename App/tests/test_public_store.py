from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest import TestCase
from unittest.mock import patch

from sqlalchemy import text

from backend.snow_app.public_store import (
    SCHEMA_SQL,
    DuplicateFeedback,
    PublicStore,
    RateLimitExceeded,
)


class PublicStoreTests(TestCase):
    def setUp(self) -> None:
        self.store = PublicStore("sqlite+pysqlite:///:memory:")
        self.store.create_schema()

    def test_revocation_survives_cleanup_through_longest_retention_without_sliding(self):
        cutoff = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
        self.store.revoke_credentials("retained", revoked_before=cutoff)
        self.store.revoke_credentials("retained", revoked_before=cutoff - timedelta(days=10))
        for age in (8, 9, 30, 31):
            with patch("backend.snow_app.public_store._utcnow", return_value=cutoff + timedelta(days=age)):
                self.store.cleanup()
                self.assertEqual(self.store.credential_revoked_before("retained"), cutoff if age < 31 else None)

    def test_only_consent_pins_the_legacy_cutoff_and_never_rewinds_a_real_revocation(self):
        now = datetime(2026, 12, 1, tzinfo=UTC)
        until = now + timedelta(days=30)
        epoch = datetime(1970, 1, 1, tzinfo=UTC)
        self.assertEqual(self.store.pin_credential_cutoff("local", until), epoch)
        self.store.revoke_credentials("local", revoked_before=now)
        self.assertEqual(self.store.pin_credential_cutoff("local", now + timedelta(hours=2)), now)
        with patch("backend.snow_app.public_store._utcnow", return_value=until):
            self.store.cleanup()
            self.assertEqual(self.store.credential_revoked_before("local"), now)

    def test_rate_limit_failure_rolls_back_the_failed_increment(self) -> None:
        now = datetime(2026, 8, 14, 10, 0, tzinfo=UTC)
        self.store.consume_limits("subject", [("chat_hour", "hour", 1)], now=now)
        with self.assertRaises(RateLimitExceeded):
            self.store.consume_limits("subject", [("chat_hour", "hour", 1)], now=now)
        with self.store.begin() as connection:
            count = connection.execute(
                text("SELECT count FROM public_rate_limit WHERE subject_hash = 'subject'")
            ).scalar_one()
        self.assertEqual(count, 1)

    def test_rate_limit_reports_when_its_window_ends(self) -> None:
        now = datetime(2026, 10, 28, 4, 59, 55, tzinfo=UTC)
        for period, expected in (("hour", datetime(2026, 10, 28, 5, 0, tzinfo=UTC)),
                                 ("day", datetime(2026, 10, 29, 0, 0, tzinfo=UTC))):
            self.store.consume_limits("subject", [(f"chat_{period}", period, 1)], now=now)
            with self.assertRaises(RateLimitExceeded) as caught:
                self.store.consume_limits("subject", [(f"chat_{period}", period, 1)], now=now)
            self.assertEqual((caught.exception.scope, caught.exception.reset_at), (f"chat_{period}", expected))

    def test_request_cache_accepts_namespaced_idempotency_keys(self) -> None:
        self.assertIn("request_id VARCHAR(128) PRIMARY KEY", SCHEMA_SQL)
        request_id = "presence-transition:" + "a" * 36
        status, cached = self.store.claim_request(request_id, "subject", "hash")
        self.assertEqual(status, "claimed")
        self.assertIsNone(cached)

    def test_feedback_dedupe_does_not_persist_ip_in_feedback_row(self) -> None:
        self.store.insert_feedback(
            subject_hash="subject-a",
            ip_fingerprint="daily-fingerprint",
            body_text="反馈",
            context={},
            qq_cipher=None,
        )
        with self.store.begin() as connection:
            columns = {
                row[1] for row in connection.execute(text("PRAGMA table_info(public_feedback)")).all()
            }
        self.assertNotIn("ip_fingerprint", columns)
        with self.assertRaises(DuplicateFeedback):
            self.store.insert_feedback(
                subject_hash="subject-b",
                ip_fingerprint="daily-fingerprint",
                body_text="反馈",
                context={},
                qq_cipher=None,
            )
