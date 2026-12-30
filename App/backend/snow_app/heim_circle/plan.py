"""Deterministic, prose-free Heim tasks. Neither the RNG nor the plan holds a credential."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from random import Random

from ..group_generation import GroupSources, named_speakers
from ..occasion_calendar import calendar_facts
from ..public_knowledge import CharacterIdentityCatalog
from .plan_rules import BUDGETS, POST_WEIGHTS, RULES

_MINUTE = 60_000
_DAY = 24 * 60
_REGISTRY = GroupSources(None).registry()
_IDENTITY = CharacterIdentityCatalog()
BIRTHDAYS = {cid: _IDENTITY.card(cid)["birthday"] for cid in _REGISTRY}


def local_time(ms: int, offset: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, timezone(timedelta(minutes=offset)))


def birthdays(day: date) -> tuple[str, ...]:
    return tuple(
        cid for cid, birthday in BIRTHDAYS.items()
        if (birthday["month"], birthday["day"]) == (day.month, day.day)
    )


def limits(day: date, tier: str = "active") -> tuple[int, int]:
    special = calendar_facts(day).get("festival") or birthdays(day)
    budget = BUDGETS[tier]
    return budget["occasion" if special else "ordinary"], budget["player"]


def context(service, subject_hash, due_ms, offset) -> dict:
    """Only the immutable public daily scene and graph are relevant for sampling."""
    day = local_time(due_ms, offset).date()
    state = service.chat._default_state(subject_hash, schedule_day=day)
    return {"presence": state["presence"], "edges": service.chat.repository.graph_edges()}


def in_quiet(due_ms, offset, quiet) -> bool:
    """Only for deciding whether to notify. It never changes publication time."""
    minute = (due_ms // _MINUTE + offset) % _DAY
    start, end = quiet
    return (minute - start) % _DAY < (end - start) % _DAY


_SLOTS = tuple(m for m in range(*RULES.posting_window) if m % 60)


def _choose(rng, weights, n, *, required=()):
    """Weighted sampling without replacement in registry order, required speakers first."""
    pool = dict(weights)
    actors = []
    for cid in required:
        if cid in pool and len(actors) < n:
            actors.append(cid)
            del pool[cid]
    while pool and len(actors) < n:
        cid = rng.choices(list(pool), weights=list(pool.values()))[0]
        actors.append(cid)
        del pool[cid]
    return actors


def _task(rng, kind, cid, due_ms, *, post_id=None, comment_id=None, topic="", player=False,
          forced=False, chain=()):
    return {
        "kind": kind, "character_id": cid, "due_ms": due_ms, "post_id": post_id,
        "comment_id": comment_id, "topic": topic, "player": player, "forced": forced,
        "short": kind != "like" and rng.random() < RULES.short, "chain": list(chain),
    }


def _authors(rng, day, previous, birthday_ids):
    """Count today's existing speakers against the same six-person quota."""
    quota = RULES.daily_posts
    pool, resting = {}, {}
    for cid, weight in POST_WEIGHTS.items():
        gap = (day - previous[cid]).days if cid in previous else None
        if gap is not None and gap <= 0:
            quota -= int(gap == 0)
        elif gap is None or gap > RULES.rest_days or cid in birthday_ids:
            pool[cid] = weight
        else:
            resting.setdefault(gap, {})[cid] = weight
    actors = _choose(rng, pool, quota, required=birthday_ids)
    # Normally the 22-person roster always leaves at least 10 eligible.
    # A denser legacy schedule uses the longest-rested candidates first.
    for gap in sorted(resting, reverse=True):
        if len(actors) >= quota:
            break
        actors.extend(_choose(rng, resting[gap], quota - len(actors)))
    return actors


