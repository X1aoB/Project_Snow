"""Synthetic schedules and private feed trees only. No model or account access."""
from bisect import bisect_right
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from random import Random
from statistics import mean, median
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.snow_app.heim_circle import plan
from backend.snow_app.heim_circle.plan_rules import POST_WEIGHTS, TIERS
from backend.snow_app.mvp_policy import MVP_CHARACTER_BY_ID, MVP_CHARACTER_BY_NAME

MINUTE = 60_000
WEEKDAY = date(2026, 12, 28)
HOLIDAY = date(2026, 12, 25)
BIRTHDAY = date(2026, 12, 23)
NOON = int(datetime(2026, 12, 28, 4, tzinfo=UTC).timestamp()) * 1000
LIV, FENNY, YAO, HARU = (MVP_CHARACTER_BY_NAME[name].character_id for name in ("里芙", "芬妮", "肴", "晴"))


def post(actor=LIV, text="模拟帖子", *, now=NOON):
    return dict(post_id="synthetic", created_ms=now, character_id=actor, text=text, comments=[])


def add(tree, cid, actor, *, reply_to=None, now=NOON, text="模拟评论"):
    tree["comments"].append(
        dict(comment_id=cid, created_ms=now, character_id=actor, reply_to=reply_to, text=text)
    )


def split(items):
    return [t for t in items if t["kind"] != "like"], [t for t in items if t["kind"] == "like"]


@pytest.mark.parametrize(("day", "own_limit"), [
    (WEEKDAY, 16), (date(2026, 12, 26), 16), (BIRTHDAY, 24), (HOLIDAY, 24), (date(2026, 12, 22), 16),
])
def test_reproducible_daily_plan_is_local_distinct_and_prose_free(day, own_limit):
    assert plan.limits(day) == (own_limit, 30)
    assert plan.limits(day, "economy") == (6, 4)
    assert plan.limits(day, "standard") == (14 if own_limit == 24 else 10, 12)
    assert plan.limits(day, "active") == (own_limit, 30)
    seen = set()
    for offset in (-720, 345, 480, 840):
        for i in range(60):
            tasks = plan.daily(i, day, offset=offset, quiet=(1375, 532))
            assert tasks == plan.daily(i, day, offset=offset, quiet=(0, 1439))
            assert tasks != plan.daily(i + 1, day, offset=offset)
            assert len(tasks) == len({t["character_id"] for t in tasks}) == 6
            seen.update(t["topic"] for t in tasks)
            assert sum(t["topic"] == "festival" for t in tasks) <= 3
            assert sum(t["topic"] == "weather" for t in tasks) <= 1
            seasonal = [t for t in tasks if t.get("seasonal")]
            assert len(seasonal) == 1 and seasonal[0]["topic"] in ("schedule", "nearby", "hobby")
            previous = 0
            for task in tasks:
                assert task["kind"] == "post" and not task["player"]
                assert task["character_id"] in MVP_CHARACTER_BY_ID and "text" not in task
                clock = plan.local_time(task["due_ms"], offset)
                assert clock.date() == day
                assert clock.minute and task["due_ms"] - previous >= MINUTE
                previous = task["due_ms"]
            if day == BIRTHDAY:
                assert [t["character_id"] for t in tasks if t["topic"] == "birthday"] == [YAO]
    assert ("festival" in seen) == (day == HOLIDAY)
    assert ("birthday" in seen) == (day == BIRTHDAY)
    assert {"weather", "schedule", "nearby", "hobby"} <= seen


def test_cooldown_and_fallback_preserve_slots_and_include_birthday():
    members = list(POST_WEIGHTS)
    previous = {cid: BIRTHDAY - timedelta(days=1) for cid in members}
    tasks = plan.daily("synthetic", BIRTHDAY, last_posts=previous)
    assert len(tasks) == 6 and any(t["character_id"] == YAO for t in tasks)
    for cid in members[:5]:
        previous[cid] = BIRTHDAY - timedelta(days=2)
    tasks = plan.daily("synthetic", BIRTHDAY, last_posts=previous)
    assert {t["character_id"] for t in tasks} == {YAO, *members[:5]}
    previous[YAO] = BIRTHDAY
    tasks = plan.daily("synthetic", BIRTHDAY, last_posts=previous)
    assert [t["character_id"] for t in tasks if t["topic"] == "birthday"] == []
    assert len(tasks) == 5 and {t["character_id"] for t in tasks} == set(members[:5])
    assert not plan.daily("synthetic", BIRTHDAY, last_posts={cid: BIRTHDAY for cid in members[:6]})


