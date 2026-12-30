"""Only synthetic filters. No production term or external text service."""
import hashlib
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.snow_app import content_filter
from backend.snow_app.content_filter import filter_pin, load_filter
from backend.snow_app.world_circle import PREFIX, reviewer
from backend.snow_app.world_circle.contracts import checked
from tests.test_account_routes import Site, settings_for
from tests.test_accounts_store import sign_up
from tests.test_world_store import synthetic_words


def test_term_file_must_be_complete_and_current(tmp_path):
    path = synthetic_words(tmp_path)
    assert load_filter(path).category("样本甲") == "politics"
    raw = json.loads(path.read_text("utf-8"))
    for other in (
        {}, [], {**raw, "extra": "value"}, {**raw, "version": True},
        {**raw, "terms": {"politics": ["甲"]}}, {**raw, "terms": {**raw["terms"], "sexual": []}},
        {**raw, "terms": {**raw["terms"], "other": ["…"]}}, {**raw, "aliases": {"甲": 4}},
        {**raw, "aliases": {"甲": "乙", "乙": "丙"}}, {**raw, "aliases": {"甲": "乙丙"}},
        {**raw, "terms": {**raw["terms"], "other": [None]}},
        {**raw, "aliases": {"甲·": "乙"}}, {**raw, "aliases": {"A": "甲", "Ａ": "乙"}},
        {**raw, "terms": {**raw["terms"], "spam": ["樣 夲 甲"]}},
        {**raw, "terms": {**raw["terms"], "illegal": ["甲\ud800"]}},
        {**raw, "terms": {**raw["terms"], "privacy": ["甲" * 65]}},
        {**raw, "terms": {**raw["terms"], "self_harm": ["\u3164"]}},
        {"review_pending": True, "proposed_filter": raw},
    ):
        path.write_text(json.dumps(other), encoding="utf-8")
        assert load_filter(path) is None
    for broken in (b"", b"\xff", b"1" * 2_097_153, b"[" * 5000 + b"]" * 5000,
                   json.dumps(raw).replace("{", '{"version": 1,', 1).encode()):
        path.write_bytes(broken)
        assert load_filter(path) is None
    path.unlink()
    assert load_filter(path) is load_filter(tmp_path) is load_filter(None) is None


def transient_filter(tmp_path):
    """Random terms only, never an alternative reusable sample list."""
    path = tmp_path / "transient.json"
    terms = {name: [uuid4().hex] for name in ("politics", "sexual", "illegal", "self_harm")}
    path.write_text(json.dumps({"version": 1, "terms": terms}), encoding="utf-8-sig")
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def test_runtime_pin_prevents_fallback_to_cached_or_sample_words(tmp_path):
    path, digest = transient_filter(tmp_path)
    options = SimpleNamespace(allow_insecure_dev=False)
    assert load_filter(path, expected_sha256=filter_pin(options)) is None
    options.world_filter_sha256 = digest.upper()
    words = load_filter(path, expected_sha256=filter_pin(options))
    term = json.loads(path.read_text("utf-8-sig"))["terms"]["sexual"][0]
    assert words.category(term) == "sexual" and term not in repr(words)
    path.write_bytes(path.read_bytes() + b" ")
    assert load_filter(path, expected_sha256=digest) is None
    assert load_filter(path, expected_sha256="not-a-pin") is None
    fixture = synthetic_words(tmp_path)
    options.world_filter_sha256 = hashlib.sha256(fixture.read_bytes()).hexdigest()
    assert load_filter(fixture, expected_sha256=filter_pin(options)) is None
    options.allow_insecure_dev = True
    assert load_filter(fixture, expected_sha256=filter_pin(options)) is None
    options.world_filter_sha256 = ""
    assert load_filter(fixture, expected_sha256=filter_pin(options)).sample


