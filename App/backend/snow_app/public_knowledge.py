"""Versioned public character knowledge shared by Snow product surfaces.

The immutable source corpus under ``Data/`` remains read-only.  This module
loads a small reviewed release artifact used by immersive generation and by
portable public-data exports.  User conversations cannot mutate this data.
"""

from __future__ import annotations

import json
from copy import deepcopy
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .character_appearance import MEDIA_VERSION, height_statement, valid_portrait
from .occasion_calendar import beijing_day, calendar_facts, story_opportunity
from .occasion_stories import scene_for

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PUBLIC_KNOWLEDGE_PATH = (
    PACKAGE_ROOT / "config" / "public_knowledge" / "character_relationships.v1.json"
)
DEFAULT_CHARACTER_IDENTITY_PATH = (
    PACKAGE_ROOT / "config" / "public_knowledge" / "character_identity.v1.json"
)
_WEEKDAYS = "一二三四五六日"


class PublicKnowledgeError(ValueError):
    pass


class CharacterIdentityCatalog:
    """Facts a character always knows about herself.

    Story knowledge reaches a turn through retrieval, so what a character
    "knows" depends on whether a matching chunk ranked highly.  These facts
    must not: they are present on every turn for every selectable character.
    Built by ``pipelines/build_character_identity.py``; chat cannot change them.
    """

    def __init__(self, path: Path | None = None):
        self.path = Path(path or DEFAULT_CHARACTER_IDENTITY_PATH).resolve()
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PublicKnowledgeError(f"角色事实卡无法读取：{self.path}") from exc
        if payload.get("schema_version") != 1:
            raise PublicKnowledgeError("角色事实卡 schema_version 不受支持。")
        self.version = str(payload.get("knowledge_version") or "").strip()
        if not self.version:
            raise PublicKnowledgeError("角色事实卡缺少 knowledge_version。")
        self._cards: dict[str, dict[str, Any]] = {}
        for item in payload.get("characters") or []:
            character_id = str(item.get("character_id") or "").strip()
            if not character_id or character_id in self._cards:
                raise PublicKnowledgeError("角色事实卡包含空 ID 或重复角色。")
            if not str(item.get("display_name") or "").strip():
                raise PublicKnowledgeError("角色事实卡缺少角色显示名。")
            birthday = item.get("birthday") or {}
            try:
                date(2024, int(birthday["month"]), int(birthday["day"]))
            except (KeyError, TypeError, ValueError) as exc:
                raise PublicKnowledgeError("角色事实卡的生日无效。") from exc
            if "self_description" in item and (
                not item.get("height") or not (item.get("evidence") or {}).get("height")
                or item["self_description"] != height_statement(item["height"])
            ):
                raise PublicKnowledgeError("身高自述和已核资料不一致。")
            if "portrait" in item:
                portrait = item["portrait"]
                if (not valid_portrait(item, portrait)
                        or (item.get("evidence") or {}).get("portrait") != [f"{MEDIA_VERSION}/{portrait['stage_asset_path']}"]):
                    raise PublicKnowledgeError("立绘自述缺少同一角色的审核凭据或来源。")
            self._cards[character_id] = dict(item)

    def card(self, character_id: str) -> dict[str, Any] | None:
        item = self._cards.get(str(character_id or "").strip())
        return deepcopy(item) if item else None

    def facts_text(self, character_id: str, *, default_portrait: bool = True) -> str:
        """One line of plain facts, or "" for an unknown character."""
        card = self._cards.get(str(character_id or "").strip())
        if not card:
            return ""
        birthday = card["birthday"]
        facts = [f"生日：{birthday['month']}月{birthday['day']}日"]
        if card.get("full_name") and card["full_name"] != card["display_name"]:
            facts.insert(0, f"全名：{card['full_name']}")
        if card.get("self_description"):
            facts.append(card["self_description"].rstrip("。"))
        elif card.get("height"):
            facts.append(f"身高：{card['height']}")
        if card.get("armors"):
            facts.append(f"装甲：{'、'.join(card['armors'])}")
        portrait = card.get("portrait")
        if default_portrait and portrait:
            facts.append("仅限终端默认立绘中的形象，不代表眼下穿着或动作："
                         + "".join(portrait[field] for field in ("hair", "pose", "outfit")))
        return "；".join(facts)

    def today(self, character_id: str, now: datetime, *, message: str = "", turns=(),
              first_letter_day=None) -> dict[str, Any]:
        """Use local civil time for speech and Beijing dates for occasions."""
        own_id = str(character_id or "").strip()
        day = beijing_day(now)
        celebrating = [
            (key, card["display_name"]) for key, card in self._cards.items()
            if (int(card["birthday"]["month"]), int(card["birthday"]["day"])) == (day.month, day.day)
        ]
        result = {
            "date": f"{now.year}年{now.month}月{now.day}日",
            "weekday": f"星期{_WEEKDAYS[now.weekday()]}",
            "timezone": ("北京时间" if getattr(now.tzinfo, "key", None) in {"Asia/Shanghai", "Asia/Hong_Kong"}
                         or not now.strftime("%z") else f"UTC{now:%z}"),
            "own_birthday_today": any(key == own_id for key, _name in celebrating),
            "birthdays_today": [name for key, name in celebrating if key != own_id],
            **calendar_facts(day, message),
        }
        if day != now.date():
            result["beijing_date"] = day.isoformat()
        if own_id in self._cards and (message or first_letter_day):
            theme = story_opportunity(day, result, message, turns, first_letter_day=first_letter_day)
            if theme:
                result["occasion"] = {"theme": theme, **scene_for(own_id, self._cards[own_id]["display_name"], theme)}
        return result


