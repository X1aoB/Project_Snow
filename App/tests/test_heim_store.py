"""Owner-scoped encrypted rows and deterministic cursors, using synthetic accounts."""
from functools import partial
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.snow_app.accounts.keys import KeyRing
from backend.snow_app.accounts.store import DAY_MS
from backend.snow_app.heim_circle import contracts as api
from backend.snow_app.heim_circle import retention
from backend.snow_app.heim_circle.store import Feed, transact
from backend.snow_app.mvp_policy import MVP_CHARACTERS
from tests.test_accounts_store import NEW_KEY, OLD_KEY, accounts, clock, engine, sign_up, stored_text  # noqa: F401

ROLE, OTHER = (item.character_id for item in MVP_CHARACTERS[:2])


@pytest.fixture
def owner_engine(engine):  # noqa: F811
    """SQLite has a single role. The PostgreSQL suite injects its separate owner."""
    return engine


def device(accounts, email="first@example.test"):  # noqa: F811
    session = accounts.resolve(sign_up(accounts, email).token)
    return partial(transact, accounts, session)


def post(prose="合成的海姆动态"):
    return api.Post(request_id=str(uuid4()), text=prose)


def test_cursor_with_equal_times_and_replays_across_devices(accounts):  # noqa: F811
    one, two, stranger = device(accounts), device(accounts), device(accounts, "second@example.test")
    requests = [post(str(index)) for index in range(4)]
    saved = [one(Feed.publish, payload)["post"] for payload in requests]
    assert two(Feed.publish, requests[0]) == {"post": saved[0], "unread": 0, "idempotent_replay": True,
                                             "server_ms": accounts.now_ms()}
    with pytest.raises(HTTPException) as conflict:
        two(Feed.publish, requests[0].model_copy(update={"text": "changed"}))
    assert conflict.value.status_code == 409
    page = two(Feed.feed, api.Page(limit=2))
    assert [item["text"] for item in page["items"]] == ["3", "2"]
    one(Feed.publish, post("4"))
    one(Feed.delete, api.Target(post_id=saved[2]["post_id"]))
    next_page = one(Feed.feed, api.Page(before=page["next_before"]))
    assert [item["text"] for item in next_page["items"]] == ["1", "0"] and next_page["next_before"] is None
    with pytest.raises(HTTPException) as missing:
        two(Feed.publish, requests[2])
    assert missing.value.status_code == 404
    assert stranger(Feed.feed, api.Page()) == {"items": [], "next_before": None, "unread": 0,
                                               "server_ms": accounts.now_ms()}
    assert stranger(Feed.publish, requests[0])["post"]["post_id"] != saved[0]["post_id"]


def test_nested_deletion_withdrawal_rotation_and_cooling_off(accounts, engine, clock):  # noqa: F811
    owner, stranger = device(accounts), device(accounts, "second@example.test")
    request = post()
    root = owner(Feed.publish, request)["post"]["post_id"]
    first = owner(Feed.append, ROLE, "合成的第一条评论", root)
    owner(Feed.append, OTHER, "合成的第二条评论", root, first)
    owner(Feed.append, OTHER, "独立的评论", root)
    owner(lambda tx: tx.react(tx.target(root, first), OTHER, True))
    owner(lambda tx: tx.react(tx.target(root, first), OTHER, True))
    # Only direct interactions with the player notify. Keep the nested
    # deletion/withdrawal coverage by addressing a real player comment.
    assert owner(Feed.notifications, api.Page())["unread"] == 2
    mine = owner(Feed.append, "", "合成的追问", root, first)
    owner(Feed.append, OTHER, "对玩家的回复", root, mine)
    owner(lambda tx: tx.react(tx.target(root, mine), OTHER, True))
    events = owner(Feed.notifications, api.Page())
    assert events["unread"] == 4
    assert [item["kind"] for item in events["items"]] == ["like", "reply", "comment", "comment"]
    raw = stored_text(engine, "acct_heim_")
    assert all(value not in raw for value in (ROLE, OTHER, request.text, "评论", "liked", "character_id"))
    foreign = stranger(Feed.append, "", "另一位", None)
    stranger(Feed.append, ROLE, "对另一位的回复", foreign)
    foreign_notice = stranger(Feed.notifications, api.Page())["items"][0]["notification_id"]
    with pytest.raises(HTTPException) as exc:
        owner(Feed.read, api.Read(notification_ids=[events["items"][1]["notification_id"], foreign_notice]))
    assert exc.value.status_code == 404 and owner(Feed.feed, api.Page())["unread"] == 4
    owner(lambda tx: tx.react(tx.target(root, first), OTHER, False))
    assert owner(Feed.notifications, api.Page())["unread"] == 4
    owner(lambda tx: tx.react(tx.target(root, mine), OTHER, False))
    assert owner(Feed.notifications, api.Page())["unread"] == 3
    owner(Feed.delete, api.Target(post_id=root, comment_id=first))
    assert owner(Feed.feed, api.Page())["items"][0]["comment_count"] == 1
    accounts.keys = KeyRing({**NEW_KEY, **OLD_KEY})
    assert accounts.reseal() > 0 and accounts.reseal() == 0
    accounts.keys = KeyRing(NEW_KEY)
    assert owner(Feed.publish, request)["idempotent_replay"]
    assert owner(Feed.notifications, api.Page())["unread"] == 1
    owner(Feed.delete, api.Target(post_id=root))
    assert owner(Feed.notifications, api.Page())["items"] == []
    account = stranger.args[1].account_id
    accounts.close(account)
    with pytest.raises(HTTPException):
        stranger(Feed.feed, api.Page())
    accounts.reopen(account)
    assert stranger(Feed.feed, api.Page())["items"][0]["post_id"] == foreign
    accounts.close(account)
    clock.pass_time(days=60)
    assert accounts.purge_due() == 1 and account not in stored_text(engine, "acct_heim_")