def test_failed_read_or_replacement_cannot_reuse_cached_words(tmp_path, monkeypatch):
    path = synthetic_words(tmp_path)
    assert load_filter(path)
    with monkeypatch.context() as m:
        m.setattr(content_filter.os, "open", lambda *args: (_ for _ in ()).throw(PermissionError()))
        assert load_filter(path) is None
    with monkeypatch.context() as m:
        m.setattr(content_filter.os.path, "samestat", lambda *args: False)
        assert load_filter(path) is None
    replacement = tmp_path / "linked.json"
    try:
        replacement.symlink_to(path)
    except OSError:  # An unprivileged Windows test process may not create symlinks.
        return
    assert load_filter(replacement) is None


@pytest.mark.parametrize("mode", ["missing", "sample", "pinned"])
def test_public_api_checks_exact_bytes_and_keeps_reads_available(tmp_path, mode):
    path, digest = transient_filter(tmp_path)
    if mode == "sample":
        path = synthetic_words(tmp_path)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
    origin = "https://snow.example.test"
    site = Site(settings_for(tmp_path, allow_insecure_dev=False, public_origin=origin,
                             world_circle_v1=True, world_review_v1=True, world_filter_path=path,
                             world_filter_sha256="" if mode == "missing" else digest))
    with TestClient(site.app):
        login = sign_up(site.accounts)
        site.accounts.appoint("someone@example.test")
        reviewer.owner_grant(site.accounts, "someone@example.test", action="grant")
        browser = site.browser(origin)
        browser.client.cookies.set(site.app.state.account_gate.cookie, login.token)
        headers = {"X-Snow-Record-Session": login.session_id}
        result = browser.post(PREFIX + "/accept", headers=headers, version="world-rules-1", accepted=True)
        assert result["rules"]["filter_ready"] is (mode == "pinned")
        if mode == "pinned":
            browser.post(PREFIX + "/profile", headers=headers, nickname="测试玩家")
            path.write_bytes(path.read_bytes() + b"\n")
        assert browser.post(PREFIX + "/feed", headers=headers)["rules"]["filter_ready"] is False
        assert browser.post(PREFIX + "/profile", 503, headers=headers,
                            nickname="合成人物") == "world_filter_unavailable"
        config = browser.client.get("/public/v1/config").text
        assert digest not in config and path.name not in config and "world_filter_sha256" not in config


@pytest.mark.parametrize("enabled", [False, True])
def test_production_requires_current_moderation_grant_for_new_public_text(tmp_path, enabled):
    path, digest = transient_filter(tmp_path)
    origin = "https://snow.example.test"
    site = Site(settings_for(tmp_path, allow_insecure_dev=False, public_origin=origin,
                             world_circle_v1=True, world_review_v1=enabled, world_filter_path=path,
                             world_filter_sha256=digest))
    with TestClient(site.app):
        admin = "reviewer@example.test"
        sign_up(site.accounts, admin)
        site.accounts.appoint(admin)
        login = sign_up(site.accounts)
        browser = site.browser(origin)
        browser.client.cookies.set(site.app.state.account_gate.cookie, login.token)

        def send(path, status=200, **body):
            return browser.post(
                PREFIX + "/" + path, status, headers={"X-Snow-Record-Session": login.session_id}, **body
            )

        assert not send("accept", version="world-rules-1", accepted=True)["rules"]["filter_ready"]
        assert send("profile", 503, nickname="合成人物") == "world_filter_unavailable"
        reviewer.owner_grant(site.accounts, admin, action="grant")
        assert send("feed")["rules"]["filter_ready"] is enabled
        if not enabled:
            assert send("profile", 503, nickname="合成人物") == "world_filter_unavailable"
            return
        send("profile", nickname="合成人物")
        first = dict(request_id=str(uuid4()), text="周末休息一下")
        post = send("post", **first)["post"]["post_id"]
        reviewer.owner_grant(site.accounts, admin, action="revoke")
        assert send("post", **first)["idempotent_replay"]
        assert send("post", 503, request_id=str(uuid4()), text="新活动") == "world_filter_unavailable"
        assert (
            send("comment", 503, request_id=str(uuid4()), post_id=post, text="评论")
            == "world_filter_unavailable"
        )
        assert send("detail", post_id=post)["post"]["text"] == first["text"]
        send("delete", post_id=post)
        assert not send("feed")["items"]


