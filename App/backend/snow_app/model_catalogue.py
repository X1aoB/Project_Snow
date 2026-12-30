"""Additive model discovery metadata and a short-lived per-credential cache."""
from __future__ import annotations

import asyncio
import hashlib
import re
import time
from collections import OrderedDict
from datetime import UTC, datetime
from weakref import WeakValueDictionary

from .model_capabilities import public_model_profiles


# Reviewed Chat Completions origins and inline image inputs. Evidence and
# review dates live in docs/2.1.0/chat-images.md. Keep model IDs literal.
_IMAGE_ORIGINS = {
    "openai": "https://api.openai.com/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "dashscope": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "moonshot": "https://api.moonshot.cn/v1",
    "zhipu": "https://open.bigmodel.cn/api/paas/v4",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
    "anthropic": "https://api.anthropic.com/v1/",
    "xai": "https://api.x.ai/v1",
}
_VERIFIED_IMAGE_INPUT = frozenset(
    (provider, model)
    for provider, models in {
        "openai": ("gpt-6.3-astra", "gpt-6.2-astra", "gpt-6.2-sol", "gpt-6-luna", "gpt-5.5", "gpt-5-mini",
                   "gpt-4.1", "gpt-4.1-mini", "gpt-4o", "gpt-4o-mini"),
        "deepseek": ("deepseek-flash", "deepseek-v4-flash", "deepseek-v4-flash-vision-exp"),
        "dashscope": ("qwen4-max", "qwen3.8-max", "qwen3.8-flash", "qwen3.7-plus",
                      "qwen3.7-flash", "qwen3.6-plus", "qwen3.6-flash", "qwen3.5-plus", "qwen3.5-flash"),
        "moonshot": ("kimi-k3", "kimi-k3.1-pro"),
        "zhipu": ("glm-4.6v", "glm-4.6v-flash"),
        "gemini": ("gemini-helium", "gemini-3.5-flash"),
        "xai": ("grok-4.7",),
    }.items()
    for model in models
)
_NO_IMAGE_INPUT = {"deepseek": ("deepseek-v4-pro",), "moonshot": ("kimi-k3.2-flash",)}
_OPENAI_4_SHUTDOWN = datetime(2027, 1, 14, tzinfo=UTC)


def _disabled_image_models(provider: str) -> tuple[str, ...]:
    if provider == "openai" and datetime.now(UTC) >= _OPENAI_4_SHUTDOWN:
        return ("gpt-4.1", "gpt-4.1-mini", "gpt-4o", "gpt-4o-mini")
    return _NO_IMAGE_INPUT.get(provider, ())


def supports_public_image_input(provider: str, model: str) -> bool:
    """Use this same check at dispatch, including for manually entered IDs."""
    return (provider not in {"relay", "codex_subscription"} and (provider, model) in _VERIFIED_IMAGE_INPUT
            and model not in _disabled_image_models(provider))


def image_input_config(spec) -> dict:
    official = spec.kind == "official" and _IMAGE_ORIGINS.get(spec.provider_id) == spec.base_url
    relay = spec.kind == "relay" and spec.provider_id == "relay"
    disabled = _disabled_image_models(spec.provider_id)
    return {
        "image_input_models": sorted(model for vendor, model in _VERIFIED_IMAGE_INPUT
                                     if vendor == spec.provider_id and official and model not in disabled),
        "image_input_probe": official or relay,
        "image_input_unsupported_models": list(disabled),
    }


def image_capability(spec, model: str) -> str:
    """Recheck the resolved line. A relay cannot impersonate an official origin."""
    config = image_input_config(spec)
    if not config["image_input_probe"] or not model.strip() or model != model.strip():
        return "unsupported"
    if model in config["image_input_models"] and supports_public_image_input(spec.provider_id, model):
        return "official"
    if model in config["image_input_unsupported_models"] or incompatible_model(model):
        return "unsupported"
    return "probe"


