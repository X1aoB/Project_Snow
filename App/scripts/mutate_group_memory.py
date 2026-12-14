"""Exercise memory disclosure boundaries with synthetic, signed receipts."""
from mutate_group_backend import main, CASES


if __name__ == "__main__":
    case = "tests/test_communicator_memory.py::test_only_signed_shared_events_and_promises_travel_from_single_chat"
    CASES[:] = [
        ("allow_private_statement", "group_memory",
         [('or memory.kind in {"shared_scene_event", "assistant_commitment"}', 'or True')], case),
        ("suppress_shared_visit", "group_memory",
         [('or memory.kind in {"shared_scene_event", "assistant_commitment"}', 'or memory.kind == "assistant_commitment"')], case),
        ("bypass_private_guard", "group_memory",
         [('if any(fragment in normalized for fragment in _private_fragments(memory.value)):', 'if False:')], case),
        ("disclose_short_personal_detail", "group_memory",
         [(' or _discloses_short_detail(memory, text)', '')], case),
        ("truncate_witness_sentence", "group_memory",
         [('kind=kind, value=value,', 'kind=kind, value=value[:21],')],
         "tests/test_communicator_memory.py::test_full_text_round_remembers_one_whole_meaningful_promise_from_the_last_speaker"),
    ]
    main()