def test_swapped_ciphertexts_never_render_across_accounts(accounts, engine):  # noqa: F811
    one, two = device(accounts), device(accounts, "second@example.test")
    a, b = [actor(Feed.publish, post())["post"]["post_id"] for actor in (one, two)]
    with engine.begin() as db:
        db.execute(text("UPDATE acct_heim_entry SET payload_cipher="
                        "(SELECT payload_cipher FROM acct_heim_entry "
                        "WHERE entry_id=:a) WHERE entry_id=:b"), dict(a=a, b=b))
    with pytest.raises(HTTPException) as exc:
        two(Feed.detail, api.Detail(post_id=b))
    assert exc.value.status_code == 503
    assert one(Feed.detail, api.Detail(post_id=a))["post"]["text"] == post().text


def test_timeline_backfills_ties_deleted_cursor_and_optional_recent_comments(accounts):  # noqa: F811
    run = device(accounts)
    base = accounts.now_ms() - 1000

    def seed(feed):
        ids = {stamp: feed.append(ROLE, str(stamp), created_ms=base+stamp, automatic=True)
               for stamp in (40, 10, 50, 30, 20)}
        feed.append(OTHER, "40b", created_ms=base+40, automatic=True)
        for stamp in (112, 110, 113, 111):
            feed.append(ROLE, str(stamp), ids[50], created_ms=base+stamp, automatic=True)
        return ids

    ids = run(seed)
    first = run(Feed.feed, api.Timeline(limit=3, recent_comments=True))
    assert [row["text"] for row in first["items"]] == ["50", "40b", "40"]
    post = first["items"][0]
    assert post["comment_count"] == 4
    assert [r["text"] for r in post["recent_comments"]] == ["111", "112", "113"]
    assert first["items"][1]["recent_comments"] == []
    comments = run(Feed.detail, api.Detail(post_id=ids[50]))["post"]["comments"]
    assert [row["text"] for row in comments] == ["110", "111", "112", "113"]
    run(Feed.delete, api.Target(post_id=ids[40]))
    run(lambda feed: feed.append(OTHER, "25", created_ms=base+25, automatic=True))
    page = run(Feed.feed, api.Page(before=first["next_before"]))
    assert [row["text"] for row in page["items"]] == ["30", "25", "20", "10"]
    assert all("recent_comments" not in row for row in page["items"])
    assert page["unread"] == 0 and page["next_before"] is None


def test_only_merged_player_likes_notify_and_withdrawals_preserve_read_state(accounts):  # noqa: F811
    run = device(accounts)
    root = run(Feed.publish, post())["post"]["post_id"]
    character = run(Feed.append, ROLE, "评论", root)

    def react(feed, actor, liked, target=None):
        feed.react(feed.target(root, target), actor, liked)

    run(react, ROLE, True)
    before = run(Feed.notifications, api.Page())
    assert before["unread"] == 2
    uid = before["items"][0]["notification_id"]
    run(Feed.read, api.Read(notification_ids=[uid]))
    run(react, OTHER, True)
    run(react, OTHER, True, character)
    after = run(Feed.notifications, api.Page())
    assert len(after["items"]) == after["unread"] == 2
    assert after["items"][0]["notification_id"] == uid
    assert after["items"][0]["liked_by"] == [ROLE, OTHER]
    run(Feed.read, api.Read(notification_ids=[uid]))
    run(react, OTHER, False)
    withdrawn = run(Feed.notifications, api.Page())
    assert withdrawn["unread"] == 1
    assert withdrawn["items"][0]["character_id"] == ROLE
    run(react, ROLE, False)
    assert [item["kind"] for item in run(Feed.notifications, api.Page())["items"]] == ["comment"]


