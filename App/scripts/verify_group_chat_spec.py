"""Offline C-W0 schema/example checks; does not implement or import group chat runtime.

Uses an already installed jsonschema. Missing dependencies fail without downloading.
All case payloads are synthetic; diagnostics print case names, never payloads.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

try:
    from jsonschema import Draft202012Validator, FormatChecker
except ImportError:
    raise SystemExit("jsonschema is not installed; no download was attempted") from None


APP = Path(__file__).resolve().parents[1]
SPEC = APP / "docs" / "group-chat-v1"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    schema = json.loads((SPEC / "group-chat-v1.schema.json").read_text(encoding="utf-8"))
    examples = json.loads((SPEC / "examples.json").read_text(encoding="utf-8"))
    acceptance = json.loads((SPEC / "acceptance-cases.json").read_text(encoding="utf-8"))
    # Reject external references before constructing a validator or resolving any schema.
    _assert_local_refs(schema)
    Draft202012Validator.check_schema(schema)
    by_name = {example["name"]: example for example in examples}
    outcomes: list[dict] = []

    def check(name: str, definition: str, value: dict, valid: bool) -> None:
        selected = {**schema, "$ref": f"#/$defs/{definition}"}
        errors = list(Draft202012Validator(selected, format_checker=FormatChecker()).iter_errors(value))
        outcomes.append({"case": name, "expected_valid": valid, "passed": bool(errors) != valid})

    for definition in schema["$defs"]:
        Draft202012Validator.check_schema({**schema, "$ref": f"#/$defs/{definition}"})
    for example in examples:
        check(example["name"], example["definition"], example["value"], True)

    def invalid(name: str, source: str, path: list, value=None, *, delete=False) -> None:
        example = by_name[source]
        case = deepcopy(example["value"])
        cursor = case
        for key in path[:-1]:
            cursor = cursor[key]
        if delete:
            del cursor[path[-1]]
        else:
            cursor[path[-1]] = value
        check(name, example["definition"], case, False)

    invalid("unknown_top_level", "fresh_text", ["system_prompt"], "synthetic")
    invalid("missing_protocol", "fresh_text", ["protocol"], delete=True)
    invalid("wrong_protocol", "fresh_text", ["protocol"], "public-dialogue-v2")
    invalid("invalid_uuid", "fresh_text", ["chat", "request_id"], "not-a-uuid")
    invalid("only_one_member", "fresh_text", ["chat", "members"], ["000000000001"])
    invalid("duplicate_members", "fresh_text", ["chat", "members"], ["000000000001"] * 2)
    invalid("duplicate_former_members", "fresh_text", ["chat", "former_members"], ["000000000003"] * 2)
    invalid("malformed_character_id", "fresh_text", ["chat", "members", 0], "analyst")
    invalid("oversized_credential", "fresh_text", ["chat", "credential"], "x" * 8193)
    invalid("oversized_summary", "fresh_text", ["chat", "history_summary"], "合" * 6001)
    invalid("oversized_state_characters", "fresh_text", ["chat", "state_package"], "x" * 32769)
    invalid("empty_user_text", "fresh_text", ["chat", "content_blocks", 0, "text"], "")
    invalid("text_cannot_send_action", "fresh_text", ["chat", "content_blocks", 0, "type"], "action")
    invalid("text_cannot_send_participants", "fresh_text", ["chat", "participants"], ["000000000001", "000000000002"])
    invalid("gathering_needs_participants", "fresh_gathering", ["chat", "participants"], delete=True)
    invalid("gathering_needs_id", "fresh_gathering", ["chat", "gathering_id"], delete=True)
    invalid("gathering_cannot_send_message", "fresh_gathering", ["chat", "content_blocks", 0, "type"], "message")
    invalid("thirteen_rounds", "fresh_text", ["chat", "recent_history"], [by_name["group_round"]["value"]] * 13)
    invalid("four_historical_speakers", "group_round", ["utterances"], by_name["group_round"]["value"]["utterances"] * 4)
    invalid("failed_round_not_context", "group_round", ["status"], "failed")
    invalid("zero_reply_round_not_context", "group_round", ["utterances"], [])
    invalid("historical_text_cannot_have_action", "group_round", ["utterances", 0, "content_blocks", 0, "type"], "action")
    invalid("snapshot_forbids_credential", "group_snapshot", ["envelope", "chat", "credential"], "synthetic-secret")
    invalid("summary_snapshot_forbids_credential", "summary_snapshot", ["envelope", "summary", "credential"], "synthetic-secret")
    invalid("snapshot_endpoint_protocol_bound", "group_snapshot", ["endpoint"], "/public/v2/group/chat/summarize")
    invalid("first_gathering_block_requires_performance", "first_gathering_block", ["data", "performance"], delete=True)
    invalid("later_block_forbids_performance", "first_gathering_block", ["data", "block_index"], 1)
    invalid("invalid_expression", "first_gathering_block", ["data", "performance", "expression_state"], "invented")
    invalid("invalid_motion", "first_gathering_block", ["data", "performance", "stage_motion"], "dance")
    invalid("text_result_forbids_performance", "text_result", ["utterances", 0, "performance"], {"expression_state": "neutral", "stage_motion": "none"})
    invalid("result_four_utterances", "text_result", ["utterances"], by_name["text_result"]["value"]["utterances"] * 4)
    invalid("text_output_201_chars", "model_text", ["utterances", 0, "content_blocks", 0, "text"], "合" * 201)
    invalid("model_cannot_claim_world_update", "model_text", ["state_package"], "synthetic")
    invalid("model_cannot_speak_as_user", "model_text", ["utterances", 0, "speaker"], "user")
    invalid("third_chat_call_not_receiptable", "text_result", ["usage", "provider_calls"], 3)
    invalid("second_summary_call_not_receiptable", "summary_result", ["usage", "provider_calls"], 2)
    invalid("boolean_not_fence_integer", "meta_row", ["writerFence"], True)
    invalid("record_operation_endpoint_mismatch", "request_record_row", ["operation"], "summary")
    invalid("user_row_cannot_impersonate_character", "user_message_row", ["characterId"], "000000000001")
    invalid("text_storage_forbids_performance", "character_message_row", ["performance"], {"expression_state": "neutral", "stage_motion": "none"})
    invalid("gathering_requires_world_package", "fresh_gathering", ["chat", "state_package"], "")

    # Cardinality follows the current published registry, not a hard-coded 22 in the schema.
    full_roster = deepcopy(by_name["fresh_text"]["value"])
    full_roster["chat"]["members"] = [f"{number:012x}" for number in range(1, 23)]
    check("twenty_two_members_structurally_valid", "chatEnvelope", full_roster, True)
    recovery = deepcopy(by_name["recovery_no_credential"]["value"])
    recovery["chat"]["credential"] = ""
    check("empty_recovery_credential_structurally_valid", "chatEnvelope", recovery, True)

    case_ids = [case["id"] for case in acceptance["cases"]]
    outcomes.append({"case": "acceptance_ids_unique", "passed": len(case_ids) == len(set(case_ids))})
    outcomes.append({"case": "acceptance_not_claimed_run", "passed": all(case["status"] == "required_not_run" for case in acceptance["cases"])})
    outcomes.append({"case": "schemas_local_refs_only", "passed": all(not value.startswith(("http://", "https://")) for value in _refs(schema))})
    for name, forbidden in (
        ("external_reference_rejected_before_validation", {"$defs": {"bad": {"$ref": "https://invalid.example/schema"}}}),
        ("dynamic_reference_rejected_before_validation", {"items": {"$dynamicRef": "#unsupported"}}),
    ):
        try:
            _assert_local_refs(forbidden)
        except ValueError:
            outcomes.append({"case": name, "passed": True})
        else:
            outcomes.append({"case": name, "passed": False})

    report = {
        "schema": "project-snow-group-cw0-selfcheck-1",
        "status": "passed" if all(case["passed"] for case in outcomes) else "failed",
        "recorded_at": datetime.now(ZoneInfo("America/New_York")).isoformat(),
        "schema_sha256": hashlib.sha256((SPEC / "group-chat-v1.schema.json").read_bytes()).hexdigest(),
        "definitions_checked": len(schema["$defs"]),
        "valid_examples_checked": len(examples),
        "synthetic_positive_cases": sum(case.get("expected_valid") is True for case in outcomes),
        "synthetic_negative_cases": sum(case.get("expected_valid") is False for case in outcomes),
        "future_behavior_scenarios_not_run": len(acceptance["cases"]),
        "passed": sum(case["passed"] for case in outcomes),
        "failed": sum(not case["passed"] for case in outcomes),
        "checks": outcomes,
        "scope": "Offline structural schema checks only. No server/model/PostgreSQL/browser tests.",
        "human_approval": False,
    }
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("status", "definitions_checked", "passed", "failed", "human_approval")}, ensure_ascii=False))
    for case in outcomes:
        if not case["passed"]:
            print("FAILED: " + case["case"], file=sys.stderr)
    return int(report["failed"] != 0)


def _refs(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "$ref":
                yield item
            else:
                yield from _refs(item)
    elif isinstance(value, list):
        for item in value:
            yield from _refs(item)


def _assert_local_refs(value) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "$dynamicRef":
                raise ValueError("Dynamic schema references are unsupported; no validation attempted")
            if key == "$ref" and (not isinstance(item, str) or not item.startswith("#")):
                raise ValueError("Non-local schema reference rejected; no validation attempted")
            _assert_local_refs(item)
    elif isinstance(value, list):
        for item in value:
            _assert_local_refs(item)


if __name__ == "__main__":
    raise SystemExit(main())
