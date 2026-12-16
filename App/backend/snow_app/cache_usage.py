"""Provider-reported cache usage only. No prompt text, keys, prices or per-user state."""

HIT = "prompt_cache_hit_tokens"
MISS = "prompt_cache_miss_tokens"


def _number(value):
    return type(value) is int and 0 <= value <= 2**53 - 1


def cache_counts(raw):
    """Only publish a split for one complete, internally consistent input count."""
    if not isinstance(raw, dict) or raw.get("accounting_status") == "unknown":
        return {}
    total = raw.get("input_tokens", raw.get("prompt_tokens"))
    if not _number(total) or not total:
        return {}
    # Common direct counters (DeepSeek) and the standard chat/response nested shape.
    if HIT in raw or MISS in raw:
        hits = raw.get(HIT)
    else:
        details = raw.get("prompt_tokens_details") or raw.get("input_tokens_details")
        hits = details.get("cached_tokens") if isinstance(details, dict) else None
    if not _number(hits) or hits > total:
        return {}
    misses = raw.get(MISS, total - hits)
    if not _number(misses) or misses + hits != total:
        return {}
    return {HIT: hits, MISS: misses}


def combined_cache(receipts):
    """An omitted receipt, e.g. an interrupted repair, is not a zero-hit request."""
    rows = [cache_counts(item) for item in receipts]
    if not rows or not all(rows):
        return {}
    return {key: sum(row[key] for row in rows) for key in (HIT, MISS)}