def test_200_automatic_posts_protect_reacted_threads_and_keep_manual_capacity(accounts):  # noqa: F811
    from unittest.mock import patch

    run = device(accounts)

    def seed(feed):
        base = feed.now - 1000
        roots = [feed.append(ROLE, "自动", created_ms=base+i, automatic=True) for i in range(200)]
        feed.react(feed.target(roots[0]), "", True)
        feed.react(feed.target(roots[0]), "", False)
        feed.append("", "留存", roots[1])
        auto_comment = feed.append(OTHER, "合成", roots[2])
        feed.react(feed.target(roots[2], auto_comment), "", True)
        feed.append(ROLE, "新自动", created_ms=base+201, automatic=True)
        assert feed.query("SELECT COUNT(*) FROM acct_heim_auto_post WHERE account_id=:a").scalar() == 200
        assert feed.tree(roots[3]) is None
        assert all(feed.tree(root) for root in roots[:3])
        assert feed.tree(roots[4])
        # If all 200 have been touched, skip paid posts before claiming.
        feed.query("UPDATE acct_heim_auto_post SET touched=1 WHERE account_id=:a")
        with pytest.raises(HTTPException) as exc:
            feed.capacity(automatic=True)
        assert exc.value.detail["code"] == "heim_posts_full"

    run(seed)
    with patch("backend.snow_app.heim_circle.store.POST_LIMIT", 1):
        run(Feed.publish, post("手动"))
        with pytest.raises(HTTPException):
            run(Feed.publish, post("手动二"))


def test_permanent_favorites_have_independent_pagination_and_capacity(accounts):  # noqa: F811
    from unittest.mock import patch

    run = device(accounts)
    with patch("backend.snow_app.heim_circle.store.AUTO_LIMIT", 1):
        roots = []
        for i in range(4):
            root = run(lambda feed: feed.append(ROLE, str(i), automatic=True))
            saved = run(Feed.favorite, api.Favorite(post_id=root, favorite=True))["post"]
            assert saved["favorite"] and saved["expires_ms"] is None and not saved["liked"]
            roots.append(root)
        first = run(Feed.feed, api.Timeline(limit=2, favorites_only=True))
        assert [row["post_id"] for row in first["items"]] == roots[3:1:-1]
        second = run(Feed.favorite, api.Favorite(post_id=roots[2], favorite=False))
        assert second["post"]["expires_ms"] == second["post"]["created_ms"] + 7*DAY_MS
        assert not second["post"]["favorite"] and not second["deleted"]
        run(lambda feed: feed.append(OTHER, "未收藏", automatic=True))
        page = run(Feed.feed, api.Timeline(before=first["next_before"], favorites_only=True))
        assert [row["post_id"] for row in page["items"]] == [roots[1], roots[0]]
        assert page["next_before"] is None and run(Feed.tree, roots[2]) is None
        run(Feed.delete, api.Target(post_id=roots[1]))
        assert len(run(Feed.feed, api.Timeline(favorites_only=True))["items"]) == 2


def test_player_expiry_is_root_relative_and_cascades_notices_and_pending_work(accounts, clock):  # noqa: F811
    from backend.snow_app.heim_circle import auto_grants as grants
    from backend.snow_app.heim_circle.auto_queue import _queue

    run = device(accounts)
    start = accounts.now_ms()
    root = run(lambda feed: feed.append("", "旧帖", created_ms=start-30*DAY_MS+1))
    uid = run(Feed.append, ROLE, "新评论", root)
    run(grants.save, grants.default() | {"grant_id": str(uuid4())})
    run(_queue, dict(kind="reply", character_id=ROLE, due_ms=start+100, post_id=root,
                     comment_id=uid, player=True))
    notices = run(Feed.notifications, api.Page())
    assert notices["items"][0]["expires_ms"] == start+1 and notices["unread"] == 1
    clock.pass_time(milliseconds=1)
    assert run(Feed.notifications, api.Page())["items"] == []
    assert run(Feed.feed, api.Page())["unread"] == 0
    for name in ("entry", "notice", "schedule", "player_post"):
        assert not run(lambda feed: feed.query(f"SELECT 1 FROM acct_heim_{name} WHERE account_id=:a").first())