def image_chat_parameters(provider: str, model: str, body: dict) -> None:
    """Prepare the first attempt. Image calls cannot negotiate by resending."""
    if not supports_public_image_input(provider, model):
        return
    if provider in {"moonshot", "openai"}:
        body.pop("temperature", None)
        if "max_tokens" in body:
            body["max_completion_tokens"] = body.pop("max_tokens")
    if provider == "moonshot":
        body["reasoning_effort"] = "low"
    elif provider == "deepseek":
        body["thinking"] = {"type": "disabled"}
    elif provider == "dashscope":
        body["enable_thinking"] = False


_NON_CHAT = re.compile(
    r"embed|rerank|whisper|transcri|speech|realtime|audio|image|dall-e|moderation|"
    r"(?:^|[-_/.])(?:tts|asr|ocr|video|vision-generation|vocoder|imagen|veo|cogview|cogvideo|"
    r"sora|wanx|cosyvoice|paraformer|flux|midjourney|imagine)(?:$|[-_/.0-9])",
    re.I,
)
_CHAT = re.compile(
    r"^(?:gpt[-\d]|chatgpt-|o\d+(?:$|[-.])|deepseek[-\d]|qwen[-\d]|qwq-|glm[-\d]|"
    r"kimi[-\d]|moonshot[-\d]|claude[-\d]|grok[-\d]|gemini[-\d]|gemma[-\d]|"
    r"llama[-\d]|mistral[-\d])|(?:^|[-_.])chat(?:$|[-_.])",
    re.I,
)
_EXPERIMENT = re.compile(r"(?:^|[-_.])(?:preview|exp|experimental)(?:$|[-_.])", re.I)
# A relay can activate search through the model name alone (e.g. :online).
# Don't auto-select such a route, even if it is the only option. This is a
# recommendation rule, not a change to a saved model or capability check.
_SEARCH_VARIANT = re.compile(
    r"(?:^|[-_./:+])(?:online|web[-_]?search|search|deep[-_]?research|sonar)(?=$|[-_./:+\d])|联网|搜索", re.I,
)
_SNAPSHOT = re.compile(r"[-_](?:20\d{2}[-_]?\d{2}[-_]?\d{2}|(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))$")
# Reduced siblings, parameter-size labels and reasoning modes fold into the
# full model of the same family and version when it is listed.
_REDUCED = re.compile(r"(?:^|[-_.])(?:flashx?|fast|mini|lite|nano|air|haiku|small|tiny|turbo)(?=$|[-_.])", re.I)
_SIZE_LABEL = re.compile(r"(?:^|[-_.])[a-z]?\d+(?:\.\d+)?[bt](?=$|[-_.])", re.I)
_MODE = re.compile(r"(?<!non)[-_.](?:reasoning|reasoner|thinking|think)(?=$|[-_.])", re.I)
# Chat-capable models built for another job stay selectable but are no default.
_SPECIAL = re.compile(
    r"(?:^|[-_.])(?:code|coder|codex|math|vl|vision|omni|search|research|mt|translate|translation|guard)(?=$|[-_.\d])",
    re.I,
)
_TIER = (("max", 3), ("ultra", 3), ("plus", 2), ("pro", 1))
# A vendor listing can carry third-party models whose version numbers are not
# comparable with its own, so the default comes from its own family first.
_OWN_FAMILY = {
    "openai": ("gpt", "chatgpt", "o"),
    "deepseek": ("deepseek",),
    "dashscope": ("qwen", "qwq"),
    "zhipu": ("glm", "chatglm"),
    "moonshot": ("kimi", "moonshot"),
    "anthropic": ("claude",),
    "xai": ("grok",),
    "gemini": ("gemini",),
}


def _created(record):
    value = record.get("created")
    if value is None:
        value = record.get("created_at")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 253402300799:
        return int(value)
    if isinstance(value, str) and len(value) <= 50:
        try:
            instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if instant.tzinfo is not None:
                return int(instant.timestamp())
        except (ValueError, OSError, OverflowError):
            pass
    return None


