"""Seasonal Heim simulation by default. Only explicitly selected cities need a network lookup."""
from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from random import Random

import httpx

from ..occasion_calendar import calendar_facts
from .plan_rules import RULES

_QUARTERS = (
    (2, "立春", "春季"), (5, "立夏", "夏季"), (8, "立秋", "秋季"), (11, "立冬", "冬季"),
)
_SCENES = {
    "春季": ("轻柔的细雨", "云层间透着阳光", "清爽微风", "薄雾", "晴朗，风带着暖意"),
    "夏季": ("日光明亮", "有阵雨", "云层厚，空气有些闷", "晴热有风", "阴天，风里有潮气"),
    "秋季": ("天高云淡", "微凉的细雨", "风有点凉", "晴朗干爽", "薄云下有柔和的阳光"),
    "冬季": ("零星小雪", "干冷的晴天", "风冷，云层很低", "阴天有寒意", "阳光清透，风很轻"),
}


@lru_cache(maxsize=8)
def _changes(year: int) -> tuple:
    # Reuse only the reviewed offline calendar, never extrapolate solar terms.
    changes = []
    for month, term, label in _QUARTERS:
        for d in range(1, 16):
            candidate = date(year, month, d)
            if calendar_facts(candidate).get("solar_term") == term:
                changes.append((candidate, term, label))
                break
    return tuple(changes)


