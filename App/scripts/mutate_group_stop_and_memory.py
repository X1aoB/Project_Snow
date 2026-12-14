"""C-N16 service-boundary faults; all HTTP and all dialogue data are synthetic."""
from mutate_group_backend import CASES, main


if __name__ == "__main__":
    stop = "tests/test_group_stop.py::"
    memory = "tests/test_communicator_memory.py::"
    CASES[:] = [
        ("lost_ack_keeps_unsent_charge","public_store",
         [('if withdraw_revision is not None:', 'if withdraw_revision is not None: return old\n            if withdraw_revision is not None:')],
         stop+"test_stop_during_lost_reservation_ack_refunds_only_unsent_http[1]"),
        ("stop_allows_next_reservation", "public_store",
         [('if charge or document.get("usage") == old["usage"]:', 'if not charge and document.get("usage") == old["usage"]:')],
         stop+"test_stop_between_speakers_reserves_no_next_http_and_replays_same_result"),
        ("stop_only_changes_browser", "public_store",
         [('document = {**document, "disposition":"stopped"}','document = {**document, "disposition":"partial"}')],
         stop+"test_stop_across_workers_keeps_prefix_and_actual_charges[False-False]"),
        ("stop_loses_inflight_usage", "public_store",
         [('if charge or document.get("usage") == old["usage"]:', 'if True:')],
         stop+"test_stop_across_workers_keeps_prefix_and_actual_charges[True-False]"),
        ("stop_exposes_foreign_record","public_store",
         [('if row["subject_hash"] != subject_hash or row["request_hash"] != request_hash:\n                return "conflict", None',
           'if False:\n                return "conflict", None')],
         stop+"test_stop_across_workers_keeps_prefix_and_actual_charges[False-False]"),
        ("stop_before_stream_can_generate","public_store",
         [('args = {"id": request_id, "subject": subject_hash, "digest": request_hash, "now": now,',
           'args = {"id": request_id+":orphan", "subject": subject_hash, "digest": request_hash, "now": now,')],
         stop+"test_stop_arrives_before_stream_with_no_charge_and_completed_wins"),
        ("recovery_omits_inflight_first_call","group_routes",
         [('and envelope["protocol"]=="public-group-chat-v2"):', 'and cached and cached.get("utterances") and envelope["protocol"]=="public-group-chat-v2"):')],
         stop+"test_stop_across_workers_keeps_prefix_and_actual_charges[True-False]"),
        ("memory_records_questions","group_memory",
         [('if _eligible_statement(sentence):','if True:')],
         memory+"test_greetings_questions_plans_and_major_topics_leave_no_transcript"),
        ("memory_invents_shared_action","group_memory",
         [('and DialogueV2Service.ordinary_action_pair(action, sentence)):', 'and True):')],
         memory+"test_gathering_shared_action_requires_both_present_actions_once_per_person"),
        ("group_memory_limited_to_one_owner","group_memory",
         [('for owner in _audience(data):','for owner in _audience(data)[:1]:')],
         memory+"test_full_text_round_remembers_one_whole_meaningful_promise_from_the_last_speaker"),
        ("group_uses_64k_legacy_limit","group_contracts",
         [('GROUP_V2_MAX_BYTES if v2 else 65536', '65536')],
         "tests/test_group_memory_capacity.py::test_22_owners_with_12_real_maximum_proofs_and_12_full_rounds"),
    ]
    main()