def daily(account_id, day: date, *, offset=480, quiet=RULES.quiet, last_posts=None, weather=True):
    """Daily publication is independent of the quiet period for reminders."""
    seed = f"heim-auto-v1/daily/{account_id}/{day.isoformat()}"
    birthday_ids = birthdays(day)
    festival = calendar_facts(day).get("festival")
    draw = Random(seed + "/authors")
    actors = _authors(draw, day, last_posts or {}, birthday_ids)
    slots = sorted(Random(seed + "/times").sample(_SLOTS, len(actors)))
    draw.shuffle(actors)
    rng = Random(seed + "/topics")

    base = int(datetime.combine(day, time.min, timezone(timedelta(minutes=offset))).timestamp()) * 1000
    holidays_left = int(len(actors) * RULES.max_holiday_fraction) if festival else 0
    weather_left = RULES.max_weather if weather else 0
    tasks = []
    for cid, minute in zip(actors, slots, strict=True):
        if cid in birthday_ids:
            topic = "birthday"
        elif holidays_left and rng.random() < RULES.holiday_chance:
            topic = "festival"
            holidays_left -= 1
        else:
            topics, weights = RULES.topics
            available = {name: weight for name, weight in zip(topics, weights, strict=True)
                         if name != "weather" or weather_left}
            topic = _choose(rng, available, 1)[0]
            if topic == "weather":
                weather_left -= 1
        tasks.append(_task(rng, "post", cid, base + minute * _MINUTE, topic=topic))
    # One seasonal angle inside a regular post keeps the underlying topic mix.
    regular = [t for t in tasks if t["topic"] in ("schedule", "hobby", "nearby")]
    if regular:
        rng.choice(regular)["seasonal"] = True
    return tasks


def colocated(presence: dict, actor: str) -> tuple[str, ...]:
    location = presence.get(actor, {}).get("location")
    # "个人房间" refers to different rooms even when the label is identical.
    if not location or location == "个人房间":
        return ()
    return tuple(
        cid for cid in _REGISTRY
        if cid != actor and presence.get(cid, {}).get("location") == location
    )


def _relations(edges):
    # Same verified character edges as group_generation.GroupSources.relations.
    # No analytical labels, document excerpts or relationship claims go to the model.
    pairs = set()
    for edge in edges:
        if edge.get("review_status") != "verified":
            continue
        a, b = (str(edge.get(k, "")).removeprefix("character:") for k in ("from_id", "to_id"))
        if a != b and a in _REGISTRY and b in _REGISTRY:
            pairs.add((a, b))
            pairs.add((b, a))
    return pairs


def _weights(actor, presence, pairs, recent, *, anchor=None):
    # A player has no character location. In a directed conversation, use
    # the addressed teammate as the context without excluding her from the draw.
    reference = anchor or actor
    nearby = colocated(presence, reference)
    result = {}
    for cid in _REGISTRY:
        if cid != actor:
            weight = RULES.related_weight if (reference, cid) in pairs else 1
            if cid in nearby:
                weight = RULES.nearby_weight
            result[cid] = weight * (RULES.recent_factor if cid in recent else 1)
    return result


def _mentions(entry):
    return named_speakers(entry["text"], _REGISTRY, distinguish_single_names=True)


def _player_delay(rng):
    return rng.randint(*rng.choices(*RULES.wait_windows)[0])


def _responders(rng, post, weights, names):
    player = not post["character_id"]
    counts = RULES.player_comment_counts if player else RULES.comment_counts
    n = max(rng.choices(*counts)[0], min(len(names), max(counts[0])))
    return _choose(rng, weights, n, required=names)


def _discussion(rng, post, actors, presence, pairs, recent):
    """Reserve a finite chain when selecting first-level comments.

    Only the next line is enqueued once its parent exists. A failed or
    deleted parent therefore cannot trigger descendants or a paid repair.
    """
    author = post["character_id"]
    left = (RULES.per_post if author else RULES.per_player_post) - len(actors)
    chains = []
    for cid in actors:
        chain = []
        if left:
            if author and rng.random() < RULES.author_reply:
                chain.append(author)
                if left >= 2 and rng.random() < RULES.return_reply:
                    chain.append(cid)
            elif rng.random() < (RULES.other_reply if author else RULES.author_reply):
                # For a player post a teammate can join, never simulate the player.
                pool = _weights(cid, presence, pairs, recent)
                pool.pop(author, None)
                chain = _choose(rng, pool, 1)
                if not author and left >= 2 and rng.random() < RULES.return_reply:
                    chain.append(cid)
        left -= len(chain)
        chains.append(chain)
    return chains