def test_maintenance_rechecks_expiry_and_handles_old_unclassified_roots(accounts, engine, owner_engine):  # noqa: F811
    run = device(accounts)
    now = accounts.now_ms()
    # Preserve all original post-transition cleanup assertions. During the
    # window an unclassified pre-favorite character must instead survive.
    with owner_engine.begin() as db:
        db.execute(text("INSERT INTO acct_heim_grace VALUES (1,:start)"), {"start": now-7*DAY_MS})
    old_player = run(lambda feed: feed.append("", "历史玩家", created_ms=now-9*DAY_MS))
    old_actor = run(lambda feed: feed.append(ROLE, "历史邀请", created_ms=now-8*DAY_MS))
    with engine.begin() as db:
        db.execute(text("DELETE FROM acct_heim_player_post"))
        assert retention.purge(db, now, 100) == 0
        # The oldest root is identified as the player's own and retained.
        assert retention.purge(db, now, 1, keys=accounts.keys) == 0
        assert db.execute(text("SELECT post_id,player FROM acct_heim_player_post")).one() == (old_player, 1)
        assert retention.purge(db, now, 1, keys=accounts.keys) == 1
        assert not db.execute(text("SELECT 1 FROM acct_heim_entry WHERE entry_id=:id"),
                              {"id": old_actor}).first()
    assert run(Feed.tree, old_player)["expires_ms"] == now+21*DAY_MS
    favorite = run(Feed.append, ROLE, "收藏")
    run(Feed.favorite, api.Favorite(post_id=favorite, favorite=True))
    run(Feed.append, ROLE, "未收藏")
    run(lambda feed: feed.append(OTHER, "自动", automatic=True))
    run(Feed.append, ROLE, "回复", old_player)
    with engine.begin() as db:
        assert retention.purge(db, now+7*DAY_MS-1, 10) == 0
        assert retention.purge(db, now+7*DAY_MS, 0) == 0
        assert retention.purge(db, now+7*DAY_MS, 1) == 1
        assert retention.purge(db, now+7*DAY_MS, 10) == 1
        assert retention.purge(db, now+21*DAY_MS, 10) == 1
        assert retention.purge(db, now+180*DAY_MS, 10, keys=accounts.keys) == 0
        assert db.execute(text("SELECT entry_id FROM acct_heim_entry")).scalar_one() == favorite
        assert db.execute(text("SELECT COUNT(*) FROM acct_heim_notice")).scalar_one() == 0

    def fill(feed):
        for i in range(101):
            feed.append(ROLE, str(i))

    run(fill)
    with engine.begin() as db:
        assert retention.purge(db, now+7*DAY_MS, 500, keys=accounts.keys) == 100
        assert retention.purge(db, now+7*DAY_MS, 500, keys=accounts.keys) == 1
        assert db.execute(text("SELECT entry_id FROM acct_heim_entry")).scalar_one() == favorite


def old_root(feed, actor, age, *, notify=False):
    """Simulate a pre-0027 writer still serving requests during expansion."""
    uid = feed.append(actor, "合成历史动态", created_ms=feed.now-age)
    feed.query("DELETE FROM acct_heim_player_post WHERE account_id=:a AND post_id=:id", id=uid)
    if notify:
        feed._notify(actor, "post", uid, feed.now-age)
    return uid


