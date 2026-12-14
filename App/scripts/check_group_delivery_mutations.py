"""Verify individual route regressions in disposable Python processes using synthetic HTTP."""
import argparse
import hashlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

APP = Path(__file__).resolve().parents[1]
NODE = "tests/test_group_prefix_delivery.py::"
LIVE = NODE + "test_sqlite_incremental_stream_disconnect_and_fencing[live]"
EXPIRED = NODE + "test_sqlite_incremental_stream_disconnect_and_fencing[expired-owner]"
REJECTED = NODE + "test_utterance_is_not_emitted_when_its_checkpoint_is_rejected"
LOST_ACK = NODE + "test_lost_checkpoint_ack_reconciles_each_http_without_double_charge"
ROSTER = NODE + "test_v2_published_schema_and_large_history_are_compatible_with_22_members"
CHARGE = 'self._consume_limits(connection,subject_hash,[("chat_day","day",600)],now)'

# Only the in-memory module under test changes in a child. Source files remain intact.
TRIALS = {
    "wait_for_last_speaker": ("group_delivery", "        sent=0", "        await asyncio.shield(job)\n        sent=0", LIVE),
    "publish_before_commit": ("group_delivery",
        "        await self.write(next_document,charge)\n        self.document=next_document\n        self.changed.set()",
        "        self.document=next_document\n        self.changed.set()\n        await self.write(next_document,charge)", REJECTED),
    "discard_prefix_on_lease_expiry": ("public_store", "COALESCE(response_json,:response)", ":response", EXPIRED),
    "double_charge_one_http": ("public_store", CHARGE, CHARGE + "\n                " + CHARGE, LIVE),
    "ignore_worker_ownership": ("public_store", "AND lease.owner_token=:owner AND lease.lease_expires_at>:now",
                                "AND lease.lease_expires_at>:now", LIVE),
    "ignore_committed_lost_ack": ("group_routes", 'if status not in ("processing","completed") or saved!=document:',
                                 "if True:", LOST_ACK),
    "skip_final_database_retry": ("group_routes", "                            await complete(cache_id, document)",
                                  '                            raise RuntimeError("synthetic skipped final write")',
                                  NODE + "test_final_transaction_reconciles_confirmed_speakers_without_model_retry[transient_before_commit]"),
    "hide_live_prefix": ("group_routes", 'if status=="processing" and header=="1" and cached and cached.get("utterances"):',
                        "if False:", LIVE),
    "cap_mentions_at_three": ("group_protocol_v2", "default_factory=list, max_length=22)",
                              "default_factory=list, max_length=3)", ROSTER),
}


def trial(name, output):
    import pytest
    sys.path.insert(0, str(APP))
    short, old, new, node = TRIALS[name]
    module = importlib.import_module("backend.snow_app." + short)
    filename = Path(module.__file__)
    source = filename.read_text(encoding="utf-8")
    if source.count(old) != 1:
        raise ValueError(f"mutation anchor changed in {short}")
    exec(compile(source.replace(old, new), str(filename), "exec"), module.__dict__)
    return pytest.main(["-q", "-p", "no:cacheprovider", "--tb=short", "--junitxml", str(output), node])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--trial", choices=TRIALS)
    args = parser.parse_args()
    output = args.output.resolve()
    os.chdir(APP)
    if args.trial:
        return trial(args.trial, output)
    output.mkdir(parents=True, exist_ok=True)
    results = []
    for name, (short, _, _, node) in TRIALS.items():
        xml = output / (name + ".xml")
        if xml.exists():
            raise FileExistsError(xml)
        run = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), str(xml), "--trial", name],
                             capture_output=True, text=True, errors="replace")
        cases = ET.parse(xml).findall(".//testcase") if xml.exists() else []
        expected = node.split("::")[-1]
        killed = (run.returncode == 1 and len(cases) == 1 and cases[0].get("name") == expected
                  and cases[0].find("failure") is not None)
        source = APP / "backend" / "snow_app" / (short + ".py")
        results.append({"mutation":name, "test":node, "detected":killed, "exit_code":run.returncode,
                        "source_sha256":hashlib.sha256(source.read_bytes()).hexdigest(), "junit":xml.name})
        print(f"{'DETECTED' if killed else 'UNVERIFIED'} {name}", flush=True)
        if not killed:
            print(run.stdout[-1800:], run.stderr[-1800:], flush=True)
    (output / "mutations.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    return int(not all(result["detected"] for result in results))


if __name__ == "__main__":
    sys.exit(main())