class PublicKnowledge:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or DEFAULT_PUBLIC_KNOWLEDGE_PATH).resolve()
        self._payload = self._load()
        self._relationships = {
            str(item["character_id"]): dict(item)
            for item in self._payload.get("formal_relationships") or []
        }

    def _load(self) -> dict[str, Any]:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PublicKnowledgeError(f"公共角色知识无法读取：{self.path}") from exc
        if payload.get("schema_version") != 1:
            raise PublicKnowledgeError("公共角色知识 schema_version 不受支持。")
        version = str(payload.get("knowledge_version") or "").strip()
        if not version:
            raise PublicKnowledgeError("公共角色知识缺少 knowledge_version。")
        seen: set[str] = set()
        for item in payload.get("formal_relationships") or []:
            character_id = str(item.get("character_id") or "").strip()
            if not character_id or character_id in seen:
                raise PublicKnowledgeError("正式关系名单包含空 ID 或重复角色。")
            if not str(item.get("display_name") or "").strip():
                raise PublicKnowledgeError("正式关系名单缺少角色显示名。")
            if not str(item.get("preferred_address") or "").strip():
                raise PublicKnowledgeError("正式关系名单缺少称呼。")
            seen.add(character_id)
        return payload

    @property
    def version(self) -> str:
        return str(self._payload["knowledge_version"])

    @property
    def schema_version(self) -> int:
        return int(self._payload["schema_version"])

    def relationship(self, character_id: str) -> dict[str, Any] | None:
        item = self._relationships.get(str(character_id or "").strip())
        return dict(item) if item else None

    def relationship_fact_rule(self, character_id: str) -> str:
        """Keep the reviewed relationship boundary present even in casual turns.

        Absence from this release means not established by the current canon,
        not a claim that the character cannot ever enter such a relationship.
        """
        if str(character_id or "").strip() in self._relationships:
            status = "当前角色与分析员的恒约关系已经确立；不要被旧剧情、猜测或普通检索片段降级。"
        else:
            status = (
                "当前角色在已确认的角色事实中尚未确立恒约；不得自称已经恒约、已婚或是分析员的妻子。"
                "这不限制自然的亲近、关心、主动提议或明确表达为将来的愿望。"
            )
        return (
            "【角色关系事实边界｜每轮有效】\n" + status
            + "亲密表达不等于正式关系事实。昵称、好感台词、时装情境、愿望、否定句及其他角色的婚姻不能升级这项事实。"
            "用户纠错应被正确理解；普通会话前提、角色上一轮误说的话或临时扮演也不能改写原作事实。"
            "只有被问及时才说明关系边界，普通聊天直接回应当前话题。"
        )

    def formal_relationships(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self._relationships.values()]

    def formal_character_ids(self) -> frozenset[str]:
        return frozenset(self._relationships)

    def preferred_addresses(self) -> dict[str, str]:
        return {
            character_id: str(item["preferred_address"])
            for character_id, item in self._relationships.items()
        }

    def formal_roster(self) -> tuple[str, ...]:
        return tuple(str(item["display_name"]) for item in self._relationships.values())

    def public_metadata(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "knowledge_version": self.version,
            "release_status": self._payload.get("release_status"),
            "policy": dict(self._payload.get("policy") or {}),
            "formal_relationship_count": len(self._relationships),
        }
