"""Public usage attached to one operation. The browser aggregates receipts by request ID."""
from .cache_usage import cache_counts
from .public_security import redact_sensitive_text


def count(value):
    return value if type(value) is int and value >= 0 else None


def usage(raw, *, provider, model, kind, calls=None):
    raw = raw if isinstance(raw, dict) else {}
    result = {"provider": provider, "model": redact_sensitive_text(model, 200), "kind": kind,
              "provider_calls": count(raw.get("provider_calls", calls))}
    for key, alias in (("input_tokens", "prompt_tokens"), ("output_tokens", "completion_tokens"),
                       ("total_tokens", "total_tokens")):
        canonical = count(raw.get(key))
        result[key] = canonical if canonical is not None else count(raw.get(alias))
        if alias in raw:
            result[alias] = count(raw[alias])
    if result["provider_calls"] != 0:
        result.update(cache_counts(raw))
    return result


def group_usage(raw, data, operation):
    if operation == "summary":
        kind = "group_summary"
    elif data.get("trigger") == "proactive":
        kind = "group_proactive"
    else:
        kind = "gathering" if data.get("communication_channel") == "in_person" else "group_chat"
    result = usage(raw, provider=data.get("provider", ""), model=data.get("model", ""), kind=kind)
    if raw:
        result.update({key: raw[key] for key in ("accounting_status", "calls") if key in raw})
    return result


def response_usage(result, payload, kind):
    raw = result.get("usage") or (result.get("reaction") or {}).get("usage") or {}
    timings = (result.get("diagnostics") or {}).get("timings_ms") or {}
    calls = timings.get("provider_http_calls")
    if result.get("model_called") is False:
        calls = 0
    if kind in {"chat", "in_person"} and count(calls) is not None:
        raw = {**raw, "provider_calls": calls}
    result_usage = usage(raw, provider=payload.provider, model=payload.model, kind=kind, calls=calls)
    if result.get("image_input"):
        result_usage.update(image_input=True, accounting_status=result.get("accounting_status", "unknown"))
    return result_usage
