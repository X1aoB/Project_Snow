"""Project official HKO annual text files into an offline Beijing-date calendar.

Only the local input directory is read. Use --check against the release artifact.
"""
from __future__ import annotations

import argparse
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import re


APP_ROOT = Path(__file__).resolve().parents[1]
OUTPUT = APP_ROOT / "config/public_knowledge/calendar.beijing.v1.json"
SOURCE = "https://www.hko.gov.hk/en/gts/time/calendar/text/files/T{}e.txt"
ENGLISH = (
    "Moderate Cold", "Severe Cold", "Spring Commences", "Spring Showers", "Insects Waken", "Vernal Equinox",
    "Bright & Clear", "Corn Rain", "Summer Commences", "Corn Forms", "Corn on Ear", "Summer Solstice",
    "Moderate Heat", "Great Heat", "Autumn Commences", "End of Heat", "White Dew", "Autumnal Equinox",
    "Cold Dew", "Frost", "Winter Commences", "Light Snow", "Heavy Snow", "Winter Solstice",
)
TERMS = "小寒 大寒 立春 雨水 惊蛰 春分 清明 谷雨 立夏 小满 芒种 夏至 小暑 大暑 立秋 处暑 白露 秋分 寒露 霜降 立冬 小雪 大雪 冬至".split()
WEEKDAYS = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()
LUNAR = {"春节": (1, 1), "元宵节": (1, 15), "端午节": (5, 5), "七夕": (7, 7), "中秋节": (8, 15), "重阳节": (9, 9)}
ROW = re.compile(r"(\d{4})/(\d{1,2})/(\d{1,2})\s+(\d+)((?:st|nd|rd|th) Lunar Month)?\s+(\w+)\s*(.*)")


def annual(year: int, source: bytes) -> dict:
    days, months, terms = {}, {}, {}
    expected = date(year, 1, 1)
    for line in source.decode("utf-8-sig").splitlines()[2:]:
        if not line.strip():
            continue
        row = ROW.fullmatch(line.strip())
        if not row:
            raise ValueError(f"invalid HKO row for {expected}")
        day = date(int(row[1]), int(row[2]), int(row[3]))
        if day != expected or day.year != year or row[6] != WEEKDAYS[day.weekday()]:
            raise ValueError(f"missing or misdated HKO row for {expected}")
        expected += timedelta(days=1)
        if row[5]:
            # In the HKO English text a leap month repeats the month label.
            # Keep the ordinary month (the first occurrence), e.g. May 2028.
            months.setdefault(int(row[4]), day)
        days[day] = 1 if row[5] else int(row[4])
        if row[7]:
            i = len(terms)
            if i >= 24 or row[7] != ENGLISH[i] or day.month != 1 + i // 2:
                raise ValueError(f"misplaced solar term on {day}")
            terms[TERMS[i]] = day.isoformat()
    # Lunar December may start in the previous civil year (e.g. 2027-12-28).
    if (expected != date(year + 1, 1, 1) or len(terms) != 24
            or not set(range(1, 12)) <= months.keys() <= set(range(1, 13))):
        raise ValueError(f"incomplete HKO annual table for {year}")
    festivals = {}
    for name, (month, day) in LUNAR.items():
        actual = months[month] + timedelta(days=day - 1)
        if days.get(actual) != day:
            raise ValueError(f"lunar date mismatch for {year} {name}")
        festivals[name] = actual.isoformat()
    last_day = months[1] - timedelta(days=1)
    if days.get(last_day) not in {29, 30}:
        raise ValueError(f"invalid final lunar day for {year}")
    festivals.update({"除夕": last_day.isoformat(), "清明节": terms["清明"],
                      "元旦": f"{year}-01-01", "星祈节": f"{year}-12-25"})
    return {"source_url": SOURCE.format(year), "source_sha256": hashlib.sha256(source).hexdigest(),
            "festivals": dict(sorted(festivals.items(), key=lambda pair: pair[1])), "solar_terms": terms}


def build(root: Path, first_year=2026, last_year=2030) -> dict:
    if not 2026 <= first_year <= last_year:
        raise ValueError("invalid calendar range")
    return {"schema_version": 1, "timezone": "Asia/Shanghai",
            "years": {str(year): annual(year, (root / f"T{year}e.txt").read_bytes())
                      for year in range(first_year, last_year + 1)}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, required=True)
    parser.add_argument("--last-year", type=int, default=2030)
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--write", action="store_true")
    operation.add_argument("--check", action="store_true")
    args = parser.parse_args()
    payload = build(args.source_dir, last_year=args.last_year)
    result = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    if args.write:
        OUTPUT.write_text(result, encoding="utf-8", newline="\n")
    elif OUTPUT.read_text(encoding="utf-8") != result:
        raise SystemExit("calendar differs from the supplied annual tables")
