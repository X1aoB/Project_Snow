"""The 2.0.0 app and image-aware workers share unmodified public request tables."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import os
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.snow_app.public_store import PublicStore
from tests.test_group_postgres import legacy_package, migrate, signature
from tests.test_postgres_integration import database

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="disposable PostgreSQL required")
BASE = "7c649c56c3b25174531a0f1cc95f5dcc81dc2f0b"


@pytest.mark.parametrize("legacy_package", [BASE], indirect=True)
def test_legacy_worker_can_still_recover_identical_image_snapshot_and_claim_text(database, legacy_package):
    migrate(database)
    before = signature(database)
    old = legacy_package.PublicStore("", engine=database)
    first, new, last = (str(uuid4()) for _ in range(3))
    assert old.claim_request(first, "owner", "old") == ("claimed", None)
    old.complete_request(first, {"answer": "synthetic"})
    current = PublicStore("", engine=database)
    assert current.lookup_request(first, "owner", "old") == ("completed", {"answer": "synthetic"})
    binding = ("image-input:" + new, "a" * 64)
    assert current.claim_request(new, "owner", "business", owner_token="worker", image_binding=binding)[0] == "claimed"
    reply = {"answer": "synthetic", "usage": {"provider_calls": 1}}
    current.complete_request(new, reply, owner_token="worker")
    rolled = legacy_package.PublicStore("", engine=database)
    assert rolled.lookup_request(new, "owner", "business") == ("completed", reply)
    assert rolled.lookup_request(new, "other", "business")[0] == "conflict"
    assert rolled.claim_request(last, "owner", "old-after")[0] == "claimed"
    rolled.complete_request(last, {"answer": "old again"})
    assert signature(database) == before


def test_concurrent_different_uploads_and_expired_snapshot_cannot_rebill(database):
    migrate(database)
    store = PublicStore("", engine=database)
    request = str(uuid4())
    key = "image-input:" + request

    def claim(index):
        return store.claim_request(request, "subject", "business", owner_token=str(index),
                                   image_binding=(key, str(index)))[0]

    with ThreadPoolExecutor(max_workers=5) as workers:
        states = list(workers.map(claim, range(5)))
    assert states.count("claimed") == 1 and states.count("conflict") == 4
    winner = str(states.index("claimed"))
    assert store.lookup_request(request, "subject", "business", image_binding=(key, winner))[0] == "processing"
    assert store.claim_request("group-chat:" + request, "subject", "other", owner_token="w",
                               image_binding=(key, "group"))[0] == "conflict"
    assert store.lookup_request("group-chat:" + request, "subject", "other")[0] == "missing"
    store.complete_request(request, {"usage": {"provider_calls": 1}}, owner_token=winner)
    with store.begin() as db:
        db.execute(text("UPDATE public_request_cache SET expires_at=:expired WHERE request_id=:rid"),
                   {"expired": datetime.now(UTC) - timedelta(seconds=1), "rid": request})
    assert store.lookup_request(request, "subject", "business")[0] == "missing"
    assert claim(int(winner)) == "conflict"
    assert store.claim_request(request, "subject", "business", owner_token=winner)[0] == "conflict"


def test_paid_checks_share_a_line_fence_and_unspent_reservations_can_be_released(database):
    migrate(database)
    store = PublicStore("", engine=database)
    scope = "image-scope:" + "a" * 64
    line = "image-line:" + "b" * 64
    checks = ["image-check:" + str(uuid4()) for _ in range(5)]

    def check(rid):
        return store.claim_request(rid, "subject", "selected", owner_token="test-owner",
                                   image_binding=(scope, "selected"), image_line=line)[0]

    with ThreadPoolExecutor(max_workers=5) as workers:
        states = list(workers.map(check, checks))
    assert states.count("claimed") == 1 and states.count("conflict") == 4
    winner = checks[states.index("claimed")]
    assert store.request_result(scope, "subject") == {"source": winner}
    assert store.request_result(line, "subject") == {"source": winner}
    store.release_request(winner, image_scope=scope, image_line=line, owner_token="test-owner")
    assert store.request_result(scope, "subject") is None
    assert store.request_result(line, "subject") is None
    assert check(winner) == "claimed"
    store.complete_request(winner, {"_image_scope": scope, "_image_line": line, "supported": False,
                                    "terminal_error": "image_check_uncertain"}, owner_token="test-owner")
    assert check(winner) == "completed"
    assert check("image-check:" + str(uuid4())) == "conflict"
    renewed = "image-scope:" + "c" * 64
    assert store.claim_request("image-check:" + str(uuid4()), "subject", "selected", owner_token="test-owner",
                               image_binding=(renewed, "selected"), image_line=line)[0] == "conflict"
    assert store.request_result(renewed, "subject") is None