def test_a_year_of_six_distinct_authors_rests_two_full_days_except_birthdays():
    history = {}
    for days in range(365):
        day = date(2026, 1, 1) + timedelta(days=days)
        tasks = plan.daily("synthetic", day, last_posts=history)
        actors = {t["character_id"] for t in tasks}
        assert len(tasks) == len(actors) == 6
        assert set(plan.birthdays(day)) <= actors
        for cid in actors:
            if cid in history and cid not in plan.birthdays(day):
                assert (day - history[cid]).days >= 3
            history[cid] = day
    assert history.keys() == POST_WEIGHTS.keys()


def test_quiet_checks_cover_midnight_and_non_hour_offsets():
    late = NOON + 11 * 60 * MINUTE
    assert plan.in_quiet(late, 480, (1380, 480))
    assert plan.in_quiet(late + 8 * 60 * MINUTE, 480, (1380, 480))
    assert not plan.in_quiet(late + 9 * 60 * MINUTE, 480, (1380, 480))
    assert not plan.in_quiet(late, 480, (0, 0))
    assert plan.in_quiet(NOON, 480, (720, 840))
    assert not plan.in_quiet(NOON, 480, (660, 720))
    assert plan.in_quiet(NOON, 345, (585, 600))
    assert not plan.in_quiet(NOON, 344, (585, 600))


def test_all_22_activity_levels_and_24_hour_spread():
    assert set(POST_WEIGHTS) == set(MVP_CHARACTER_BY_ID)
    assert sum(len(names) for _, names in TIERS.values()) == 22
    plans = [plan.daily(i, WEEKDAY) for i in range(4000)]
    texts = [task for tasks in plans for task in tasks]
    assert len(texts) == 24_000 and .27 < mean(t["short"] for t in texts) < .33
    no_weather = plan.daily(0, WEEKDAY, weather=False)
    assert all(task["topic"] != "weather" for task in no_weather)
    assert [(t["character_id"], t["due_ms"]) for t in plans[0]] == [
        (t["character_id"], t["due_ms"]) for t in no_weather
    ]
    totals = Counter(t["character_id"] for t in texts)
    by_weight = {w: mean(totals[c] for c, v in POST_WEIGHTS.items() if v == w) for w in (1, 2, 4)}
    assert by_weight[4] > by_weight[2] > by_weight[1] > 0
    buckets = Counter(plan.local_time(t["due_ms"], 480).hour for t in texts)
    assert all(850 <= buckets[h] <= 1150 for h in range(24))
    blocks = [sum(buckets[h] for h in range(start, start + 6)) for start in range(0, 24, 6)]
    close = sum(any(b["due_ms"] - a["due_ms"] < 60 * MINUTE
                    for a, b in zip(items, items[1:], strict=False)) for items in plans)
    assert 0 < close < len(plans)
    print(f"schedules={len(plans)} 6-hour totals={blocks} hourly={min(buckets.values())}.."
          f"{max(buckets.values())} days with nearby posts={close} by weight={by_weight}")


def test_first_topic_weights_before_daily_weather_ceiling():
    counts = Counter(plan.daily(i, WEEKDAY, weather=True)[0]["topic"] for i in range(2000))
    for topic, rate in (("schedule", .4), ("hobby", .25), ("nearby", .2), ("weather", .15)):
        assert counts[topic] / 2000 == pytest.approx(rate, abs=.04)


