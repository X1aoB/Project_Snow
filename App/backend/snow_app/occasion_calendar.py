"""Offline civil calendar. A scene cue belongs to the current request only."""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

BEIJING = ZoneInfo("Asia/Shanghai")
KNOWLEDGE = Path(__file__).resolve().parents[2] / "config/public_knowledge"
CALENDAR = KNOWLEDGE / "calendar.beijing.v1.json"
SOLAR_TERMS = "小寒 大寒 立春 雨水 惊蛰 春分 清明 谷雨 立夏 小满 芒种 夏至 小暑 大暑 立秋 处暑 白露 秋分 寒露 霜降 立冬 小雪 大雪 冬至".split()
FESTIVALS = "元旦 除夕 春节 元宵节 清明节 端午节 七夕 中秋节 重阳节 星祈节".split()
FIXED = {"元旦": "01-01", "星祈节": "12-25"}
_EVENT = re.compile("生日|圣诞|过年|新年|节日|节气|" + "|".join(name.removesuffix("节") if name != "春节" else name
                                                       for name in FESTIVALS + SOLAR_TERMS))
_OPENING = re.compile(r"^(?:早(?:上好|安|啊)?|你好|嗨|在吗|上午好|中午好|下午好|晚上好|午安|新年好|今天是什么日子)[呀啊呢吗~～，。？！!?、\s]*$")
_DATE = re.compile(r"(?:哪天|几号|几月|什么时候|日期|是今天|今天是|明天是|还有几天)")
_STOP = re.compile(r"别提|别说|别聊|不想|不要|不聊|不提|安静|晚安|再见|睡了|离开|必须照抄|复述|翻译|台词|[「」“”『』]")


def beijing_day(now: datetime) -> date:
    return (now.astimezone(BEIJING) if now.tzinfo is not None else now).date()


def load_calendar(path: Path) -> dict[int, dict[str, date]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("schema_version") != 1 or payload.get("timezone") != "Asia/Shanghai":
        raise ValueError("Invalid Beijing calendar")
    annual = {}
    for key, row in payload["years"].items():
        year = int(key)
        if (row.get("source_url") != f"https://www.hko.gov.hk/en/gts/time/calendar/text/files/T{year}e.txt"
                or not re.fullmatch("[a-f0-9]{64}", row.get("source_sha256", ""))
                or set(row.get("festivals", {})) != set(FESTIVALS)
                or set(row.get("solar_terms", {})) != set(SOLAR_TERMS)):
            raise ValueError("Incomplete annual source")
        values = {k: date.fromisoformat(v) for k, v in (row["festivals"] | row["solar_terms"]).items()}
        terms = [values[name] for name in SOLAR_TERMS]
        if (any(v.year != year for v in values.values()) or len(set(terms)) != 24 or sorted(terms) != terms
                or any(d.month != 1 + i // 2 for i, d in enumerate(terms))
                or values["清明节"] != values["清明"] or values["除夕"] + timedelta(days=1) != values["春节"]
                or values["元宵节"] != values["春节"] + timedelta(days=14)
                or any(values[name].strftime("%m-%d") != md for name, md in FIXED.items())):
            raise ValueError("Invalid annual dates")
        annual[year] = values
    if not {2026, 2027} <= annual.keys():
        raise ValueError("Missing reference years")
    return annual


@lru_cache(maxsize=1)
def _annual():
    return load_calendar(CALENDAR)


def _dates(year: int) -> dict[str, date]:
    row = _annual().get(year)
    if row is not None:
        return row
    # Never reuse another year's lunar dates or estimate an astronomical term.
    return {name: date.fromisoformat(f"{year:04d}-{md}") for name, md in FIXED.items()}


def calendar_facts(day: date, message: str = "") -> dict:
    row = _dates(day.year)
    result = {}
    for label, names in (("festival", FESTIVALS), ("solar_term", SOLAR_TERMS)):
        for name in names:
            if row.get(name) == day:
                result[label] = name
                break
    if message and _DATE.search(message) and _EVENT.search(message):
        explicit = re.search(r"(?<!\d)([1-9][0-9]{3})年", message)
        year = int(explicit[1]) if explicit else day.year + int("明年" in message) - int("去年" in message)
        if not 1 <= year <= 9999:
            return result
        values = _dates(year)
        requested = message.replace("圣诞节", "星祈节").replace("圣诞", "星祈节")
        lookup = {}
        for name in FESTIVALS + SOLAR_TERMS:
            alias = name.removesuffix("节") if name not in {"春节", "清明节"} else name
            if alias in requested and not (name == "清明" and "清明节" in requested):
                lookup[name] = values[name].isoformat() if name in values else "该年度待核"
        if lookup:
            result["dates_requested"] = dict(list(lookup.items())[:4])
    return result


def already_introduced(day: date, turns: list, *, first_exchange: bool) -> bool:
    """Use only the speaker's bounded active history. No cross-user cache."""
    for turn in turns[-12:]:
        if not isinstance(turn, dict):
            continue
        try:
            when = datetime.fromisoformat(str(turn.get("created_at") or ""))
            if beijing_day(when) != day:
                continue
        except (ValueError, OverflowError):
            # Missing legacy timestamps and dates outside the supported
            # Beijing conversion range are both undated history.
            pass
        if (first_exchange or _EVENT.search(str(turn.get("assistant") or "")[:600])
                or _EVENT.search(str(turn.get("user") or "")[:400])):
            return True
    return False


def story_opportunity(day: date, facts: dict, message: str, turns: list, *, first_letter_day=None) -> str:
    """One theme per interaction. The character's birthday takes precedence."""
    theme = "生日" if facts["own_birthday_today"] else facts.get("festival") or facts.get("solar_term")
    if not theme:
        return ""
    if first_letter_day is not None:
        if first_letter_day != day.isoformat():
            return ""
        explicit = True
    else:
        text = message.strip()[:240]
        if not text or _STOP.search(text):
            return ""
        explicit = bool(re.search("今天.{0,4}(?:什么|啥)(?:节|日子)|今天.{0,4}节气", text))
        aliases = (theme, theme.removesuffix("节") if theme != "春节" else theme)
        explicit |= (any(alias in text for alias in aliases)
                     or theme == "星祈节" and "圣诞" in text or theme == "春节" and "新年" in text)
        if explicit and (re.search(r"明年|去年|明天|昨天|[0-9]{4}年", text) or _DATE.search(text) and "今天" not in text):
            return ""
        if not explicit and not _OPENING.fullmatch(text):
            return ""
    if already_introduced(day, turns, first_exchange=not explicit):
        return ""
    return theme