def _target_actor(post, entry, seed, presence, pairs, recent):
    """Prefer the referenced speaker, then the author, then a participant."""
    comments = post.get("comments", ())
    if entry.get("reply_to"):
        for comment in comments:
            if comment["comment_id"] == entry["reply_to"] and comment["character_id"]:
                return comment["character_id"]
    if post["character_id"]:
        return post["character_id"]
    for comment in comments:
        if comment["character_id"]:
            return comment["character_id"]
    if post.get("liked_by"):
        return post["liked_by"][0]
    # The author added a note before the first reaction. Reuse the seeded
    # first responder rather than drawing a different actor for every note.
    names = _mentions(post)
    weights = _weights("", presence, pairs, recent, anchor=names[0] if names else None)
    return _responders(Random(seed), post, weights, names)[0]


def interactions(account_id, post, comment_id=None, *, offset=480, quiet=RULES.quiet,
                 presence=None, edges=(), recent=(), parent=None):
    """Plan reactions to exactly one new post or comment from Feed.tree."""
    post_id = post["post_id"]
    entry = post
    if comment_id:
        entry = next((c for c in post.get("comments", ()) if c["comment_id"] == comment_id), None)
        if not entry:
            return []
    seed = f"heim-auto-v1/react/{account_id}/{post_id}"
    rng = Random(f"{seed}/{comment_id}" if comment_id else seed)
    actor, start = entry["character_id"], entry["created_ms"]
    presence, pairs = presence or {}, _relations(edges)
    names = _mentions(entry) if not actor else []
    weights = _weights(actor, presence, pairs, recent, anchor=names[0] if names else None)
    target = {"post_id": post_id, "comment_id": comment_id}
    result = []

    if not comment_id:
        actors = _responders(rng, post, weights, names)
        chains = _discussion(rng, post, actors, presence, pairs, recent)
        first = rng.randint(*RULES.first_comment)
        for index, (cid, chain) in enumerate(zip(actors, chains, strict=True)):
            delay = first if not index else rng.randint(first, RULES.last_comment)
            due = start + (delay if actor else _player_delay(rng)) * _MINUTE
            result.append(_task(rng, "comment", cid, due, player=not actor, chain=chain,
                                forced=cid in names, **target))
    elif not actor:
        primary = _target_actor(post, entry, seed, presence, pairs, recent)
        weights = _weights("", presence, pairs, recent, anchor=primary)
        required = list(dict.fromkeys([primary, *names]))
        n = 2 if len(required) > 1 or rng.random() < RULES.join_player else 1
        partners = _weights(primary, presence, pairs, recent)
        actors = [primary, *_choose(rng, partners, n - 1, required=names)]
        for cid in actors:
            due = start + _player_delay(rng) * _MINUTE
            result.append(_task(rng, "reply", cid, due, player=True, forced=cid in required, **target))
    elif parent and parent.get("chain"):
        cid, *chain = parent["chain"]
        due = start + rng.randint(*RULES.reply) * _MINUTE
        result.append(_task(rng, "reply", cid, due, chain=chain, player=parent["player"], **target))

    bounds = RULES.post_likes if actor else RULES.player_post_likes
    if comment_id:
        bounds = RULES.comment_likes
    missing = [cid for cid in names if all(t["character_id"] != cid for t in result)]
    count = max(rng.randint(*bounds), min(len(missing), bounds[1]))
    first_hour, last = RULES.like_window
    for cid in _choose(rng, weights, count, required=missing):
        delay = (rng.randint(1, first_hour) if rng.random() < RULES.early_like
                 else rng.randint(first_hour + 1, last))
        result.append(_task(rng, "like", cid, start + delay * _MINUTE, player=not actor,
                            forced=cid in missing, **target))
    return result