@pytest.mark.parametrize(("actor", "min_likes", "cap", "distribution"), [
    (LIV, 2, 8, {0: .2, 1: .3, 2: .25, 3: .15, 4: .1}),
    ("", 3, 5, {1: .25, 2: .45, 3: .30}),
])
def test_post_reaction_distribution_timing_and_thread_bound(actor, min_likes, cap, distribution):
    first_levels, early, chains, waits = [], [], [], []
    for i in range(1600):
        tree = post(actor)
        tasks = plan.interactions(i, tree)
        texts, likes = split(tasks)
        assert min_likes <= len(likes) <= 9
        assert len({t["character_id"] for t in likes}) == len(likes)
        assert len({t["character_id"] for t in texts}) == len(texts)
        assert all(t["character_id"] != actor for t in tasks)
        assert all(t["post_id"] == tree["post_id"] and t["comment_id"] is None for t in tasks)
        assert all(NOON < t["due_ms"] <= NOON + 360 * MINUTE for t in tasks)
        assert sum(1 + len(t["chain"]) for t in texts) <= cap
        first_levels.append(len(texts))
        early.extend(t["due_ms"] <= NOON + 60 * MINUTE for t in likes)
        if actor and texts:
            assert 3 <= (min(t["due_ms"] for t in texts) - NOON) / MINUTE <= 60
        for t in texts:
            assert t["player"] == (not actor)
            assert t["kind"] == "comment" and len(t["chain"]) <= 2
            if len(t["chain"]) == 2:
                assert t["chain"][1] == t["character_id"]
            if not actor:
                waits.append((t["due_ms"] - NOON) / MINUTE)
            # One-comment threads have no ceiling bias.
            if actor and len(texts) == 1:
                chains.append(t["chain"])
    assert mean(early) == pytest.approx(.60, abs=.025)
    for n, p in distribution.items():
        assert mean(k == n for k in first_levels) == pytest.approx(p, abs=.045)
    if actor:
        assert mean(c[:1] == [actor] for c in chains) == pytest.approx(.50, abs=.08)
        assert mean(len(c) == 2 for c in chains if c[:1] == [actor]) == pytest.approx(.25, abs=.09)
        assert mean(bool(c) for c in chains if c[:1] != [actor]) == pytest.approx(.20, abs=.09)
    else:
        assert min(waits) >= 2 and max(waits) <= 120
        for lo, hi, p in ((2, 10, .3), (11, 45, .45), (46, 120, .25)):
            assert mean(lo <= t <= hi for t in waits) == pytest.approx(p, abs=.04)


def test_each_success_triggers_only_the_next_reply_and_comment_likes():
    tree = post()
    parent = dict(player=False, chain=[LIV, FENNY])
    previous = NOON
    for i, speaker in enumerate((FENNY, LIV, FENNY)):
        cid = f"comment-{i}"
        add(tree, cid, speaker, now=previous)
        replies, likes = split(plan.interactions(2, tree, cid, parent=parent))
        assert len(likes) <= 2 and all(t["character_id"] != speaker for t in likes)
        assert all(t["comment_id"] == cid for t in [*likes, *replies])
        if i < 2:
            assert len(replies) == 1 and replies[0]["character_id"] == (LIV, FENNY)[i]
            parent = replies[0]
            assert parent["kind"] == "reply"
            assert 2 <= (parent["due_ms"] - previous) / MINUTE <= 60
            previous = parent["due_ms"]
        else:
            assert not replies
    assert not plan.interactions(2, tree, "deleted", parent={"chain": [LIV]})
    assert not split(plan.interactions(2, tree, cid))[0]


def test_quiet_hours_do_not_defer_replies_or_change_reactions():
    night = NOON + 11 * 60 * MINUTE
    tree = post(now=night)
    add(tree, "character", FENNY, now=night)
    add(tree, "note", "", now=night, reply_to="character")
    parent = dict(chain=[LIV], player=False)
    replies, _ = split(plan.interactions(1, tree, "character", parent=parent))
    assert 2 <= (replies[0]["due_ms"] - night) / MINUTE <= 60
    assert replies == split(plan.interactions(1, tree, "character", parent=parent, quiet=(0, 0)))[0]
    assert plan.interactions(1, tree) == plan.interactions(1, tree, quiet=(0, 0))
    rates = []
    for i in range(1000):
        replies, likes = split(plan.interactions(i, tree, "note"))
        assert len(likes) <= 2
        assert replies[0]["character_id"] == FENNY and replies[0]["forced"]
        assert all(t["player"] and 2 <= (t["due_ms"] - night) / MINUTE <= 120 for t in replies)
        rates.append(len(replies) == 2)
    assert mean(rates) == pytest.approx(.30, abs=.045)


