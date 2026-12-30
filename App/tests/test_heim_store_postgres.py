"""The private feed under the API role on PostgreSQL, including simultaneous device actions."""
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.snow_app.heim_circle import NOTICE, receipts, retention
from backend.snow_app.heim_circle import contracts as api
from backend.snow_app.heim_circle.store import Feed
from backend.snow_app.public_security import subject_hash
from backend.snow_app.public_store import PublicStore, RateLimitExceeded
from tests.test_accounts_store import accounts, clock  # noqa: F401
from tests.test_accounts_sync_postgres import database, engine, owner_engine  # noqa: F401
from tests.test_heim_store import (  # noqa: F401
    OTHER,
    ROLE,
    device,
    old_root,
    post,
    test_200_automatic_posts_protect_reacted_threads_and_keep_manual_capacity,
    test_closed_upkeep_holds_old_roots_without_giving_new_posts_extra_time,
    test_cursor_with_equal_times_and_replays_across_devices,
    test_first_read_keeps_old_characters_out_of_player_and_saved_lists,
    test_maintenance_rechecks_expiry_and_handles_old_unclassified_roots,
    test_nested_deletion_withdrawal_rotation_and_cooling_off,
    test_only_merged_player_likes_notify_and_withdrawals_preserve_read_state,
    test_permanent_favorites_have_independent_pagination_and_capacity,
    test_player_expiry_is_root_relative_and_cascades_notices_and_pending_work,
    test_swapped_ciphertexts_never_render_across_accounts,
    test_timeline_backfills_ties_deleted_cursor_and_optional_recent_comments,
)

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="TEST_POSTGRES_URL required")


def test_owner_cutover_is_race_safe_and_not_writable_by_the_api(engine, owner_engine):  # noqa: F811
    with engine.begin() as api_db:
        tables = (("acct_heim_grace", {"SELECT"}), ("acct_heim_legacy_post", {"SELECT", "INSERT"}))
        for name, allowed in tables:
            privileges = {priv for priv in ("SELECT", "UPDATE", "INSERT", "DELETE", "TRUNCATE")
                          if api_db.execute(text("SELECT has_table_privilege(current_user,:name,:priv)"),
                                            dict(name=name, priv=priv)).scalar_one()}
            assert privileges == allowed
        assert retention.grace_deadline(api_db) is None
    gate = Barrier(2)

    def activate(_):
        with owner_engine.begin() as db:
            gate.wait(timeout=10)
            return db.execute(text("""INSERT INTO acct_heim_grace (singleton,started_ms)
                VALUES (1, CEIL(EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::BIGINT)
                ON CONFLICT (singleton) DO NOTHING RETURNING started_ms""")).scalar_one_or_none()

    with ThreadPoolExecutor(max_workers=2) as pool:
        starts = list(pool.map(activate, (0, 1)))
    assert starts.count(None) == 1
    start = next(ms for ms in starts if ms)
    with engine.begin() as one, engine.begin() as two:
        assert retention.grace_deadline(one) == retention.grace_deadline(two) == start+retention.CHARACTER_MS


def test_legacy_save_at_the_deadline_wins_against_skip_locked_upkeep(
        accounts, engine, owner_engine):  # noqa: F811
    client = device(accounts)
    root = client(old_root, ROLE, 20*retention.CHARACTER_MS)
    with owner_engine.begin() as db:
        db.execute(text("INSERT INTO acct_heim_grace VALUES (1,:start)"),
                   dict(start=accounts.now_ms()-retention.CHARACTER_MS+1))
    end = accounts.now_ms()+1
    with engine.begin() as owner:
        owner.execute(text("SELECT account_id FROM acct_account WHERE account_id=:a FOR UPDATE"),
                      {"a": client.args[1].account_id})
        Feed(owner, accounts, client.args[1]).favorite(api.Favorite(post_id=root, favorite=True))
        with engine.begin() as maintenance:
            maintenance.execute(text("SET LOCAL lock_timeout = '1s'"))
            assert retention.purge(maintenance, end, 10, keys=accounts.keys) == 0
    with engine.begin() as maintenance:
        assert retention.purge(maintenance, end, 10, keys=accounts.keys) == 0
    assert client(Feed.tree, root)["favorite"]


def test_retention_skips_owner_while_a_favorite_is_being_saved(accounts, engine):  # noqa: F811
    client = device(accounts)
    other = device(accounts, "other@example.test")
    root = client(Feed.append, ROLE, "正在收藏")
    other(Feed.append, ROLE, "可清理")
    later = accounts.now_ms() + retention.CHARACTER_MS
    with engine.begin() as owner:
        owner.execute(text("SELECT account_id FROM acct_account WHERE account_id=:a FOR UPDATE"),
                      {"a": client.args[1].account_id})
        Feed(owner, accounts, client.args[1]).favorite(api.Favorite(post_id=root, favorite=True))
        with engine.begin() as maintenance:
            maintenance.execute(text("SET LOCAL lock_timeout = '1s'"))
            assert retention.purge(maintenance, later, 10, keys=accounts.keys) == 1
    with engine.begin() as maintenance:
        assert retention.purge(maintenance, later, 10, keys=accounts.keys) == 0
    assert client(Feed.tree, root)["favorite"]