def test_first_read_keeps_old_characters_out_of_player_and_saved_lists(accounts, clock, owner_engine):  # noqa: F811
    run = device(accounts)
    stranger = device(accounts, "other@example.test")
    now = accounts.now_ms()
    first = run(lambda feed: old_root(feed, ROLE, 40*DAY_MS, notify=True))
    second = run(old_root, OTHER, 40*DAY_MS)
    young = run(old_root, ROLE, DAY_MS)
    mine = run(old_root, "", 29*DAY_MS)
    gone = run(old_root, "", 30*DAY_MS)
    timeline = run(Feed.feed, api.Timeline())
    assert timeline["legacy_until_ms"] is None
    assert [item["post_id"] for item in timeline["items"]] == [young, mine]
    assert timeline["items"][1]["expires_ms"] == now + DAY_MS
    assert run(Feed.tree, gone) is None
    assert "legacy_until_ms" not in stranger(Feed.feed, api.Timeline())
    assert not stranger(Feed.feed, api.Timeline(legacy_only=True))["items"]
    assert not run(Feed.feed, api.Timeline(favorites_only=True))["items"]
    page = run(Feed.feed, api.Timeline(legacy_only=True, limit=2))
    assert [item["post_id"] for item in page["items"]] == [young, second]
    assert all(p["legacy"] and not p["favorite"] and "expires_ms" not in p for p in page["items"])
    assert not run(Feed.favorite, api.Favorite(post_id=second, favorite=False))["deleted"]
    assert run(Feed.favorite, api.Favorite(post_id=second, favorite=True))["post"]["expires_ms"] is None
    rest = run(Feed.feed, api.Timeline(legacy_only=True, before=page["next_before"]))
    assert [item["post_id"] for item in rest["items"]] == [first]
    saved = run(Feed.feed, api.Timeline(favorites_only=True))
    assert [item["post_id"] for item in saved["items"]] == [second]
    assert run(Feed.notifications, api.Page())["items"][0]["expires_ms"] is None
    with pytest.raises(HTTPException) as bad:
        run(Feed.favorite, api.Favorite(post_id=mine, favorite=True))
    assert bad.value.status_code == 409

    clock.pass_time(days=2)
    start = accounts.now_ms()
    end = start + retention.CHARACTER_MS
    with owner_engine.begin() as db:
        db.execute(text("INSERT INTO acct_heim_grace VALUES (1,:start)"), {"start": start})
    assert run(Feed.tree, mine) is None
    assert run(Feed.tree, first)["expires_ms"] == end
    assert run(Feed.notifications, api.Page())["items"][0]["expires_ms"] == end
    clock.pass_time(days=7, milliseconds=-1)
    assert run(Feed.like, api.Like(post_id=first, liked=True))["post"]["expires_ms"] == end
    run(Feed.publish, api.Comment(request_id=str(uuid4()), post_id=first, text="合成临期评论"))
    assert run(Feed.feed, api.Timeline())["legacy_until_ms"] == end
    run(Feed.favorite, api.Favorite(post_id=young, favorite=True))
    clock.pass_time(milliseconds=1)
    assert "legacy_until_ms" not in run(Feed.feed, api.Timeline())
    assert not run(Feed.feed, api.Timeline(legacy_only=True))["items"]
    assert run(Feed.tree, first) is None and not run(Feed.notifications, api.Page())["items"]
    with pytest.raises(HTTPException) as expired:
        run(Feed.favorite, api.Favorite(post_id=first, favorite=True))
    assert expired.value.status_code == 404
    assert run(Feed.tree, young)["favorite"]
    assert run(Feed.favorite, api.Favorite(post_id=second, favorite=False))["deleted"]


def test_closed_upkeep_holds_old_roots_without_giving_new_posts_extra_time(
        accounts, engine, owner_engine):  # noqa: F811
    run = device(accounts)
    start = accounts.now_ms()
    legacy = run(old_root, ROLE, 180*DAY_MS)
    player = run(old_root, "", 30*DAY_MS)
    recent = run(Feed.append, ROLE, "新邀请")
    automatic = run(lambda f: f.append(ROLE, "新自动动态", automatic=True))
    with engine.begin() as db:
        # No key means neither old root can be identified yet.
        assert retention.purge(db, start, 10) == 0
        assert retention.purge(db, start, 10, keys=accounts.keys) == 1
        assert db.execute(text("SELECT post_id FROM acct_heim_legacy_post")).scalar_one() == legacy
        assert retention.purge(db, start+7*DAY_MS, 10) == 2
        assert retention.purge(db, start+120*DAY_MS, 10, keys=accounts.keys) == 0
        ids = set(db.execute(text("SELECT post_id FROM acct_heim_entry")).scalars())
        assert ids == {legacy} and not ids.intersection({player, recent, automatic})
    start += 120*DAY_MS
    with owner_engine.begin() as db:
        db.execute(text("INSERT INTO acct_heim_grace VALUES (1,:start)"), {"start": start})
    with engine.begin() as db:
        assert retention.purge(db, start+7*DAY_MS-1, 10, keys=accounts.keys) == 0
        assert retention.purge(db, start+7*DAY_MS, 10) == 1
        assert db.execute(text("SELECT COUNT(*) FROM acct_heim_legacy_post")).scalar_one() == 0
