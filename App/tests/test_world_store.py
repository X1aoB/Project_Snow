"""Synthetic players. This suite also runs under the restricted API role on PostgreSQL."""
import json
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import event, text

from backend.snow_app.accounts.keys import KeyRing
from backend.snow_app.world_circle import contracts as api
from backend.snow_app.world_circle import moderation, rules
from backend.snow_app.world_circle.access import BUDGETS
from backend.snow_app.world_circle.admin import review
from backend.snow_app.world_circle.store import Square, transact
from tests.test_accounts_store import (  # noqa: F401
    NEW_KEY,
    OLD_KEY,
    accounts,
    clock,
    engine,
    sign_up,
    stored_text,
)


def refused(status, code, action, *args):
    with pytest.raises(HTTPException) as err:
        action(*args)
    assert (err.value.status_code, err.value.detail["code"]) == (status, code)


def rid():
    return str(uuid4())


def synthetic_words(tmp_path):
    path = tmp_path / "synthetic-terms.json"
    path.write_text(json.dumps({
        "version": 1, "terms": {"politics": ["样本甲"], "sexual": ["样本乙"], "illegal": ["样本丙"],
                               "self_harm": ["样本丁"], "abuse": ["样本A"]},
        "aliases": {"樣": "样", "漾": "样", "夲": "本"},
    }), encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def world_terms(tmp_path, accounts):  # noqa: F811
    accounts.test_terms = synthetic_words(tmp_path)


class Player:
    def __init__(self, store, name="first", nickname="同名", *, accept=True):
        self.accounts = store
        self.login = sign_up(store, name + "@example.test", "非公开账号名")
        self.session = store.resolve(self.login.token)
        if accept:
            self(Square.accept, api.Accept(version="world-rules-1", accepted=True))
        self.me = self(Square.profile, api.Profile(nickname=nickname))["me"] if nickname else None

    def __call__(self, operation, payload=None):
        return transact(self.accounts, self.session, operation, payload or api.Page(),
                        self.accounts.test_terms)

    def post(self, value="合成广场正文"):
        return self(Square.publish, api.Post(request_id=rid(), text=value))["post"]["post_id"]

    def comment(self, post, reply=None):
        payload = api.Comment(post_id=post, request_id=rid(), text="合成广场回复", reply_to=reply)
        return self(Square.publish, payload)["post"]["comments"][-1]["comment_id"]

    def tree(self, post):
        return self(Square.detail, api.Detail(post_id=post))["post"]

    def like(self, post, comment=None, liked=True):
        target = api.Like(post_id=post, comment_id=comment, liked=liked)
        return self(Square.like, target)["post"]

    def block(self, other, blocked=True):
        return self(Square.block, api.Block(player_id=other.me["player_id"], blocked=blocked))


def players(store):
    return Player(store), Player(store, "second"), Player(store, "third", "访客三")


def test_same_name_same_time_replays_and_own_deletion(accounts):  # noqa: F811
    a, b, c = players(accounts)
    assert a.me["nickname"] == b.me["nickname"] and a.me["player_id"] != b.me["player_id"]
    first = api.Post(request_id=rid(), text="独立回执")
    one = a(Square.publish, first)
    two = b(Square.publish, first)
    assert not one["idempotent_replay"] and not two["idempotent_replay"]
    post, other = one["post"]["post_id"], two["post"]["post_id"]
    assert post != other
    for limit in [1, 2]:
        page = c(Square.feed, api.Page(limit=limit))
        if limit == 1:
            assert page["items"][0]["post_id"] == other
            page = c(Square.feed, api.Page(before=page["next_before"], limit=limit))
        assert not page["next_before"] and page["items"][-1]["post_id"] == post
    second_device = Player(accounts)
    assert second_device.me == a.me and second_device(Square.publish, first)["idempotent_replay"]
    changed = a(Square.profile, api.Profile(nickname="新昵称"))["me"]
    assert changed["player_id"] == a.me["player_id"] and b.tree(post)["author"] == changed
    assert b.tree(other)["mine"] and not b.tree(post)["mine"]
    refused(409, "request_id_conflict", a, Square.publish, api.Post(request_id=first.request_id, text="变化"))
    comment = b.comment(post)
    reply = c.comment(post, comment)
    for target in (api.Target(post_id=post, comment_id=reply), api.Target(post_id=post)):
        refused(404, "world_entry_missing", b, Square.delete, target)
    refused(404, "world_entry_missing", a, Square.delete, api.Target(post_id=post, comment_id=comment))
    refused(404, "world_entry_missing", a.comment, other, reply)
    refused(404, "world_entry_missing", a.like, other, comment)
    b(Square.delete, api.Target(post_id=post, comment_id=comment))
    assert not a.tree(post)["comments"] and a(Square.notifications)["unread"] == 0
    a(Square.delete, api.Target(post_id=post))
    refused(404, "world_entry_missing", a, Square.publish, first)
    assert a.tree(other)["author"] == b.me


def test_blocks_cover_ancestors_counts_likes_and_read_batches(accounts):  # noqa: F811
    a, b, c = players(accounts)
    post = a.post()
    b.like(post)
    b.like(post)
    assert a(Square.notifications)["unread"] == 1 and b.tree(post)["liked"] and not a.tree(post)["liked"]
    b.like(post, None, False)
    b.like(post, None, False)
    assert a(Square.notifications)["items"] == [] and a.tree(post)["like_count"] == 0
    comment = b.comment(post)
    reply = c.comment(post, comment)
    child = a.comment(post, reply)
    c.like(post)
    b.like(post)
    b.like(post, child)
    a.like(post)
    own = a(Square.notifications, api.Page(limit=1))
    assert own["unread"] == 4 and own["items"][0]["actor"] == b.me
    assert own["items"][0]["comment_id"] == child
    second = a(Square.notifications, api.Page(limit=1, before=own["next_before"]))
    assert second["items"][0]["comment_id"] is None
    assert a.tree(post)["like_count"] == 3 and a.tree(post)["comment_count"] == 3
    foreign = b(Square.notifications)["items"][0]
    assert foreign["kind"] == "reply" and foreign["actor"] == c.me
    notice = own["items"][0]["notification_id"]
    refused(404, "world_notification_missing", a, Square.read,
            api.Read(notification_ids=[notice, foreign["notification_id"]]))
    assert a(Square.notifications)["unread"] == 4
    assert a.block(b)["blocked"] and a.block(b)["unread"] == 1
    assert a(Square.blocks)["items"] == [b.me] and b(Square.blocks)["items"] == []
    assert not b(Square.feed)["items"] and not b(Square.notifications)["items"]
    assert c(Square.notifications)["unread"] == 1
    refused(404, "world_notification_missing", a, Square.read, api.Read(notification_ids=[notice]))
    refused(404, "world_entry_missing", b.tree, post)
    refused(404, "world_entry_missing", b.comment, post)
    refused(404, "world_entry_missing", b.like, post)
    refused(404, "world_entry_missing", a.like, post, reply)
    refused(404, "world_entry_missing", a.comment, post, child)
    assert not a.tree(post)["comments"] and a(Square.feed)["items"][0]["comment_count"] == 0
    assert a.tree(post)["like_count"] == 2 and c.tree(post)["comment_count"] == 3
    a.block(b, False)
    assert a(Square.read, api.Read(notification_ids=[notice, notice]))["unread"] == 3
    assert a(Square.notifications)["items"][0]["read"]
    b.block(c)
    assert len(c.tree(post)["comments"]) == 0 and not c(Square.notifications)["items"]
    assert c.tree(post)["like_count"] == 2 and not b(Square.notifications)["items"]
    refused(404, "world_player_missing", a.block, a)


def test_moderation_is_private_and_hides_whole_branch_until_restoration(accounts):  # noqa: F811
    a, b, c = players(accounts)
    post = a.post()
    comment = b.comment(post)
    c.comment(post, comment)
    target = api.Report(post_id=post, comment_id=comment, reason="abuse", text="合成举报")
    refused(404, "world_entry_missing", b, moderation.report, target)
    case = a(moderation.report, target)["case_id"]
    assert a(moderation.report, target)["case_id"] == case
    assert c(moderation.cases)["items"] == b(moderation.cases)["items"] == []
    another = api.Report(post_id=post, comment_id=comment, reason="spam")
    assert c(moderation.report, another)["case_id"] == case
    assert a(moderation.cases)["items"][0]["reason"] == "abuse"
    assert c(moderation.cases)["items"][0]["reason"] == "spam"
    assert a.tree(post)["comment_count"] == 2
    queued = review(accounts, moderation.queue, api.Queue(status="pending"))["items"][0]
    assert queued["report_count"] == 2 and queued["author"] == b.me
    assert any(r["text"] == "合成举报" for r in queued["reports"])
    page = review(accounts, moderation.reports, api.ReportPage(case_id=case, limit=1))
    assert page["next_offset"] == 1
    tail = review(accounts, moderation.reports, api.ReportPage(case_id=case, offset=page["next_offset"]))
    assert tail["next_offset"] is None and page["items"] + tail["items"] == queued["reports"]
    assert all(set(r) == {"reason", "text", "created_ms"} for r in queued["reports"])
    removal = api.Decision(case_id=case, action="remove", text="合成初审")
    restoration = api.Decision(case_id=case, action="restore", text="合成复核")
    refused(409, "world_case_conflict", review, accounts, moderation.decide, restoration)
    for _ in range(2):
        assert review(accounts, moderation.decide, removal)["status"] == "removed"
    assert a(Square.feed)["items"][0]["comment_count"] == 0
    assert not b.tree(post)["comments"] and not a(Square.notifications)["items"]
    assert not b(Square.notifications)["items"]
    refused(404, "world_entry_missing", c.like, post, comment)
    appeal = api.Appeal(case_id=case, text="合成申诉理由")
    refused(404, "world_case_missing", a, moderation.appeal, appeal)
    assert b(moderation.cases)["items"][0]["can_appeal"]
    for _ in range(2):
        assert b(moderation.appeal, appeal)["case_id"] == case
    refused(409, "world_case_conflict", b, moderation.appeal, api.Appeal(case_id=case, text="覆盖"))
    assert a(moderation.cases)["items"][0]["status"] == "appealing"
    assert not c.tree(post)["comments"]
    assert review(accounts, moderation.decide, restoration)["status"] == "restored"
    assert a.tree(post)["comment_count"] == 2 and a(Square.notifications)["unread"] == 1
    assert not b(moderation.cases)["items"][0]["can_appeal"]
    for player in (a, b, c):
        receipt = player(moderation.cases)
        assert not any(s in str(receipt) for s in ("合成举报", "合成申诉理由", "合成初审", "合成复核"))
    history = review(accounts, moderation.queue, api.Queue())["items"][0]["history"]
    assert history["resolution"]["text"] == "合成复核" and history["appeal"]["text"] == "合成申诉理由"


def test_sealing_rotation_purge_and_reopen(accounts, engine, clock):  # noqa: F811
    a, b, c = players(accounts)
    post, other = a.post(), c.post("与注销无关")
    comment = b.comment(post)
    b.like(post)
    c.block(a)
    case = a(moderation.report, api.Report(post_id=post, comment_id=comment, reason="other",
                                          text="保密的合成说明"))["case_id"]
    review(accounts, moderation.decide, api.Decision(case_id=case, action="remove", text="独立审核"))
    b(moderation.appeal, api.Appeal(case_id=case, text="独立申诉"))
    raw = stored_text(engine, "acct_world_")
    for secret in ("保密的合成说明", "独立审核", "独立申诉", "同名", "合成广场", "与注销无关"):
        assert secret not in raw
    accounts.keys = KeyRing(NEW_KEY | OLD_KEY)
    while accounts.reseal(limit=1):
        pass
    accounts.keys = KeyRing(NEW_KEY)
    history = review(accounts, moderation.queue, api.Queue())["items"][0]["history"]
    assert history["appeal"]["text"] == "独立申诉"
    assert a.tree(post)["author"] == a.me and b.tree(post)["liked"]
    accounts.close(a.session.account_id)
    refused(401, "session_expired", a, Square.feed)
    refused(404, "world_entry_missing", b.tree, post)
    assert not c(Square.blocks)["items"]
    accounts.reopen(a.session.account_id)
    assert b.tree(post)["post_id"] == post
    accounts.close(a.session.account_id)
    clock.pass_time(days=8)
    assert accounts.purge_due() == 1
    assert a.session.account_id not in stored_text(engine, "acct_world_")
    assert not b(moderation.cases)["items"] and not c(Square.blocks)["items"]
    assert c.tree(other)["author"] == c.me
    refused(404, "world_entry_missing", b.tree, post)


def test_limits_survive_deletion_and_failures_do_not_consume_requests(accounts, clock, monkeypatch):  # noqa: F811
    monkeypatch.setitem(BUDGETS, "post", (1, 2))
    a = Player(accounts)
    first = a.post()
    a(Square.delete, api.Target(post_id=first))
    ask = api.Post(text="第二条", request_id=rid())
    refused(429, "world_rate_limit", a, Square.publish, ask)
    clock.pass_time(minutes=1)
    assert not a(Square.publish, ask)["idempotent_replay"]
    assert a(Square.publish, ask)["idempotent_replay"]
    clock.pass_time(minutes=5)
    refused(429, "world_rate_limit", a.post)
    clock.pass_time(days=1)
    assert a.post()
    accounts.sign_out(a.session.account_id, a.session.session_id)
    refused(401, "session_expired", a, Square.feed)


def test_swapped_text_fails_closed(accounts, engine):  # noqa: F811
    a, b = Player(accounts), Player(accounts, "second")
    first, second = a.post(), b.post()
    with engine.begin() as db:
        db.execute(text("""UPDATE acct_world_entry SET payload_cipher=
            (SELECT payload_cipher FROM acct_world_entry WHERE entry_id=:other) WHERE entry_id=:id"""),
            {"id": first, "other": second})
    refused(503, "world_unavailable", a.tree, first)
    refused(503, "world_unavailable", b, Square.feed)


def test_expiry_during_write_admission_rolls_back_everything(accounts, clock, engine):  # noqa: F811
    author = Player(accounts)

    def expired(_db, _cursor, sql, _params, _context, _many):
        if "INSERT INTO acct_world_cursor" in sql:
            clock.pass_time(days=31)

    event.listen(engine, "before_cursor_execute", expired)
    try:
        refused(401, "session_expired", author.post)
    finally:
        event.remove(engine, "before_cursor_execute", expired)
    with engine.connect() as db:
        assert not db.execute(text("SELECT 1 FROM acct_world_entry")).first()
        assert not db.execute(text("SELECT 1 FROM acct_world_action WHERE operation='post'")).first()


def test_authorization_versions_filter_and_publication_receipts(accounts, clock, monkeypatch):  # noqa: F811
    author = Player(accounts, nickname=None, accept=False)
    nickname = api.Profile(nickname="同名")
    assert not author(Square.rules)["rules"]["accepted"]
    refused(409, "world_rules_required", author, Square.profile, nickname)
    for version, accepted in (("old", True), (rules.VERSION, False)):
        refused(409, "world_rules_required", author, Square.accept,
                api.Accept(version=version, accepted=accepted))
    consent = api.Accept(version=rules.VERSION, accepted=True)
    first = author(Square.accept, consent)
    assert first["me"] is None and first["rules"]["accepted_ms"] == accounts.now_ms()
    clock.pass_time(minutes=2)
    assert author(Square.accept, consent) == {**first, "server_ms": accounts.now_ms()}
    assert author(Square.profile, nickname)["me"]["nickname"] == "同名"
    legacy = api.Post(request_id=rid(), text="旧帖第一行\n第二行")
    post = author(Square.publish, legacy)["post"]
    assert post["title"] == "旧帖第一行" and post["summary"] == "旧帖第一行 第二行"
    body = api.Post(request_id=rid(), text="正文" * 100, title="标题")
    item = author(Square.publish, body)["post"]
    assert item["title"] == "标题" and len(item["summary"]) == 120 and item["text"] == body.text
    renamed = body.model_copy(update={"title": "另一个标题"})
    refused(409, "request_id_conflict", author, Square.publish, renamed)
    assert author(Square.publish, body)["idempotent_replay"]
    reply = api.Comment(post_id=post["post_id"], request_id=rid(), text="直接回复")
    assert author(Square.publish, reply)["post"]["comments"][0]["floor"] == 1
    monkeypatch.setattr(rules, "VERSION", "world-rules-test-next")
    assert not author(Square.feed)["rules"]["accepted"]
    assert author(Square.publish, legacy)["idempotent_replay"]
    assert author(Square.publish, reply)["idempotent_replay"]
    refused(409, "world_rules_required", author, Square.accept, consent)
    refused(409, "world_rules_required", author.post)
    refused(409, "world_rules_required", author.comment, post["post_id"])
    author(Square.accept, api.Accept(version=rules.VERSION, accepted=True))
    accounts.test_terms.unlink()
    assert not author(Square.feed)["rules"]["filter_ready"]
    assert author(Square.publish, body)["idempotent_replay"]
    refused(503, "world_filter_unavailable", author.post)
    refused(503, "world_filter_unavailable", author.comment, post["post_id"])
    refused(503, "world_filter_unavailable", author, Square.profile, nickname)
    assert author(Square.delete, api.Target(post_id=post["post_id"]))["deleted"]


def decide(accounts, case, action, reason=None):  # noqa: F811
    return review(accounts, moderation.decide, api.Decision(case_id=case, action=action,
                  text="合成审核意见", reason=reason))


def test_penalties_are_case_scoped_and_appealable_even_after_deletion(accounts, clock):  # noqa: F811
    a, b, c = players(accounts)
    ordinary = c.post("其他玩家的帖子")
    one, two, three = a.post("警告"), a.post("限时"), a.post("永久")

    def report(post):
        return b(moderation.report, api.Report(post_id=post, reason="spam"))["case_id"]

    warning, temporary, permanent = report(one), report(two), report(three)
    assert decide(accounts, warning, "warn") == decide(accounts, warning, "warn")
    refused(409, "world_case_conflict", decide, accounts, warning, "remove")
    assert a(Square.feed)["violation_count"] == 1 and not a(Square.feed)["mute"]
    assert a(moderation.cases)["items"][0]["penalty"] == "warn"
    decide(accounts, temporary, "mute_7d", "politics")
    until = accounts.now_ms() + 7 * 86_400_000
    assert a(Square.feed)["mute"]["until_ms"] == until
    for _ in range(2):
        decide(accounts, permanent, "mute_forever", "illegal")
    mute = a(Square.feed)["mute"]
    assert mute == {"reason": "illegal", "until_ms": None, "can_appeal": True, "case_id": permanent}
    assert a(Square.feed)["violation_count"] == 3 and a.tree(ordinary)["text"]
    assert not c(moderation.cases)["items"]
    assert all("penalty" not in row and "violation_count" not in row for row in b(moderation.cases)["items"])
    refused(403, "world_muted", a.post)
    refused(403, "world_muted", a.comment, ordinary)
    refused(403, "world_muted", a, Square.profile, api.Profile(nickname="换名"))
    refused(404, "world_case_missing", b, moderation.appeal, api.Appeal(case_id=permanent, text="代人"))
    a(Square.delete, api.Target(post_id=three))
    assert a(Square.feed)["mute"] == mute
    assert permanent not in str(b(moderation.cases))
    assert a(moderation.cases)["items"][0]["deleted"]
    appeal = api.Appeal(case_id=permanent, text="保留申诉权")
    assert a(moderation.appeal, appeal) == a(moderation.appeal, appeal)
    refused(409, "world_case_conflict", a, moderation.appeal, api.Appeal(case_id=permanent, text="不同意见"))
    pending = review(accounts, moderation.queue, api.Queue(status="appealing"))["items"][0]
    assert pending["text"] is None and pending["deleted"]
    assert pending["history"]["appeal"]["text"] == "保留申诉权"
    assert not pending["reports"] and pending["violation_count"] == 3
    decide(accounts, permanent, "restore")
    assert a(Square.feed)["violation_count"] == 2 and a(Square.feed)["mute"]["until_ms"] == until
    refused(404, "world_entry_missing", c.tree, three)
    a(moderation.appeal, api.Appeal(case_id=warning, text="警告也可以复核"))
    decide(accounts, warning, "restore")
    assert a(Square.feed)["violation_count"] == 1 and b.tree(one)["text"] == "警告"
    clock.pass_time(days=7)
    assert a(Square.feed)["mute"] is None
    assert a.post()


def test_unmute_persists_history_and_ancestor_deletion_awaits_appeal(accounts, clock):  # noqa: F811
    a, b, c = players(accounts)
    root = a.post("上级帖子")
    first = a.comment(root)
    reply = b.comment(root, first)
    c.comment(root, reply)
    case = c(moderation.report, api.Report(post_id=root, comment_id=reply, reason="sexual"))["case_id"]
    queue = review(accounts, moderation.queue, api.Queue())["items"][0]
    assert [line["relation"] for line in queue["context"]] == ["post", "parent", "reply"]
    assert queue["violation_count"] == 0
    decide(accounts, case, "mute_30d")
    assert b(Square.feed)["mute"]["until_ms"] == accounts.now_ms() + 30 * 86_400_000
    b(moderation.appeal, api.Appeal(case_id=case, text="核对"))
    a(Square.delete, api.Target(post_id=root))
    refused(403, "world_muted", b.post)
    assert decide(accounts, case, "unmute") == decide(accounts, case, "unmute")
    assert b(Square.feed)["mute"] is None and b(Square.feed)["violation_count"] == 1
    assert b.post()
    decide(accounts, case, "uphold")
    assert b(moderation.cases)["items"][0]["lifted"]
    assert not b(moderation.cases)["items"][0]["can_appeal"]
    accounts.close(b.session.account_id)
    clock.pass_time(days=8)
    assert accounts.purge_due() == 1
    assert not review(accounts, moderation.queue, api.Queue())["items"]


def test_new_categories_legacy_reason_rotation_and_private_context(accounts, engine):  # noqa: F811
    a, b, c = players(accounts)
    payload = api.Post(request_id=rid(), title="需要保密的标题", text="独立原文")
    post = a(Square.publish, payload)["post"]["post_id"]
    ask = api.Report(post_id=post, reason="politics", text="独立举报")
    case = b(moderation.report, ask)["case_id"]
    assert case == b(moderation.report, ask)["case_id"]
    refused(409, "world_case_conflict", b, moderation.report, ask.model_copy(update={"reason": "other"}))
    assert c(moderation.report, api.Report(post_id=post, reason="illegal"))["case_id"] == case
    with engine.connect() as db:
        assert db.execute(text("SELECT reason FROM acct_world_case")).scalar_one() == "other"
        assert db.execute(text("SELECT reason FROM acct_world_report")).scalars().all() == ["other", "other"]
        assert db.execute(text("SELECT COUNT(*) FROM acct_world_email_outbox")).scalar_one() == 0
    assert b(moderation.cases)["items"][0]["reason"] == "politics"
    assert c(moderation.cases)["items"][0]["reason"] == "illegal"
    decide(accounts, case, "mute_7d")
    appeal = api.Appeal(case_id=case, text="独立申诉")
    for _ in range(2):
        a(moderation.appeal, appeal)
    raw = stored_text(engine, "acct_world_")
    for secret in (payload.title, payload.text, appeal.text, ask.text, "合成审核意见"):
        assert secret not in raw
    with engine.connect() as db:
        assert db.execute(text("SELECT COUNT(*) FROM acct_world_email_outbox")).scalar_one() == 0
    accounts.keys = KeyRing(NEW_KEY | OLD_KEY)
    while accounts.reseal(limit=1):
        pass
    accounts.keys = KeyRing(NEW_KEY)
    queue = review(accounts, moderation.queue, api.Queue())["items"][0]
    assert queue["title"] == payload.title and queue["reason"] == "politics"
    assert {r["reason"] for r in queue["reports"]} == {"politics", "illegal"}
    assert "独立申诉" not in str(b(moderation.cases))
    assert a(Square.feed)["mute"]["reason"] == "politics"
    decide(accounts, case, "restore")
    assert not a(Square.feed)["mute"] and a(Square.feed)["violation_count"] == 0
    assert b.tree(post)["title"] == payload.title
    with engine.begin() as db:
        db.execute(text("UPDATE acct_world_title SET payload_cipher='wrong'"))
    refused(503, "world_unavailable", b.tree, post)
