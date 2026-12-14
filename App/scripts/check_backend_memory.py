"""Replay both unmodified rc.05 wire readers and exercise BE-4 guards against synthetic mutations."""
from __future__ import annotations

import argparse
from dataclasses import replace
import importlib
from pathlib import Path
import subprocess
import sys
import types
from uuid import uuid4

APP = Path(__file__).resolve().parents[1]
BASE = "44be9765a8dd747ce2714bb3da6c182162c6824d"
PACKAGE = "backend.snow_app"
MUTATIONS = {
    "owner": ("or payload.character_id not in source[\"owners\"]", "", "test_changed_source_or_ineligible_content_is_rejected"),
    "source": ('if source["digest"] != _digest(payload.text, payload.paired_text):', "if False:", "test_changed_source_or_ineligible_content_is_rejected"),
    "privacy": ("or _PRIVATE.search(normalized)", "", "test_selection_excludes_secret_plans_and_relabelled_actions_at_origin"),
    "limit": ('("remember_hour", "hour", 60)', '("remember_hour", "hour", 61)', "test_memory_rate_bucket_is_independent_of_paid_calls"),
    "length": ('+ bool(payload.paired_text) > 160:', '+ bool(payload.paired_text) > 2000:', "test_changed_source_or_ineligible_content_is_rejected"),
}


def historical(module):
    path = "App/backend/snow_app/" + module + ".py"
    source = subprocess.check_output(["git", "show", f"{BASE}:{path}"], cwd=APP)
    if module == "session_context":
        source = source.replace(b"from .public_contracts import", b"from .be01_old_public_contracts import")
    name = PACKAGE + ".be01_old_" + module
    loaded = types.ModuleType(name)
    loaded.__package__ = PACKAGE
    sys.modules[name] = loaded
    exec(compile(source, BASE + ":" + path, "exec"), loaded.__dict__)
    return loaded


def compatibility():
    from backend.snow_app.manual_memory import RememberRequest, remember, source_options
    from backend.snow_app.session_context import verify_session_memory
    from tests.test_public_api import _settings
    old_model = historical("public_contracts")
    old = historical("session_context")
    settings = replace(_settings(), session_memory_v2=True)
    rid, segment = uuid4(), uuid4()
    binding = {"character_id": "000000000001", "subject_hash": "fixture"}
    text = "我喜欢白色的栀子花。"
    previous = old_model.SessionMemory(memory_id="old-test", kind="user_statement", value=text,
                                       source_request_id=rid, segment_id=segment)
    prior_token = old.sign_session_memory(settings, previous, **binding)
    assert verify_session_memory(settings, prior_token, **binding).model_dump(mode="json") == previous.model_dump(mode="json")
    source = source_options(settings, "fixture", request_id=rid, segment_id=segment, day="2026-12-05", channel="text",
        audience=[binding["character_id"]], user_blocks=[{"type":"message","text":text}], utterances=[])[0]
    current = remember(settings, "fixture", RememberRequest(kind="user_statement", text=text,
                       character_id=binding["character_id"], source_proof=source["source_proof"]))
    restored = old.verify_session_memory(settings, current["proof"], **binding)
    assert restored.model_dump(mode="json") == old_model.SessionMemoryCandidate.model_validate(current).memory.model_dump(mode="json")
    print("rc.05 -> be.01 -> rc.05: both signed receipts read successfully")


def mutated(name):
    import pytest
    module = importlib.import_module(PACKAGE + ".manual_memory")
    source = Path(module.__file__).read_text(encoding="utf-8")
    old, new, target = MUTATIONS[name]
    assert source.count(old) == 1
    exec(compile(source.replace(old, new), module.__file__, "exec"), module.__dict__)
    return pytest.main(["-q", "-p", "no:cacheprovider", "tests/test_manual_memory.py::" + target])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    sys.path.insert(0, str(APP))
    if args.mutation:
        raise SystemExit(mutated(args.mutation))
    compatibility()
    for name in MUTATIONS:
        check = subprocess.run([sys.executable, "-B", __file__, "--mutation", name], cwd=APP, capture_output=True)
        if check.returncode != 1 or b" failed" not in check.stdout:
            raise SystemExit("mutation not detected: " + name)
        print("Detected:", name)