def test_two_sessions_replay_and_racing_reactions_do_not_overwrite_each_other(accounts):  # noqa: F811
    clients = [device(accounts), device(accounts)]
    start, payload = Barrier(2), post()

    def write(index):
        start.wait(timeout=10)
        return clients[index](Feed.publish, payload)

    with ThreadPoolExecutor(max_workers=2) as pool:
        posts = list(pool.map(write, range(2)))
    assert sum(item["idempotent_replay"] for item in posts) == 1
    assert posts[0]["post"] == posts[1]["post"]
    post_id = posts[0]["post"]["post_id"]

    def react(index):
        start.wait(timeout=10)
        clients[index](lambda tx: tx.react(tx.target(post_id), (ROLE, OTHER)[index], True))

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(react, range(2)))
    result = clients[0](Feed.feed, api.Page())
    # Concurrent likes on the same player post share one notification.
    assert result["unread"] == 1 and result["items"][0]["liked_by"] == sorted((ROLE, OTHER))
    assert sorted(clients[0](Feed.notifications, api.Page())["items"][0]["liked_by"]) == sorted((ROLE, OTHER))


def invitation():
    return api.Generate(
        request_id=str(uuid4()), character_id=ROLE, model="synthetic", provider="openai",
        credential="synthetic-not-a-real-credential", accepted_cost_notice=True, notice_version=NOTICE,
    )


def test_concurrent_workers_share_one_invitation_and_only_its_session_can_settle(accounts, engine):  # noqa: F811
    browsers = [device(accounts), device(accounts)]
    outsider = device(accounts, "separate@example.test")
    workers = [PublicStore("", engine=engine), PublicStore("", engine=engine)]
    start, ask = Barrier(2), invitation()

    def reserve(index):
        start.wait(timeout=10)
        return browsers[index](receipts.reserve, ask, workers[index])

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = list(pool.map(reserve, range(2)))
    assert attempts.count((None, {})) == 1
    winner = attempts.index((None, {}))
    observer = 1 - winner
    previous, context = attempts[observer]
    assert previous["status"] == "pending" and previous["idempotent_replay"] and context is None
    with pytest.raises(HTTPException) as busy:
        browsers[observer](receipts.reserve, invitation(), workers[observer])
    assert busy.value.status_code == 429
    with engine.connect() as db:
        assert dict(db.execute(text("SELECT scope,count FROM public_rate_limit")).all()) == {
            "chat_hour": 1, "chat_day": 1,
        }
    # Same external ID, same actor, different account. No cached content from the first account.
    assert outsider(receipts.reserve, ask, workers[observer]) == (None, {})
    outcome = receipts.Outcome(
        "completed", receipts.cost(ask, calls=1), contribution=api.Contribution(text="合成")
    )
    with pytest.raises(HTTPException) as wrong_login:
        receipts.finish(accounts, browsers[observer].args[1], ask, outcome)
    assert wrong_login.value.status_code == 409
    result = receipts.finish(accounts, browsers[winner].args[1], ask, outcome)
    assert result["status"] == "completed" and result["post"]["text"] == "合成"
    assert outsider(receipts.lookup, ask)["status"] == "pending"
    assert outsider(Feed.feed, api.Page())["items"] == []
    assert browsers[observer](receipts.lookup, ask)["post"] == result["post"]
    with pytest.raises(HTTPException) as duplicate:
        receipts.finish(accounts, browsers[winner].args[1], ask, outcome)
    assert duplicate.value.status_code == 409
    assert browsers[observer](Feed.feed, api.Page())["unread"] == 0  # Character posts have no inbox event.


def test_refused_shared_quota_leaves_no_invitation_or_hourly_charge(accounts, engine):  # noqa: F811
    client, ask = device(accounts), invitation()
    store = PublicStore("", engine=engine)
    subject = subject_hash(client.args[1].subject_id)
    store.consume_limits(subject, [("chat_day", "day", 600)], now=accounts.now())
    with engine.begin() as db:
        db.execute(text("UPDATE public_rate_limit SET count=600 WHERE subject_hash=:s"), {"s": subject})
    with pytest.raises(RateLimitExceeded):
        client(receipts.reserve, ask, store)
    assert client(receipts.lookup, ask) is None
    with engine.connect() as db:
        assert db.execute(text("SELECT scope,count FROM public_rate_limit")).all() == [("chat_day", 600)]
