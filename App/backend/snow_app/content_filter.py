"""Local text matching only. No account, forum, prompt, or network dependencies."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

_REQUIRED = ("self_harm", "politics", "sexual", "illegal")
_CATEGORIES = (*_REQUIRED, "privacy", "spam", "abuse", "other")
_MAX_BYTES = 2 * 1024 * 1024


def compact(value: str) -> str:
    """Fold width, discard decorations and separators, retain letters and digits."""
    # Hangul fillers (including compatibility U+3164) are invisible letters.
    return "".join(c for c in unicodedata.normalize("NFKC", value).casefold()
                   if c.isalnum() and c not in "\u115f\u1160")


# Reserved test markers from the preview, documentation and storage/Heim fixtures.
_SAMPLES = {"样本甲", "样本乙", "样本丙", "样本丁", "样本a", *(compact("模拟" + k) for k in _REQUIRED)}


@dataclass(frozen=True, repr=False)
class Filter:
    aliases: dict[int, str]
    # Group by length for a bounded scan independent of the number of terms.
    terms: dict[int, dict[str, str]]
    sample: bool = False

    def category(self, value: str) -> str | None:
        text = compact(value).translate(self.aliases)
        found = None
        for length, terms in self.terms.items():
            for pos in range(len(text) - length + 1):
                hit = terms.get(text[pos:pos + length])
                if hit == "self_harm":
                    return hit
                found = found or hit
        return found


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate configuration field")
    return result


def _token(value: str) -> str:
    if not isinstance(value, str) or any(0xD800 <= ord(c) <= 0xDFFF for c in value):
        raise ValueError("invalid filter string")
    return compact(value)


@lru_cache(maxsize=1)
def _parse(data: bytes) -> Filter:
    config = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique)
    if (not isinstance(config, dict) or config.keys() - {"version", "terms", "aliases"}
            or type(config.get("version")) is not int or config["version"] != 1):
        raise ValueError("invalid filter version")
    groups, replacements = config["terms"], config.get("aliases", {})
    if (not isinstance(groups, dict) or not set(_REQUIRED) <= groups.keys()
            or groups.keys() - set(_CATEGORIES) or not isinstance(replacements, dict)):
        raise ValueError("invalid categories")
    aliases = {}
    for source, target in replacements.items():
        a, b = _token(source), _token(target)
        if len(source) != 1 or len(target) != 1 or len(a) != 1 or len(b) != 1 or ord(a) in aliases:
            raise ValueError("expected single character aliases")
        aliases[ord(a)] = b
    if any(ord(c) in aliases and aliases[ord(c)] != c for c in aliases.values()):
        raise ValueError("chained aliases")
    terms: dict[int, dict[str, str]] = {}
    samples = _SAMPLES | {word.translate(aliases) for word in _SAMPLES}
    sample = False
    for category in _CATEGORIES:
        if category not in groups:
            continue
        values = groups[category]
        if not isinstance(values, list) or not values:
            raise ValueError("expected a nonempty term list")
        for value in values:
            word = _token(value).translate(aliases)
            if not 1 <= len(word) <= 64:
                raise ValueError("invalid term length")
            if terms.setdefault(len(word), {}).setdefault(word, category) != category:
                raise ValueError("ambiguous normalized category")
            sample |= word in samples
    return Filter(aliases, terms, sample)


def read_local_file(path: Path, limit: int = _MAX_BYTES) -> bytes:
    """Bound a local read, refusing special files, symlinks and concurrent replacement."""
    source = Path(path)
    if source.drive.startswith("\\\\"):
        raise ValueError("nonlocal input")
    before = source.lstat()
    if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= limit:
        raise ValueError("invalid input file")

    def opener(name, flags):
        return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))

    with open(source, "rb", opener=opener) as stream:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
            raise ValueError("changed input file")
        data = stream.read(limit + 1)
    after = source.lstat()
    if (not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns
            or not before.st_size == len(data) == after.st_size):
        raise ValueError("changed input file")
    return data


def filter_pin(settings) -> str | None:
    """Only an explicit local development context may use an unpinned fixture."""
    pin = getattr(settings, "world_filter_sha256", "")
    return pin or (None if getattr(settings, "allow_insecure_dev", False) is True else "")


def load_filter(path: Path | None, *, expected_sha256: str | None = None) -> Filter | None:
    """Read fresh bytes. None permits offline inspection, an empty required pin fails closed."""
    if not path:
        return None
    try:
        if expected_sha256 is not None and (
                not isinstance(expected_sha256, str) or len(expected_sha256) != 64):
            return None
        data = read_local_file(path)
        if expected_sha256 is not None and hashlib.sha256(data).hexdigest() != expected_sha256.lower():
            return None
        result = _parse(data)
        return None if result.sample and expected_sha256 is not None else result
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        return None