# Ignore speciality endpoints even when their names start with a language model family.
_UNSUITABLE = re.compile(
    r"(?:^|[-_./:])(?:tts|asr|stt|cosyvoice|voice|funasr|paraformer|fishspeech|speaker|"
    r"ocr|translate|translation|mt|math|guard(?:rail)?|moderator|embedding|text2(?:image|video)|"
    r"i2v|t2v|t2i|i2i|omni-realtime|livetranslate|imagegen|speech|rerank|ranker|"
    r"realtime|lip-sync|avatar|vidu|music|canvas|vl-plus-ocr|wanx?|search|deep-research|"
    r"code|coder|codex|computer-use|text-moderation|safety|robotics|deepresearch)"
    r"(?=$|[-_./:\d]|flash|turbo|plus|instruct|lite|pro)", re.I,
)


def incompatible_model(name: str) -> bool:
    return bool(_NON_CHAT.search(name) or _UNSUITABLE.search(name))


def _compatible_text(record):
    """Respect explicit capability metadata; absent metadata doesn't establish compatibility."""
    methods = {"chat", "chat_completion", "chat_completions", "chat.completions", "chat-completions"}
    caps = record.get("capabilities")
    if isinstance(caps, dict):
        chat = next((caps[key] for key in ("chat", "chat_completion", "chat_completions", "chat.completions", "chat-completions")
                     if isinstance(caps.get(key), bool)), None)
        if chat is None and any(value is True and incompatible_model(str(name)) for name, value in caps.items()):
            return False
        if chat is False:
            return False
    elif isinstance(caps, list):
        chat = any(str(item).lower() in methods for item in caps)
        if not chat and any(incompatible_model(str(item)) for item in caps):
            return False
    else:
        chat = None
    for field in ("output_modalities", "outputModalities", "supported_output_modalities",
                  "input_modalities", "inputModalities", "supported_input_modalities"):
        for source in (record, record.get("architecture"), caps):
            modes = source.get(field) if isinstance(source, dict) else None
            if isinstance(modes, list) and modes and not any(str(item).lower() in ("text", "string") for item in modes):
                return False
    task = record.get("task") or record.get("pipeline_tag")
    if isinstance(task, str) and (incompatible_model(task)
                                  or task.casefold() in {"feature-extraction", "text-classification", "token-classification"}):
        return False
    return True if chat is True else None


def _kind(name, record):
    tail = name.rsplit("/", 1)[-1]
    capable = _compatible_text(record)
    if _NON_CHAT.search(name) or capable is False:
        return "non_chat"
    methods = record.get("supportedGenerationMethods")
    if isinstance(methods, list) and methods:
        return "chat" if "generateContent" in methods else "non_chat"
    return "chat" if capable or _CHAT.search(tail) else "unknown"


def _tail(name):
    return name.rsplit("/", 1)[-1].casefold()


def _family(name):
    match = re.match(r"[a-z]+", _tail(name))
    return match.group() if match else _tail(name)


def _version(name):
    """The family version only: qwen3.8, glm-5.3, claude-sonnet-4-5 -> (4, 5)."""
    bare = _SNAPSHOT.sub("", _tail(name))
    for match in re.finditer(r"(\d+(?:\.\d+)*)([a-z]*)", bare):
        digits, unit = match.groups()
        if unit in {"b", "t", "k", "m"}:
            continue  # 72b parameters, 2.4t parameters or a 128k context
        version = [int(part) for part in digits.split(".")]
        if "." not in digits:
            # claude-3-5 and claude-sonnet-4-5 write the minor version with a dash.
            minor = re.match(r"-(\d{1,2})(?![\d.a-z])", bare[match.end(1):]) if not unit else None
            if minor:
                version.append(int(minor.group(1)))
        return tuple(version)
    return ()


def _marked(name):
    tail = _tail(name)
    return bool(_REDUCED.search(tail) or _SIZE_LABEL.search(tail) or _MODE.search(tail))


def _tier(name):
    words = set(re.split(r"[-_.]", _tail(name)))
    return next((rank for word, rank in _TIER if word in words), 4)