def test_normalization_and_support_priority(tmp_path):
    words = load_filter(synthetic_words(tmp_path))
    for value, category in (("樣 夲 /甲", "politics"), ("样・本\t乙", "sexual"), ("漾🌙本．丙", "illegal"),
                            ("樣　本Ａ", "abuse"), ("样本甲，樣-本-丁", "self_harm"),
                            ("样\u3164本\ufe0f甲", "politics"), ("樣\u200b夲\u034f丁", "self_harm")):
        assert words.category(value) == category
        with pytest.raises(HTTPException) as caught:
            checked(value, words)
        detail = caught.value.detail
        assert value not in str(detail) and "样本" not in str(detail)
        if category == "self_harm":
            assert detail["code"] == "world_support" and "急救中心" in detail["message"]
            assert "违规" not in str(detail) and "category" not in detail
        else:
            assert detail["code"] == "world_content_rejected" and detail["category"]


def discussion_lines():
    """20 standalone examples plus 10 topics x 10 replies, all unique normal discussions."""
    lines = [
        "联机时首领的红圈能被闪避吗？", "十连抽到了两件同名武器。", "这一关血量太低，带盾更稳。",
        "时装上那朵花是任务奖励吗？", "等周末双倍掉落再刷材料。", "多谢前排整理的武器属性！",
        "这轮只剩 1 秒就结束了，好险。", "我的画面卡在 60 FPS，有人遇到过吗？",
        "能分享一下低配阵容吗？", "不知道下周会不会复刻冬天的家具。",
        "我把第二阶段的三个机关全按错了。", "今天的日常不用再跑一圈。", "打完剧情才发现支线还没接。",
        "武器升到 +10 后换哪件配件？", "回放里有个小细节，门外的雪停了。", "残血反杀，太惊险了！",
        "维护后重新登录就好了。", "我又忘记领活动奖励了。", "難度調高一級有額外掉落嗎？",
        "更新后，分辨率能调到 1920 × 1080 了。",
    ]
    topics = ("基地布置", "周末联机", "新手教程", "第三章剧情", "限时挑战", "地图探索", "角色养成",
              "组队练习", "每日任务", "活动关卡")
    replies = ("有没有详细攻略？", "我也刚开始玩。", "周末一起试试？", "还是老版本的音乐更适合。",
               "平板上操作挺方便。", "这周多了个新选项。", "新人也能参加吗？", "记得先看一下规则。",
               "昨天刚解锁。", "更新后流畅多了。")
    lines.extend(topic + "，" + reply for topic in topics for reply in replies)
    assert len(lines) == len(set(lines)) == 120
    return lines


BOUNDARY_LINES = (
    "清空血条会触发第二阶段。", "这把武器的自伤效果能被护盾挡住吗？", "这一关不要冲进去送死。",
    "用毒属性打小怪会扣自己的血吗？", "连刷三次都没掉满星配件。", "差一点就团灭了，还好有复活。",
    "黑市商人本周换了什么？", "先卖掉两件蓝装，再换补给箱。", "商店代币不够换皮肤了。",
    "限时礼包和活动奖励哪个更好？", "换了新手机还能登原来的账号吗？", "请问官方更新说明在哪看？",
    "剧情里的议会要做第二次投票。", "队长候选人还差一票。", "我支持这次的阵营战规则。",
    "新时装的红、黄、蓝三款都很好看。", "救援路线被雪崩封住了。", "剧情里警报响了三次。",
    "新地图的隐藏成就在电梯旁。", "基地能不能展示玩家原创的海报？", "小队房间的密码每次都会变吗？",
    "討論一下這關的推薦隊伍吧。", "普通難度掉落的武器可以升級嗎？", "第１２章的动画可以回放吗？",
)


def test_synthetic_game_discussion_false_positives(tmp_path):
    words = load_filter(synthetic_words(tmp_path))
    rejected = []
    lines = [*discussion_lines(), *BOUNDARY_LINES]
    assert len(lines) == len(set(lines)) == 144
    for line in lines:
        try:
            checked(line, words)
        except HTTPException:
            rejected.append(line)
    assert not rejected
