"""Behavioral mutation checks in child interpreters; never edit the worktree."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

APP = Path(__file__).resolve().parents[1]
CASES = [
    ("round_ordinary_words_charge_names", "group_generation",
     [('distinguish_single_names=True)', 'distinguish_single_names=False)')],
     "tests/test_group_speaker_round.py::test_only_authored_name_addresses_reserve_a_speaker_http[weather-and-food]"),
    ("round_sticker_caption_charges_speaker", "group_generation",
     [('named_speakers(authored_text, registry', 'named_speakers(block_text(data["content_blocks"]), registry')],
     "tests/test_group_speaker_round.py::test_only_authored_name_addresses_reserve_a_speaker_http[sticker-caption]"),
    ("round_publish_after_everyone", "group_speaker_round",
      [('await prepared["on_utterance"](row)', 'pass'),
       ('    if not published:\n', '    for row in published:\n        await prepared["on_utterance"](row)\n    if not published:\n')],
      "tests/test_group_speaker_round.py::test_first_validated_speaker_is_published_while_next_http_is_pending"),
    ("round_owner_only", "group_speaker_round",
      [('prepared.get("shared_memories", {}).get(cid, [])', 'sum(prepared.get("shared_memories", {}).values(), [])')],
      "tests/test_group_speaker_round.py::test_private_context_and_independent_director"),
    ("round_private_guard", "group_speaker_round", [('private_guard=private_echo)', 'private_guard=None)')],
      "tests/test_group_speaker_round.py::test_private_context_and_independent_director"),
    ("round_director_memories", "group_speaker_round", [('"eligible": optional,', '"eligible": optional, "own_memories": prepared.get("shared_memories", {}),')],
      "tests/test_group_speaker_round.py::test_private_context_and_independent_director"),
    ("round_six_addresses", "group_speaker_round", [('else list(required)', 'else list(required[:3])')],
      "tests/test_group_speaker_round.py::test_six_handles_quote_names_optional_order_unavailability"),
    ("round_gathering_three", "group_speaker_round", [('[:3] if limited', '[:4] if limited')],
      "tests/test_group_speaker_round.py::test_limited_round_three_independent_speakers[gathering]"),
    ("round_proactive_three", "group_speaker_round", [('[:3] if limited', '[:4] if limited')],
      "tests/test_group_speaker_round.py::test_limited_round_three_independent_speakers[proactive]"),
    ("round_one_parameter_repair", "group_speaker_round", [('self.repair_used = True\n                kind =', 'self.repair_used = False\n                kind =')],
      "tests/test_group_speaker_round.py::test_parameter_and_invalid_output_compete_for_one_round_repair"),
    ("round_previous_public_words", "group_speaker_round", [('"previously_spoken": previous,','"previously_spoken": [],')],
      "tests/test_group_speaker_round.py::test_private_context_and_independent_director"),
    ("blocking_speaker_rules", "group_generation", [("asyncio.to_thread(self._speaker_profile, cid, data)", "asyncio.sleep(0, result=self._speaker_profile(cid, data))")], "tests/test_group_preparation.py::test_heartbeat_runs_during_speaker_preparation"),
    ("speaker", "group_generation", [("if speaker not in candidates:", "if False:")], "test_limits_invalid_speakers_citations_and_text_performance"),
    ("candidate_limit", "group_generation", [("min(3, len(allowed))", "min(4, len(allowed))")], "test_candidate_alias_overlap_and_rotation"),
    ("utterance_limit", "group_generation", [("if len(kept) >= 3 or counts[speaker] >= 2:", "if counts[speaker] >= 2:")], "test_limits_invalid_speakers_citations_and_text_performance"),
    ("provider_limit", "group_generation", [("if self.budget.provider_calls >= self.budget.max_provider_calls:", "if False:"), ("self.budget.consume()", "self.budget.provider_calls += 1")], "test_actual_provider_boundary_rejects_third_call"),
    ("privacy", "group_logging", [("if key not in standard:", "if False:")], "test_logging_whitelist_drops_all_private_material"),
    ("speaker_repeat_limit", "group_generation", [("if len(kept) >= 3 or counts[speaker] >= 2:", "if len(kept) >= 3:")], "tests/test_group_spec_gaps.py::test_route_enforces_three_total_two_per_speaker_without_repair_for_valid_partial"),
    ("absent_alias_overlap", "group_generation", [("(-(h[1]-h[0]), h[0], h[2])", "((h[1]-h[0]), h[0], h[2])")], "tests/test_group_spec_gaps.py::test_explicit_mention_precedes_names_and_gathering_excludes_absent_group_members"),
    ("empty_summary_disposition", "group_generation", [('if exc.code == "provider_empty_response":', "if False:")], "tests/test_group_spec_gaps.py::test_summary_empty_or_invalid_content_is_one_confirmed_call_and_original_id_replay"),
    ("unknown_accounting", "group_routes", [("unknown=not isinstance(exc, GroupError)", "unknown=False")], "tests/test_group_spec_gaps.py::test_subscription_unknown_is_retained_under_original_request_id_without_another_job"),
    ("parameter_retry_budget", "group_generation", [("max_provider_http_calls=budget.max_provider_calls - budget.provider_calls", "max_provider_http_calls=1")], "tests/test_group_speaker_rules.py::test_parameter_retry_uses_shared_operation_budget[chat-False]"),
    ("repair_after_last_http", "group_generation", [("while budget.provider_calls < budget.max_provider_calls:", "for attempt in range(budget.max_provider_calls):")], "tests/test_group_speaker_rules.py::test_parameter_retry_uses_shared_operation_budget[chat-True]"),
    ("summary_parameter_retry", "group_generation", [("max_provider_http_calls=budget.max_provider_calls,", "max_provider_http_calls=1,")], "tests/test_group_speaker_rules.py::test_parameter_retry_uses_shared_operation_budget[summary-False]"),
    ("per_speaker_guard", "group_generation", [("if guard and guard(speaker, blocks, kept):", "if False:")], "tests/test_group_speaker_rules.py::test_utterances_use_each_speakers_own_guard"),
    ("peer_relationship_polarity", "group_speaker", [("for clause in affirmative_clauses(sentence):", "for clause in [sentence]:"),
        ("return unsupported_formal_claims(clause, speaker_names=first, other_names=())", "return '结婚' in clause or '妻子' in clause")], "tests/test_group_speaker_rules.py::test_member_claim_polarity_and_verified_pair"),
    ("peer_claim", "group_speaker", [("if not _named_bond(clause, names[owner], names[peer]):", "if True:")], "tests/test_group_speaker_rules.py::test_member_claim_polarity_and_verified_pair"),
    ("evidence_rank", "group_generation", [("context = mvp.retrieve(cid, text, limit=2, turn_frame=frame)", 'context = {"hits": []}')], "tests/test_group_speaker_rules.py::test_ranked_annotated_evidence_and_character_prompt_use_mainline"),
    ("evidence_annotations", "group_generation", [("story_annotations.render(index, hit[\"citation\"][\"document_id\"], hit[\"text\"])[:900]", "hit[\"text\"][:900]")], "tests/test_group_speaker_rules.py::test_ranked_annotated_evidence_and_character_prompt_use_mainline"),
    ("speaker_identity", "group_generation", [('mvp._self_knowledge_rule(character)', '""')], "tests/test_group_speaker_rules.py::test_ranked_annotated_evidence_and_character_prompt_use_mainline"),
    ("speaker_voice", "group_generation", [('mvp._character_voice_rule(character)', '""')], "tests/test_group_speaker_rules.py::test_ranked_annotated_evidence_and_character_prompt_use_mainline"),
    ("speaker_examples", "group_generation", [('context["character_expression_reference"]', '{}')], "tests/test_group_speaker_rules.py::test_ranked_annotated_evidence_and_character_prompt_use_mainline"),
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--only", nargs="+", choices=[case[0] for case in CASES])
    args = parser.parse_args()
    results = []
    for name, module, replacements, test in CASES:
        if args.only and name not in args.only:
            continue
        source = (APP / "backend/snow_app" / (module.replace(".", "/") + ".py")).read_text(encoding="utf-8")
        for before, after in replacements:
            if source.count(before) != 1:
                raise RuntimeError("mutation target not unique: " + name)
            source = source.replace(before, after)
        selector = test if "::" in test else "tests/test_group_backend.py::" + test
        program = ("import importlib, pytest\n"
                   f"m = importlib.import_module('backend.snow_app.{module}')\n"
                   f"exec(compile({source!r}, m.__file__, 'exec'), m.__dict__)\n"
                   f"raise SystemExit(pytest.main([{selector!r}, '-q', '--tb=short', '-p', 'no:cacheprovider']))\n")
        result = subprocess.run([sys.executable, "-"], input=program.encode("utf-8"),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"}, cwd=APP, capture_output=True)
        killed = result.returncode == 1 and re.search(rb"\b[1-9][0-9]* failed\b", result.stdout) is not None
        results.append({"mutation": name, "test": test, "killed": killed, "exit_code": result.returncode})
        print(name, "killed" if killed else "SURVIVED/ERROR")
        if not killed:
            print(result.stdout.decode(errors="replace")[-2500:])
            print(result.stderr.decode(errors="replace")[-2500:])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8", newline="\n")
    if not all(r["killed"] for r in results): raise SystemExit(1)


if __name__ == "__main__": main()