def _default(provider, details):
    candidates = [item for item in details if item["kind"] == "chat"]
    if candidates:
        candidates = [item for item in candidates if not _SEARCH_VARIANT.search(item["id"])]
        if not candidates:
            return None, "这些型号可能产生额外的联网搜索费用，请核对后手动选择。"
    own = _OWN_FAMILY.get(provider)
    if own:
        candidates = [item for item in candidates if _family(item["id"]) in own] or candidates
    if not candidates:
        return None, "未识别到聊天模型，可从完整列表选择或手工填写。"
    candidates = [item for item in candidates if not _SPECIAL.search(_tail(item["id"]))] or candidates
    stable = [item for item in candidates if not _EXPERIMENT.search(item["id"])]
    candidates = stable or candidates
    names = {item["id"].casefold() for item in candidates}

    # Fold snapshots into the corresponding alias.
    def has_alias(item):
        name = item["id"].casefold()
        root = _SNAPSHOT.sub("", name)
        return root != name and (root in names or root + "-latest" in names)

    aliases = [item for item in candidates if not has_alias(item)]
    full = {(_family(item["id"]), _version(item["id"])) for item in aliases if not _marked(item["id"])}
    choices = [item for item in aliases
               if not _marked(item["id"]) or (_family(item["id"]), _version(item["id"])) not in full]

    def rank(item):
        version, created = _version(item["id"]), item["created"]
        return (bool(version), version, _tier(item["id"]), created is not None, created or 0, item["id"].casefold())

    best = max(choices, key=rank)
    if _version(best["id"]):
        reason = "该厂商聊天模型里版本最新的完整版；版本相同时取发布时间较新的。"
    elif best["created"] is not None:
        reason = "型号没有版本号，按厂商发布时间选择聊天模型。"
    else:
        reason = "缺少版本号和发布时间，按型号名选择聊天模型。"
    return best["id"], reason


def model_catalogue(provider, records, *, reviewed_first):
    by_id = {}
    for record in records if isinstance(records, list) else ():
        if not isinstance(record, dict) or not isinstance(record.get("id"), str):
            continue
        name = record["id"].strip()
        if not 0 < len(name) <= 200 or re.search(r"[\x00-\x1f\x7f\ud800-\udfff]", name):
            continue
        if provider == "gemini":
            name = name.removeprefix("models/")
        if not name:
            continue
        detail = {"id": name, "created": _created(record), "kind": _kind(name, record)}
        existing = by_id.get(name)
        if existing is None or (detail["created"] or 0) > (existing["created"] or 0):
            by_id[name] = detail
    reviewed = set(public_model_profiles()["openai"]) if reviewed_first else set()
    names = sorted(by_id, key=lambda name: (name not in reviewed, name))[:500]
    details = [by_id[name] for name in names]
    default, reason = _default(provider, details)
    # Preserve the v1 catalogue for older clients. The picker uses only this projection,
    # calculated before truncation so a long list of audio endpoints cannot hide chat.
    eligible = [d for d in by_id.values() if d["kind"] == "chat" and not incompatible_model(d["id"])]
    eligible.sort(key=lambda d: (d["id"] not in reviewed, d["id"]))
    eligible = eligible[:500]
    suggestion, _ = _default(provider, eligible)
    chat = [d["id"] for d in eligible]
    images = [name for name in chat if supports_public_image_input(provider, name)]
    return {"models": names, "model_details": details, "default_model": default, "default_reason": reason,
            "chat_models": chat, "recommended_chat": suggestion,
            **({"image_input_models": images} if images else {})}


class ModelCatalogueCache:
    def __init__(self, *, clock=time.monotonic):
        self.clock = clock
        self.entries = OrderedDict()
        self.locks = WeakValueDictionary()

    async def get_or_fetch(self, credential, fetch):
        # The route authenticates the sealed credential again before every hit.
        key = hashlib.sha256(credential.encode()).digest()
        lock_key = (asyncio.get_running_loop(), key)
        lock = self.locks.get(lock_key)
        if lock is None:
            lock = self.locks[lock_key] = asyncio.Lock()
        async with lock:
            entry = self.entries.get(key)
            if entry and self.clock() < entry[0]:
                self.entries.move_to_end(key)
                return entry[1]
            result = await fetch()
            self.entries[key] = (self.clock() + 600, result)
            self.entries.move_to_end(key)
            if len(self.entries) > 64:
                self.entries.popitem(last=False)
            return result
