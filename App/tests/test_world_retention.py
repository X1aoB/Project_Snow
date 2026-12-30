"""Synthetic server-clock cutovers, run on SQLite and under the PostgreSQL API role."""
import pytest
from sqlalchemy import event, text

from backend.snow_app.world_circle import contracts as api
from backend.snow_app.world_circle import moderation, store
from backend.snow_app.world_circle.admin import review
from backend.snow_app.world_circle.retention import purge
from backend.snow_app.world_circle.store import Square
from tests.test_accounts_store import accounts, clock, engine  # noqa: F401
from tests.test_world_store import decide, players, refused, rid, world_terms  # noqa: F401

WINDOW = 30 * 24 * 60 * 60 * 1000


def near_expiry(accounts, clock, created_ms):  # noqa: F811
    # Refresh logins before their own expiration. Keep exactly one millisecond
    # available to post a reply, file a report or read a page.
    clock.pass_time(days=29)
    fresh = players(accounts)
    clock.pass_time(milliseconds=created_ms + WINDOW - 1 - accounts.now_ms())
    return fresh


def test_root_deadline_applies_to_late_activity_pages_blocks_and_replays(
        accounts, clock, engine, monkeypatch):  # noqa: F811
    a, _, _ = players(accounts)
    legacy = api.Post(request_id=rid(), text="旧版无标题")
    old = a(Square.publish, legacy)["post"]
    request = api.Post(request_id=rid(), title="单独标题", text="合成原文")
    first = a(Square.publish, request)
    root, started = first["post"]["post_id"], first["server_ms"]
    deadline = started + WINDOW
    assert first["post"]["expires_ms"] == old["expires_ms"] == deadline
    a, b, c = near_expiry(accounts, clock, started)
    direct = api.Comment(post_id=root, request_id=rid(), text="末秒评论")
    comment = b(Square.publish, direct)["post"]["comments"][0]["comment_id"]
    reply = c.comment(root, comment)
    c.like(root)
    b.like(root, reply)
    assert a.tree(root)["expires_ms"] == deadline
    assert b(Square.publish, direct)["idempotent_replay"]
    assert b(Square.notifications)["unread"] == c(Square.notifications)["unread"] == 1
    fresh = a.post("未到期")
    b.like(fresh)
    first_page = c(Square.feed, api.Page(limit=1))
    assert first_page["server_ms"] == deadline - 1
    assert first_page["items"][0]["post_id"] == fresh
    older = api.Page(before=first_page["next_before"])
    assert len(c(Square.feed, older)["items"]) == 2
    inbox = a(Square.notifications, api.Page(limit=1))
    more = api.Page(before=inbox["next_before"])
    valid = inbox["items"][0]["notification_id"]
    stale = a(Square.notifications, more)["items"]
    assert len(stale) == 2 and all(n["expires_ms"] == deadline for n in stale)
    with engine.begin() as db:
        assert purge(db, accounts.now_ms(), 5) == 0
    a.block(b)

    clock.pass_time(milliseconds=1)
    assert a(Square.blocks)["items"] == [b.me]
    assert a.block(b, False)["unread"] == 1
    assert c(Square.feed)["server_ms"] == deadline
    assert [item["post_id"] for item in c(Square.feed)["items"]] == [fresh]
    assert not c(Square.feed, older)["items"] and not a(Square.notifications, more)["items"]
    assert b(Square.rules)["unread"] == c(Square.notifications)["unread"] == 0
    refused(404, "world_notification_missing", a, Square.read,
            api.Read(notification_ids=[valid, stale[0]["notification_id"]]))
    assert a(Square.notifications)["unread"] == 1  # mixed batch rolled back
    for operation, args in [
        (a.tree, (root,)), (c.like, (root,)), (b.like, (root, reply, False)),
        (b.comment, (root,)), (c.comment, (root, comment)),
        (a, (Square.delete, api.Target(post_id=root))),
        (b, (Square.delete, api.Target(post_id=root, comment_id=comment))),
        (c, (moderation.report, api.Report(post_id=root, comment_id=comment, reason="spam"))),
        (a, (Square.publish, legacy)), (a, (Square.publish, request)), (b, (Square.publish, direct)),
    ]:
        refused(404, "world_entry_missing", operation, *args)
    refused(409, "request_id_conflict", a, Square.publish, legacy.model_copy(update={"text": "变化"}))
    monkeypatch.setattr(store, "POST_LIMIT", 2)
    recent = a.post("无需等待低峰清理")
    refused(409, "world_posts_full", a.post)

    with engine.begin() as db:
        roots = sorted((old["post_id"], root))
        assert db.execute(text("SELECT COUNT(*) FROM acct_world_entry")).scalar_one() == 6
        assert purge(db, deadline, 0) == 0
        assert purge(db, deadline, 1) == 1
        assert db.execute(text("SELECT entry_id FROM acct_world_entry WHERE created_ms=:stamp"),
                          {"stamp": started}).scalars().all() == [roots[1]]
        assert purge(db, deadline, 5) == 1 and purge(db, deadline, 5) == 0
        assert set(db.execute(text("SELECT entry_id FROM acct_world_entry")).scalars()) == {fresh, recent}
        for name, count in (("title", 0), ("path", 2), ("notice", 1), ("like", 1)):
            assert db.execute(text(f"SELECT COUNT(*) FROM acct_world_{name}")).scalar_one() == count
    assert b.tree(fresh)["liked"] and a(Square.notifications)["unread"] == 1
    for owner, payload in ((a, legacy), (a, request), (b, direct)):
        refused(404, "world_entry_missing", owner, Square.publish, payload)


