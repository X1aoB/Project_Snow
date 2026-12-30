"""Cross-account races and all store tests under the PostgreSQL API role."""
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.snow_app.world_circle import contracts as api
from backend.snow_app.world_circle import moderation, penalties, store
from backend.snow_app.world_circle.admin import review
from backend.snow_app.world_circle.retention import purge
from backend.snow_app.world_circle.store import Square
from tests.test_accounts_store import accounts, clock  # noqa: F401
from tests.test_accounts_sync_postgres import database, engine  # noqa: F401
from tests.test_world_retention import (  # noqa: F401
    near_expiry,
    test_deadline_closes_pending_cases_and_preserves_only_sanctions,
    test_expiry_during_write_wait_and_maintenance_rollback,
    test_root_deadline_applies_to_late_activity_pages_blocks_and_replays,
)
from tests.test_world_store import (  # noqa: F401
    Player,
    decide,
    players,
    refused,
    rid,
    test_authorization_versions_filter_and_publication_receipts,
    test_blocks_cover_ancestors_counts_likes_and_read_batches,
    test_expiry_during_write_admission_rolls_back_everything,
    test_limits_survive_deletion_and_failures_do_not_consume_requests,
    test_moderation_is_private_and_hides_whole_branch_until_restoration,
    test_new_categories_legacy_reason_rotation_and_private_context,
    test_penalties_are_case_scoped_and_appealable_even_after_deletion,
    test_same_name_same_time_replays_and_own_deletion,
    test_sealing_rotation_purge_and_reopen,
    test_swapped_text_fails_closed,
    test_unmute_persists_history_and_ancestor_deletion_awaits_appeal,
    world_terms,
)

pytestmark = pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="TEST_POSTGRES_URL required")


def race(*jobs):
    barrier = Barrier(len(jobs))

    def run(job):
        barrier.wait(timeout=10)
        try:
            return job()
        except HTTPException as error:
            return error.detail["code"]

    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        return list(pool.map(run, jobs))


def test_concurrent_profiles_replays_reactions_and_capacity(accounts, monkeypatch):  # noqa: F811
    a, device = Player(accounts, nickname=None), Player(accounts, nickname=None)
    profile = api.Profile(nickname="同名")
    first, second = race(lambda: a(Square.profile, profile), lambda: device(Square.profile, profile))
    assert first["me"] == second["me"]
    b, c = Player(accounts, "second"), Player(accounts, "third", "合成")
    ask = api.Post(request_id=rid(), text="双设备并发")
    one, two = race(lambda: a(Square.publish, ask), lambda: device(Square.publish, ask))
    assert one["post"] == two["post"] and one["idempotent_replay"] != two["idempotent_replay"]
    post = one["post"]["post_id"]
    reactions = race(lambda: a.like(post), lambda: device.like(post),
                     lambda: b.like(post), lambda: c.like(post))
    assert max(r["like_count"] for r in reactions) == 3
    assert a.tree(post)["like_count"] == 3 and a(Square.notifications)["unread"] == 2
    monkeypatch.setattr(store, "COMMENT_LIMIT", 2)
    entries = race(lambda: a.comment(post), lambda: b.comment(post), lambda: c.comment(post))
    assert entries.count("world_comments_full") == 1
    assert a.tree(post)["comment_count"] == 2


