"""Advisory local time for speech. Never a billing, lease or history-day clock."""
import re
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

HEADERS = ("X-Snow-Time-Zone", "X-Snow-Last-At", "X-Snow-Quiet")
_HM = r"(?:[01][0-9]|2[0-3]):[0-5][0-9]"
PERIODS = ((23, "深夜"), (19, "夜晚"), (17, "黄昏"), (13, "午后"),
           (11, "中午"), (8, "上午"), (5, "清晨"), (0, "深夜"))


@dataclass(frozen=True)
class Clock:
    zone: ZoneInfo
    previous: int | None
    quiet: tuple[str, str] | None


def from_headers(headers) -> Clock | None:
    # The device supplies a zone, never "now". Do not interpolate raw headers.
    name = headers.get(HEADERS[0], "")
    if not re.fullmatch(r"[a-zA-Z0-9_+/-]{1,80}", name):
        return None
    try:
        zone = ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError):
        return None
    last = headers.get(HEADERS[1], "")
    previous = int(last) if re.fullmatch(r"[1-9][0-9]{12}", last) else None
    quiet = None
    match = re.fullmatch(f"({_HM})-({_HM})", headers.get(HEADERS[2], ""))
    if match and match[1] != match[2]:
        quiet = (match[1], match[2])
    return Clock(zone, previous, quiet)


request_clock: ContextVar[Clock | None] = ContextVar("speech_clock", default=None)


def utc_now():
    return datetime.now(UTC)


def local_now() -> datetime | None:
    clock = request_clock.get()
    return utc_now().astimezone(clock.zone) if clock else None


def quiet_now() -> bool:
    clock = request_clock.get()
    if not clock or not clock.quiet:
        return False
    start, end = clock.quiet
    time = utc_now().astimezone(clock.zone).strftime("%H:%M")
    return start <= time < end if start < end else time >= start or time < end


def period(hour: int) -> str:
    return next(label for start, label in PERIODS if hour >= start)


def _distance(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds}秒"
    if seconds < 3600:
        return f"{seconds // 60}分钟"
    if seconds < 86400:
        return f"{seconds // 3600}小时{seconds % 3600 // 60}分钟"
    return f"{seconds // 86400}天{seconds % 86400 // 3600}小时"


def note(now=None) -> str:
    clock = request_clock.get()
    if not clock:
        return ""
    now = now or local_now()
    stamp = f"{now:%Y-%m-%d} 星期{'一二三四五六日'[now.weekday()]} {now:%H:%M} UTC{now:%z}"
    elapsed = ""
    if clock.previous and clock.previous <= int(now.timestamp() * 1000):
        seconds = (int(now.timestamp() * 1000) - clock.previous) // 1000
        elapsed = "，距本轮前最后的回复约" + _distance(seconds)
    return (f"\n分析员当地此刻 {stamp}（{period(now.hour)}）{elapsed}。"
            "按实际间隔和昼夜接话，过零点不等于久别。不必报时或猜他的作息。")