@pytest.mark.parametrize("purge_first", [False, True])
def test_deadline_closes_pending_cases_and_preserves_only_sanctions(
        accounts, clock, engine, purge_first):  # noqa: F811
    a, _, _ = players(accounts)
    item = a(Square.publish, api.Post(request_id=rid(), title="过期标题", text="过期正文"))["post"]
    root = item["post_id"]
    a, b, c = near_expiry(accounts, clock, item["created_ms"])
    comment = b.comment(root)
    pending = c(moderation.report, api.Report(post_id=root, text="未处理说明", reason="politics"))["case_id"]
    report = api.Report(post_id=root, comment_id=comment, text="已处理说明", reason="illegal")
    case = c(moderation.report, report)["case_id"]
    decide(accounts, case, "mute_30d")
    until = accounts.now_ms() + WINDOW
    queue = review(accounts, moderation.queue, api.Queue(limit=1))
    assert queue["server_ms"] == item["expires_ms"] - 1
    assert queue["items"][0]["expires_ms"] == item["expires_ms"]
    assert c(moderation.cases)["items"][0]["expires_ms"] == item["expires_ms"]
    assert review(accounts, moderation.reports, api.ReportPage(case_id=pending))["items"]

    clock.pass_time(milliseconds=1)
    assert not c(moderation.cases)["items"] and not a(moderation.cases)["items"]
    assert not review(accounts, moderation.queue, api.Queue(before=queue["next_before"]))["items"]
    assert not review(accounts, moderation.queue, api.Queue(status="pending"))["items"]
    refused(404, "world_case_missing", decide, accounts, pending, "warn")
    refused(404, "world_entry_missing", c, moderation.report, report)
    for case_id in (case, pending):
        refused(404, "world_case_missing", review, accounts, moderation.reports,
                api.ReportPage(case_id=case_id))

    def remove_expired():
        with engine.begin() as db:
            assert purge(db, accounts.now_ms(), 10) == 1
            for name in ("entry", "title", "path", "case", "report", "category",
                         "report_category", "notice"):
                assert not db.execute(text(f"SELECT 1 FROM acct_world_{name}")).first()
            assert db.execute(text("SELECT case_id FROM acct_world_penalty")).scalar_one() == case

    if purge_first:
        remove_expired()
    archived = review(accounts, moderation.queue, api.Queue())["items"]
    assert len(archived) == 1
    only = archived[0]
    assert only["case_id"] == case and only["deleted"] and only["expires_ms"] is None
    assert not only["title"] and only["text"] is None and not only["context"]
    assert not only["report_count"] and not only["reports"] and only["next_offset"] is None
    assert all(secret not in str(only) for secret in ("过期标题", "过期正文", "合成广场回复", "已处理说明"))
    assert b(Square.feed)["mute"]["until_ms"] == until and b(Square.rules)["violation_count"] == 1
    assert b(moderation.cases)["items"][0]["can_appeal"]
    refused(403, "world_muted", b.post)
    appeal = api.Appeal(case_id=case, text="请复核处罚")
    refused(404, "world_case_missing", c, moderation.appeal, appeal)
    assert b(moderation.appeal, appeal) == b(moderation.appeal, appeal)
    assert not b(Square.feed)["mute"]["can_appeal"]
    assert review(accounts, moderation.queue, api.Queue(status="appealing"))["items"][0]["deleted"]
    assert decide(accounts, case, "restore")["status"] == "restored"
    assert b(Square.feed)["mute"] is None and b(Square.rules)["violation_count"] == 0
    refused(404, "world_entry_missing", c.tree, root)
    if not purge_first:
        remove_expired()
    assert b(moderation.cases)["items"][0]["status"] == "restored"
    assert b(Square.feed)["mute"] is None and not b(Square.feed)["items"]
    refused(404, "world_entry_missing", b.tree, root)


def test_expiry_during_write_wait_and_maintenance_rollback(accounts, clock, engine):  # noqa: F811
    a, _, _ = players(accounts)
    root = a.post()
    a, b, _ = near_expiry(accounts, clock, accounts.now_ms())

    def advance(_db, _cursor, sql, _params, _context, _many):
        if "INSERT INTO acct_world_cursor" in sql:
            clock.pass_time(milliseconds=1)

    event.listen(engine, "before_cursor_execute", advance)
    try:
        refused(404, "world_entry_missing", b.comment, root)
    finally:
        event.remove(engine, "before_cursor_execute", advance)
    with engine.connect() as db:
        with pytest.raises(ValueError):
            purge(db, accounts.now_ms(), -1)
        assert purge(db, accounts.now_ms(), 1) == 1
        db.rollback()
        assert db.execute(text("SELECT entry_id FROM acct_world_entry")).scalar_one() == root
        assert not db.execute(text("SELECT 1 FROM acct_world_action WHERE operation='comment'")).first()
    refused(404, "world_entry_missing", a.tree, root)