def test_concurrent_latest_posts_reports_and_exclusive_decisions(accounts):  # noqa: F811
    a, b, c = players(accounts)
    posts = race(a.post, b.post, c.post)
    page = a(Square.feed, api.Page(limit=1))
    ids = [page["items"][0]["post_id"]]
    while page["next_before"]:
        page = a(Square.feed, api.Page(limit=1, before=page["next_before"]))
        ids.append(page["items"][0]["post_id"])
    assert sorted(ids) == sorted(posts)
    target = api.Report(post_id=posts[0], reason="other", text="同时举报")
    cases = race(lambda: b(moderation.report, target), lambda: c(moderation.report, target))
    case = cases[0]["case_id"]
    assert case == cases[1]["case_id"]
    assert review(accounts, moderation.queue, api.Queue())["items"][0]["report_count"] == 2

    def decide(action):
        return review(accounts, moderation.decide, api.Decision(action=action, case_id=case, text="审核"))

    winners = race(lambda: decide("remove"), lambda: decide("dismiss"))
    assert winners.count("world_case_conflict") == 1
    state = b(moderation.cases)["items"][0]["status"]
    assert {"status": state, "case_id": case} in winners
    assert (posts[0] in [p["post_id"] for p in c(Square.feed)["items"]]) == (state == "dismissed")


def test_block_delete_and_interaction_races_do_not_reveal_hidden_targets(accounts):  # noqa: F811
    a, b, c = players(accounts)
    post = a.post()
    result = race(lambda: a.block(b), lambda: b.like(post), lambda: b.comment(post), lambda: c.like(post))
    assert result[0]["blocked"] and result[-1]["liked"]
    refused(404, "world_entry_missing", b.tree, post)
    assert a.tree(post)["comment_count"] == 0 and a.tree(post)["like_count"] == 1
    assert [n["actor"] for n in a(Square.notifications)["items"]] == [c.me]
    result = race(lambda: a(Square.delete, api.Target(post_id=post)), lambda: c.comment(post))
    assert result[0]["deleted"]
    refused(404, "world_entry_missing", c.tree, post)
    assert a(Square.notifications)["unread"] == 0


def test_one_winning_penalty_one_appeal_and_one_alert_per_event(accounts, engine):  # noqa: F811
    a, b, _ = players(accounts)
    post = a.post()
    report = api.Report(post_id=post, reason="sexual")
    result = race(lambda: b(moderation.report, report), lambda: b(moderation.report, report))
    case = result[0]["case_id"]
    assert result[1]["case_id"] == case
    decisions = race(lambda: decide(accounts, case, "mute_7d"),
                     lambda: decide(accounts, case, "mute_forever"))
    assert decisions.count("world_case_conflict") == 1
    assert a(Square.feed)["violation_count"] == 1 and a(Square.feed)["mute"]
    appeal = api.Appeal(case_id=case, text="合成复核请求")
    first, second = race(lambda: a(moderation.appeal, appeal), lambda: a(moderation.appeal, appeal))
    assert first == second
    with engine.connect() as db:
        assert sorted(db.execute(text("SELECT kind FROM acct_world_email_outbox")).scalars()) == [
            "appeal", "report"]
    wins = race(lambda: decide(accounts, case, "restore"), lambda: decide(accounts, case, "uphold"))
    assert wins.count("world_case_conflict") == 1
    assert a(Square.feed)["violation_count"] == int(bool(a(Square.feed)["mute"]))


def test_purge_skips_active_writes_and_does_not_need_the_cursor(accounts, clock, engine):  # noqa: F811
    a, b, _ = players(accounts)
    first, second, idle = a.post(), a.post(), a.post()
    comment = b.comment(first)
    case = b(moderation.report, api.Report(post_id=second, reason="other"))["case_id"]
    a, _, _ = near_expiry(accounts, clock, accounts.now_ms())
    with engine.begin() as active:
        tx = Square(active, accounts, a.session, write=True)
        tx.target(first, comment)
        penalties.pin_live_case(tx, case)
        clock.pass_time(milliseconds=1)
        with engine.begin() as worker:
            assert purge(worker, accounts.now_ms(), 10) == 1
            remaining = set(worker.execute(text("SELECT entry_id FROM acct_world_entry")).scalars())
            assert idle not in remaining and remaining == {first, second, comment}
    with engine.begin() as worker:
        assert purge(worker, accounts.now_ms(), 10) == 2
        assert purge(worker, accounts.now_ms(), 10) == 0