def test_mentions_include_aliases_and_distinguish_ordinary_words():
    tree = post("", "天气晴朗，菜肴真好吃。猫猫和小老师也来吗？")
    assert plan._mentions(tree) == [MVP_CHARACTER_BY_NAME[n].character_id for n in ("猫汐尔", "芙提雅")]
    tree["text"] = "里芙、芬妮、晴、肴，来看看。"
    tasks = plan.interactions("A", tree)
    assert {t["character_id"] for t in tasks if t["forced"]} == {LIV, FENNY, HARU, YAO}
    assert len(split(tasks)[0]) == 3
    add(tree, "abc", LIV)
    add(tree, "reply", "", reply_to="abc", text="芬妮、晴、肴觉得呢？")
    tasks = plan.interactions("A", tree, "reply")
    assert {t["character_id"] for t in tasks if t["forced"]} == {LIV, FENNY, HARU, YAO}
    texts, likes = split(tasks)
    assert len(texts) == len(likes) == 2
    assert [t["character_id"] for t in texts] == [LIV, FENNY]


def test_supplement_reuses_a_participant_or_initial_responder():
    tree = post("", "看看这个。")
    initial = split(plan.interactions("A", tree))[0][0]["character_id"]
    for i in range(4):
        add(tree, str(i), "")
        assert split(plan.interactions("A", tree, str(i)))[0][0]["character_id"] == initial
    tree["liked_by"] = [FENNY]
    assert split(plan.interactions("A", tree, "3"))[0][0]["character_id"] == FENNY
    add(tree, "actor", HARU)
    add(tree, "next", "")
    assert split(plan.interactions("A", tree, "next"))[0][0]["character_id"] == HARU
    tree["character_id"] = LIV
    assert split(plan.interactions("A", tree, "next"))[0][0]["character_id"] == LIV


def test_plan_context_resolves_scheduled_day_and_verified_edges_only():
    presence = {LIV: {"location": "餐厅"}, FENNY: {"location": "餐厅"}}
    edges = [
        dict(from_id="character:" + YAO, to_id=LIV, review_status="verified"),
        dict(from_id=LIV, to_id=HARU, review_status="pending"),
        dict(from_id=LIV, to_id="unrelated", review_status="verified"),
    ]
    service = SimpleNamespace(chat=SimpleNamespace(
        _default_state=Mock(return_value={"presence": presence, "non_heim": "not used"}),
        repository=SimpleNamespace(graph_edges=Mock(return_value=edges)),
    ))
    context = plan.context(service, "subject", NOON, -600)
    service.chat._default_state.assert_called_once_with("subject", schedule_day=WEEKDAY - timedelta(days=1))
    assert set(context) == {"presence", "edges"}
    pairs = plan._relations(context["edges"])
    assert pairs == {(LIV, YAO), (YAO, LIV)}
    weights = plan._weights(LIV, context["presence"], pairs, ())
    assert LIV not in weights and weights[FENNY] > weights[YAO] > weights[HARU] == 1
    assert plan._weights(LIV, presence, pairs, (FENNY,))[FENNY] < weights[FENNY]
    player_weights = plan._weights("", presence, pairs, (), anchor=LIV)
    assert player_weights[FENNY] > player_weights[YAO] > player_weights[HARU]
    assert LIV in player_weights
    assert not plan.colocated({cid: {"location": "个人房间"} for cid in (LIV, FENNY)}, LIV)
    assert plan.interactions("A", post(), **context) == plan.interactions("A", post(), **context)