def season(day: date) -> tuple[str, str]:
    changes = _changes(day.year)
    if len(changes) != len(_QUARTERS):
        return "冬春夏秋"[(day.month % 12) // 3] + "季", ""
    current, transition = "冬季", ""
    for boundary, term, upcoming in changes:
        elapsed = (day - boundary).days
        if abs(elapsed) <= RULES.season_boundary_days:
            when = f"{term}前{-elapsed}天" if elapsed < 0 else f"{term}后{elapsed}天"
            transition = f"{current[0]}{upcoming[0]}交界，{when if elapsed else '今日' + term}"
        if elapsed >= 0:
            current = upcoming
    return current, transition


def simulated(account_id: str, day: date) -> str:
    """A fictional scene, stable across devices for the same account and local day."""
    label, _ = season(day)
    rng = Random(f"heim-auto-v1/base-weather/{account_id}/{day.isoformat()}")
    return rng.choice(_SCENES[label])


# Fixed public locations, rounded to 0.1 degrees. No free text, browser
# coordinates, account identifiers or request headers are forwarded.
CITIES = {
    "北京": (39.9, 116.4), "天津": (39.1, 117.2), "上海": (31.2, 121.5),
    "重庆": (29.6, 106.6), "广州": (23.1, 113.3), "深圳": (22.5, 114.1),
    "成都": (30.7, 104.1), "杭州": (30.3, 120.2), "南京": (32.1, 118.8),
    "武汉": (30.6, 114.3), "西安": (34.3, 108.9), "长沙": (28.2, 113.0),
    "石家庄": (38.0, 114.5), "太原": (37.9, 112.5), "呼和浩特": (40.8, 111.7),
    "沈阳": (41.8, 123.4), "长春": (43.9, 125.3), "哈尔滨": (45.8, 126.6),
    "合肥": (31.8, 117.2), "福州": (26.1, 119.3), "南昌": (28.7, 115.9),
    "济南": (36.7, 117.1), "郑州": (34.7, 113.6), "南宁": (22.8, 108.4),
    "海口": (20.0, 110.3), "贵阳": (26.6, 106.7), "昆明": (25.0, 102.7),
    "拉萨": (29.7, 91.1), "兰州": (36.1, 103.8), "西宁": (36.6, 101.8),
    "银川": (38.5, 106.2), "乌鲁木齐": (43.8, 87.6), "香港": (22.3, 114.2),
    "澳门": (22.2, 113.5), "台北": (25.0, 121.6), "高雄": (22.6, 120.3),
    "苏州": (31.3, 120.6), "宁波": (29.9, 121.6), "厦门": (24.5, 118.1),
    "青岛": (36.1, 120.4), "大连": (38.9, 121.6), "无锡": (31.5, 120.3),
    "珠海": (22.3, 113.6), "东莞": (23.0, 113.8), "佛山": (23.0, 113.1),
    "温州": (28.0, 120.7), "泉州": (24.9, 118.7), "三亚": (18.3, 109.5),
}
_URL = "https://api.open-meteo.com/v1/forecast"
_TTL = 3 * 3600
_MAX_AGE = 6 * 3600
_FAILURE_TTL = 30 * 60
# WMO codes from https://open-meteo.com/en/docs, rendered locally so no
# untrusted response text (including a provider error) can enter a prompt.
_CONDITIONS = {
    0: "晴", 1: "大部晴朗", 2: "多云", 3: "阴", 45: "雾", 48: "雾凇",
    51: "小毛毛雨", 53: "毛毛雨", 55: "浓密的毛毛雨", 56: "冻毛毛雨", 57: "冻毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨", 66: "小冻雨", 67: "大冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "米雪",
    80: "小阵雨", 81: "阵雨", 82: "强阵雨", 85: "小阵雪", 86: "大阵雪",
    95: "雷雨", 96: "雷雨伴冰雹", 97: "强雷雨", 99: "雷雨伴大冰雹",
}


@dataclass(frozen=True)
class Reading:
    checked: float
    observed: int
    summary: str


_cache: dict[str, Reading] = {}
_retry_after: dict[str, float] = {}
_locks: dict[str, asyncio.Lock] = {}


async def _request(city: str) -> dict:
    latitude, longitude = CITIES[city]
    params = dict(
        latitude=latitude, longitude=longitude,
        current="weather_code,temperature_2m", timeformat="unixtime",
    )
    # Deliberately separate from the model/relay client and its credentials.
    # The API network uses its server-configured CONNECT proxy for outbound TLS.
    # Ignore unrelated environment credentials, bypass rules and client settings.
    async with httpx.AsyncClient(trust_env=False, proxy=os.getenv("HTTPS_PROXY") or None,
                                 follow_redirects=False, timeout=3) as client:
        async with client.stream("GET", _URL, params=params) as response:
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.aiter_bytes(8192):
                body.extend(chunk)
                if len(body) > 16384:
                    raise ValueError("weather payload too large")
            return json.loads(body)


def _reading(response: dict, now: float) -> Reading:
    data = response["current"]
    stamp, code, temp = data["time"], data["weather_code"], data["temperature_2m"]
    if (
        type(stamp) is not int or not 0 <= now - stamp <= _MAX_AGE
        or type(code) not in (float, int) or code not in _CONDITIONS
        or type(temp) not in (float, int) or not -100 <= temp <= 70
        or response["current_units"]["temperature_2m"] != "°C"
    ):
        raise ValueError("invalid weather observation")
    return Reading(now, stamp, f"{_CONDITIONS[code]}，约{round(temp)}℃")


async def current(city: str, due_ms: int) -> str | None:
    """At most one in-flight fetch per city. Discard future and stale readings."""
    if city not in CITIES or not 0 <= time.time() - due_ms / 1000 <= _MAX_AGE:
        return None
    async with _locks.setdefault(city, asyncio.Lock()):
        now = time.time()
        value = _cache.get(city)
        if (not value or now - value.checked >= _TTL) and now >= _retry_after.get(city, 0):
            try:
                async with asyncio.timeout(4):
                    value = _reading(await _request(city), time.time())
            except (httpx.HTTPError, httpx.InvalidURL, OSError, KeyError, TypeError, ValueError,
                    RecursionError):
                _retry_after[city] = now + _FAILURE_TTL
            else:
                _cache[city] = value
        if value and value.observed <= due_ms / 1000 and 0 <= time.time() - value.observed <= _MAX_AGE:
            return value.summary
        return None
