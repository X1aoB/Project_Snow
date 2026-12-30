"""All default activity settings, expressed in local minutes and relative weights."""
from __future__ import annotations

from dataclasses import dataclass

from ..mvp_policy import MVP_CHARACTER_BY_NAME

# Draft activity levels for review. This is a preference for posting only.
TIERS = {
    "爱发": (4, ("伊切尔", "卜卜", "妮塔", "芙提雅", "芬妮", "苔丝")),
    "偶尔": (2, ("克罗瑞娜", "凯茜娅", "安卡希雅", "恩雅", "晴", "猫汐尔", "米娅", "肴", "茉莉安", "薇蒂雅")),
    "很少": (1, ("奈莉德", "琴诺", "瑟瑞斯", "胧嫣", "辰星", "里芙")),
}
POST_WEIGHTS = {
    MVP_CHARACTER_BY_NAME[name].character_id: weight
    for weight, members in TIERS.values()
    for name in members
}


@dataclass(frozen=True)
class Rules:
    daily_posts: int = 6
    own_calls: int = 16
    occasion_calls: int = 24
    player_calls: int = 30
    rest_days: int = 2
    posting_window: tuple = (0, 24 * 60)
    quiet: tuple = (23 * 60, 8 * 60)
    comment_counts: tuple = ((0, 1, 2, 3, 4), (20, 30, 25, 15, 10))
    player_comment_counts: tuple = ((1, 2, 3), (25, 45, 30))
    per_post: int = 8
    per_player_post: int = 5
    author_reply: float = .50
    other_reply: float = .20
    return_reply: float = .25
    join_player: float = .30
    post_likes: tuple = (2, 9)
    player_post_likes: tuple = (3, 9)
    comment_likes: tuple = (0, 2)
    early_like: float = .60
    like_window: tuple = (60, 360)
    first_comment: tuple = (3, 60)
    last_comment: int = 360
    reply: tuple = (2, 60)
    wait_windows: tuple = (((2, 10), (10, 45), (45, 120)), (30, 45, 25))
    nearby_weight: int = 8
    related_weight: int = 4
    recent_factor: float = .35
    short: float = .30
    topics: tuple = (("schedule", "hobby", "nearby", "weather"), (40, 25, 20, 15))
    max_holiday_fraction: float = .50
    holiday_chance: float = .40
    max_weather: int = 1
    season_boundary_days: int = 7


RULES = Rules()

# Independent of the speaker weights. Six places remain available to the daily
# authors even at the lowest level. The previous release's limits are the ceiling.
BUDGETS = {
    "economy": dict(ordinary=RULES.daily_posts, occasion=RULES.daily_posts, player=4),
    "standard": dict(ordinary=10, occasion=14, player=12),
    "active": dict(ordinary=RULES.own_calls, occasion=RULES.occasion_calls, player=RULES.player_calls),
}
