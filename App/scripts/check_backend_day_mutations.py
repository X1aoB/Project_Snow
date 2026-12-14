"""Replay isolated BE-2/BE-3 mutations in memory with synthetic pytest fixtures."""
import argparse
import importlib.machinery
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

APP = Path(__file__).resolve().parents[1]
CASES = {
    "skip_single_preference": (
        "proactive_message", "            await require_single_enabled(subject)",
        "            pass", "test_proactive_message.py::ProactiveMessageTests::test_old_signed_consent_cannot_generate_after_settings_opt_out"),
    "skip_group_preference": (
        "group_routes", 'if not await store.call("proactive_allowed", subject, "group"):',
        "if False:", "test_group_proactive_preferences.py::test_group_server_quota_and_preference_are_independent_of_the_client_ledger"),
    "skip_group_cap": (
        "group_routes", '("group_proactive", "day", 2)', '("group_proactive", "day", 3)',
        "test_group_proactive_preferences.py::test_group_server_quota_and_preference_are_independent_of_the_client_ledger"),
    "leak_prior_summary": (
        "group_protocol_v2", 'data["history_summary"] = ""', "pass",
        "test_group_day_and_preferences.py::test_hong_kong_boundary_and_existing_snapshot[start_today-summary]"),
    "use_utc_midnight": (
        "group_protocol_v2", 'zone = ZoneInfo("Asia/Hong_Kong")', 'zone = ZoneInfo("UTC")',
        "test_group_day_and_preferences.py::test_hong_kong_boundary_and_existing_snapshot[start_today-chat]"),
    "accept_changed_context": (
        "group_protocol_v2", 'if str(UUID(bytes=bytes(raw))) != data["request_id"]:', "if False:",
        "test_group_day_and_preferences.py::test_v8_client_snapshot_recovers_through_rc05_shape_and_rejects_changed_decision"),
}


def child(name, report):
    import pytest
    module, before, after, target = CASES[name]
    path = APP / "backend" / "snow_app" / (module + ".py")
    source = path.read_text(encoding="utf-8")
    if source.count(before) != 1:
        raise ValueError("mutation anchor changed: " + name)
    class Loader(importlib.machinery.SourceFileLoader):
        def get_code(self, fullname):
            return compile(source.replace(before, after), str(path), "exec")
    class Finder:
        def find_spec(self, fullname, path_arg, target=None):
            if fullname == "backend.snow_app." + module:
                return importlib.util.spec_from_file_location(fullname, path, loader=Loader(fullname,str(path)))
            return None
    sys.meta_path.insert(0, Finder())
    sys.path.insert(0, str(APP))
    return pytest.main(["-q", "tests/" + target, "--junitxml", report])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--child", choices=CASES)
    parser.add_argument("--report")
    args = parser.parse_args()
    if args.child:
        return child(args.child,args.report)
    with tempfile.TemporaryDirectory() as temp:
        for name, (_, _, _, target) in CASES.items():
            report = str(Path(temp) / (name + ".xml"))
            process = subprocess.run([sys.executable,"-B",__file__,"--child",name,"--report",report],
                                     cwd=APP, capture_output=True, timeout=90)
            rows = ET.parse(report).findall(".//testcase") if Path(report).is_file() else []
            if (process.returncode != 1 or len(rows) != 1 or rows[0].get("name") != target.split("::")[-1]
                    or rows[0].find("failure") is None):
                print(name, "survived or runner failed", file=sys.stderr)
                return 1
            print(name, "killed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