def _previous_hours(days):
    """Frozen baseline for the handoff comparison. Never used to publish content."""
    minutes = [m for m in range(8 * 60, 23 * 60) if m % 60]
    before = [bisect_right(minutes, m - 60) for m in minutes]
    weights = [3 if m // 60 in (11, 12, 13, 18, 19, 20, 21) else 1 for m in minutes]
    rows = [[1] * (len(minutes) + 1)]
    for _ in range(4):
        row = [0]
        for weight, end in zip(weights, before, strict=True):
            row.append(row[-1] + weight * rows[-1][end])
        rows.append(row)

    hours = Counter()
    for seed in range(days):
        rng = Random(f"heim-auto-v1/daily/{seed}/{WEEKDAY.isoformat()}")
        n = rng.choices((2, 3, 4), (35, 45, 20))[0]
        end = len(minutes)
        for selected in range(n, 0, -1):
            row = rows[selected]
            index = bisect_right(row, rng.randrange(row[end])) - 1
            hours[minutes[index] // 60] += 1
            end = before[index]
    return hours


def _thread_calls(tasks):
    return sum(1 + len(t["chain"]) for t in tasks)


def _player_sample(seed, tasks, waits):
    first, _ = split(plan.interactions(seed, post("", now=0) | {"post_id": "player"}))
    waits.append(min(t["due_ms"] for t in first) / MINUTE)
    rng = Random(f"heim-auto-v1/simulation/{seed}")
    left, groups = 4, 0
    while left:
        left -= min(left, rng.choices((1, 2, 3), (65, 25, 10))[0])
        groups += 1
    notes = []
    for i in range(4):
        thread = post(tasks[i]["character_id"], now=0) | {"post_id": f"post{i}"}
        add(thread, "c", "", now=0)
        replies, _ = split(plan.interactions(seed, thread, "c"))
        notes.append(len(replies))
        if i < groups:
            waits.append(replies[0]["due_ms"] / MINUTE)
    return groups, _thread_calls(first) + sum(notes[:groups]), _thread_calls(first) + sum(notes)


def _report(days=4000):
    """Offline capacity estimate. Attribute each post's descendants to its start day."""
    own_limit, player_limit = plan.limits(WEEKDAY)
    hours, waits = Counter(), []
    demand, roots, active, separate, grouped = [], [], [], [], []
    for seed in range(days):
        tasks = plan.daily(seed, WEEKDAY)
        own, likes = len(tasks), 0
        for i, task in enumerate(tasks):
            hours[plan.local_time(task["due_ms"], 480).hour] += 1
            thread = post(task["character_id"], now=task["due_ms"]) | {"post_id": str(i)}
            replies, reactions = split(plan.interactions(seed, thread))
            own += _thread_calls(replies)
            likes += len(reactions)
        groups, merged, independent = _player_sample(seed, tasks, waits)
        demand.append(own)
        roots.append(likes)
        grouped.append(groups)
        active.append(min(merged, player_limit))
        separate.append(min(independent, player_limit))

    for title, distribution in (("previous", _previous_hours(days)), ("current", hours)):
        blocks = [sum(distribution[h] for h in range(start, start + 6)) for start in range(0, 24, 6)]
        peak = sum(distribution[h] for h in (11, 12, 13, 18, 19, 20, 21))
        print(title, "total", distribution.total(), "six-hour blocks", blocks, "former peak", peak)
    print("uncapped", mean(demand), "over cap", sum(n > own_limit for n in demand), "post likes", mean(roots))
    print("groups", mean(grouped), "extra calls", mean(active), "first wait min median/max",
          median(waits), max(waits))
    for tier in ("economy", "standard", "active"):
        own_cap, response_cap = plan.limits(WEEKDAY, tier)
        for label, extra in (("read", [0] * days), ("merged", active), ("independent", separate)):
            calls = sorted(min(n, own_cap) + min(p, response_cap) for n, p in zip(demand, extra, strict=True))
            print(tier, label, "mean", mean(calls), "p90", calls[days * 9 // 10 - 1], "max", calls[-1])


if __name__ == "__main__":
    _report()
