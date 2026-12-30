"""Workflow selection, not a count of green check marks."""
import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

from scripts.ci_release_gate import BROWSER_PARTS, REUSABLE, require_selected
from scripts.ci_suites import APP, browser_seconds, browser_shards, discover
from scripts.classify_changes import classify, suites_for


def test_hosted_browser_partitions_are_complete_and_reproducible():
    workflow = APP.parent / ".github/workflows/ci.yml"
    ui = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]["ui"]
    assert ui["name"] == "browser-${{ matrix.part }}"
    count = len(BROWSER_PARTS)
    assert tuple(f"browser-{part}" for part in ui["strategy"]["matrix"]["part"]) == BROWSER_PARTS
    assert any(f"--shard ${{{{ matrix.part }}}}/{count} " in step.get("run", "") for step in ui["steps"])
    files = discover()["browser"]
    shards = browser_shards(files, count)
    assert shards == browser_shards(files[::-1], count)
    assert all(shards) and sorted(sum(shards, [])) == sorted(files)
    with pytest.raises(ValueError):
        browser_shards(files + files, count)
    # The run waits for the slowest part. One long module must not decide it.
    loads = [sum(browser_seconds(path) for path in shard) for shard in shards]
    assert max(loads) < 1.1 * min(loads), loads
    assert next(step for step in ui["steps"] if "measure_first_screen.py" in step.get("run", ""))["if"] == "matrix.part == 1"


def test_a_hung_check_ends_soon_and_names_itself():
    """A page that never answered held one browser job for six hours, GitHub's own limit."""
    jobs = yaml.safe_load((APP.parent / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    for name, job in jobs.items():
        assert "uses" in job or 5 <= job["timeout-minutes"] <= 60, name
    options = tomllib.loads((APP / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["pytest"]["ini_options"]
    assert options["faulthandler_exit_on_timeout"] is True
    assert 60 * jobs["ui"]["timeout-minutes"] > 3 * options["faulthandler_timeout"] > 0


def classify_event(event, paths):
    command = [sys.executable, str(APP / "scripts/classify_changes.py"), "--event", event,
               "--github-output", "", "--files", *paths]
    return json.loads(subprocess.check_output(command, cwd=APP.parent).decode("utf-8"))


def test_desktop_covers_every_cjs_test_before_brand_smoke_and_remains_a_release_prerequisite():
    jobs = yaml.safe_load((APP.parent / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    desktop = jobs["desktop-smoke"]
    commands = [step["run"] for step in desktop["steps"] if "run" in step and "if" not in step]
    assert commands.index("npm audit --audit-level=high") < commands.index("npm test")
    assert commands.index("npm test") < commands.index("node --test mac/*.test.cjs") < commands.index("npm run smoke:brand")
    manifest = json.loads((APP / "client/package.json").read_text(encoding="utf-8"))
    assert "test/*.test.cjs" in manifest["scripts"]["test"]
    for job in ("release-validation", "gate"):
        assert "desktop-smoke" in jobs[job]["needs"]
    for event, path in (("pull_request", ".github/workflows/ci.yml"), ("push", "App/client/mac/payload.cjs"),
                        ("schedule", "README.md"), ("workflow_dispatch", "README.md")):
        assert classify_event(event, [path])["desktop"]
    assert not classify_event("push", ["App/backend/snow_app/chat.py"])["desktop"]


def test_doc_only_push_and_mixed_push_are_distinct():
    docs = [f"docs/week-{i}.md" for i in range(330)]
    metadata = classify_event("push", docs)
    assert metadata["docs_only"] and not any(v for k, v in metadata.items() if k.startswith("run_"))
    mixed = classify_event("push", docs + ["App/migrations/env.py"])
    assert not mixed["docs_only"]
    assert all(mixed[k] for k in ("run_browser", "run_postgres", "run_contracts", "run_data", "full"))
    assert classify_event("schedule", docs)["run_browser"]


def test_phone_changes_run_offline_device_and_browser_suites_without_unrelated_containers():
    for path in ("App/ios/App/PrivateHTTP.swift", "App/ios/Tests/WebBridge.test.mjs",
                 "App/mobile/android/app/src/release/assets/phone.js", "App/mobile/tests/phone_sync.test.mjs",
                 "App/public_frontend/modules/ios-bridge.mjs", "App/requirements-ios-test.txt"):
        tiers = classify([path])
        assert set(suites_for(tiers)) == {"contracts", "portable", "browser", "first-screen", "frontend"}
        assert not tiers["embedding"] and not tiers["deploy"]
        assert tiers["app_image"] == path.startswith("App/public_frontend/")
    assert suites_for(classify(["App/ios/README.md", "App/mobile/PERSONAL.md"])) == []
    for path in ("App/mobile/tests/test_preview.py", "App/ios/Tests/test_resources.py"):
        assert suites_for(classify([path])) == ["portable"]
    mixed = classify(["App/ios/App/Bridge.swift", "App/migrations/env.py"])
    assert "postgres" in suites_for(mixed) and mixed["app_image"]


def test_phone_contract_steps_and_ios_parser_dependencies_match_the_project():
    jobs = yaml.safe_load((APP.parent / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    def required_steps(job):
        return "\n".join(step.get("run", "") for step in jobs[job]["steps"] if "if" not in step)

    assert "node --test mobile/tests/*.test.mjs ios/Tests/*.test.mjs" in required_steps("frontend-contracts")
    python = required_steps("full-validation")
    assert "pip install --require-hashes -r requirements-ios-test.txt" in python
    assert "python -B ios/Tools/check_project.py" in python
    assert "python -B ios/Tests/line_contract.py" in python
    checker = (APP / "ios/Tools/check_project.py").read_text(encoding="utf-8")
    header = checker.split("# /// script\n", 1)[1].split("# ///", 1)[0]
    declared = tomllib.loads("\n".join(line.removeprefix("# ") for line in header.splitlines()))
    lock = (APP / "requirements-ios-test.txt").read_text(encoding="utf-8").splitlines()
    assert {line.split()[0] for line in lock if line and line[0].isalpha()} == set(declared["dependencies"])


def test_test_only_pull_runs_its_own_environment_and_shared_test_helpers_do_not():
    assert suites_for(classify(["App/tests/browser/test_preview_voices.py", "README.md"])) == ["browser"]
    assert suites_for(classify(["App/tests/test_accounts_store.py"])) == ["portable"]
    assert suites_for(classify(["App/tests/test_accounts_sync_postgres.py"])) == ["postgres"]
    for path in ("App/tests/conftest.py", "App/scripts/ci_suites.py", ".github/workflows/ci.yml"):
        assert {"contracts", "data", "postgres", "portable", "browser"} <= set(suites_for(classify([path])))


@pytest.mark.parametrize("path", [
    "App/infra/owner-access.caddy", "App/infra/owner-waiting.html",
    "App/scripts/open_owner_console.py", "App/tests/test_caddy_routing_integration.py",
])
def test_owner_policy_requires_a_real_gateway_check(path):
    tiers = classify([path])
    assert tiers["deploy"] and "contracts" in suites_for(tiers)


def test_loopback_gateway_tests_run_in_the_job_with_the_verified_caddy_binary():
    files = {Path("tests") / name for name in (
        "test_owner_entry.py", "test_private_preview.py", "test_private_routes.py", "test_record_budget.py",
    )}
    suites = discover()
    assert files <= set(suites["contracts"])
    assert files.isdisjoint(suites["portable"])
    for path in files:
        assert suites_for(classify(["App/" + path.as_posix()])) == ["contracts"]
    workflow = yaml.safe_load((APP.parent / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    commands = [step["run"] for step in workflow["jobs"]["contracts"]["steps"] if "run" in step and "if" not in step]
    install = next(i for i, cmd in enumerate(commands) if "SNOW_TEST_CADDY_BIN=" in cmd and "GITHUB_ENV" in cmd)
    assert "sha256sum -c -" in commands[install]
    assert install < next(i for i, cmd in enumerate(commands) if "ci_suites.py contracts " in cmd)


def test_pr_gate_does_not_silently_accept_a_skipped_required_job():
    jobs = {"changes": {"result": "success", "outputs": {"docs_only": "false", "run_browser": "true"}},
            "security": {"result": "success"}, "ui": {"result": "success"}}
    require_selected(jobs, "pull_request")
    for missing in jobs:
        with pytest.raises(ValueError):
            require_selected({**jobs, missing: {"result": "skipped", "outputs": jobs["changes"]["outputs"]}}, "pull_request")
    jobs["changes"]["outputs"].update(reuse='["ui"]')
    with pytest.raises(ValueError):
        require_selected({**jobs, "ui": {"result": "skipped"}}, "pull_request")


def test_push_never_substitutes_a_pr_for_a_published_image_or_security():
    jobs = {name: {"result": "success"} for name in ("changes", "security", "ui", "contracts", "deploy",
            "data", "full-validation", "postgres-contracts", "frontend-contracts", "egress-proxy",
            "release-validation", "release")}
    jobs["changes"]["outputs"] = {"docs_only": "false", "desktop": "false", "reuse": "[]"}
    require_selected(jobs, "push")
    for name in ("release", "security", "release-validation", "ui"):
        with pytest.raises(ValueError):
            require_selected({**jobs, name: {"result": "skipped"}}, "push")
    jobs["changes"]["outputs"]["reuse"] = '["release"]'
    with pytest.raises(ValueError):
        require_selected(jobs, "push")


@pytest.mark.parametrize("event", ["schedule", "workflow_dispatch"])
def test_full_regression_cannot_silently_drop_a_suite_or_publish_when_classification_is_incomplete(event):
    required = REUSABLE | {"production-health", "changes", "security"}
    if event == "workflow_dispatch":
        required |= {"embedding-image"}
    jobs = {name: {"result": "success"} for name in required}
    jobs["changes"]["outputs"] = {"docs_only": "false", "desktop": "false", "reuse": '["desktop-smoke"]'}
    require_selected(jobs, event)
    for name in required - {"changes"}:
        with pytest.raises(ValueError, match=name):
            require_selected({**jobs, name: {"result": "skipped"}}, event)
    for name in ("release", "release-validation"):
        with pytest.raises(ValueError, match="publication"):
            require_selected({**jobs, name: {"result": "success"}}, event)


def test_docs_and_pr_checks_cannot_silently_publish():
    jobs = {"changes": {"result": "success", "outputs": {"docs_only": "true"}},
            "security": {"result": "success"}, "release": {"result": "skipped"}}
    for event in ("pull_request", "push"):
        require_selected(jobs, event)
        with pytest.raises(ValueError, match="publication"):
            require_selected({**jobs, "release": {"result": "success"}}, event)


def test_nightly_regression_covers_all_suites_and_keeps_the_read_only_checks_separate_from_publication():
    workflow = yaml.safe_load((APP.parent / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    jobs = workflow["jobs"]
    assert workflow["permissions"] == {"contents": "read"}
    assert REUSABLE <= set(jobs["release-validation"]["needs"]) & set(jobs["gate"]["needs"])
    commands = [step["run"] for name in REUSABLE for step in jobs[name]["steps"]
                if "scripts/ci_suites.py " in step.get("run", "")]
    assert sorted(line.split("ci_suites.py ")[1].split()[0] for line in commands) == sorted(discover())
    for name in REUSABLE | {"production-health", "release-validation", "gate"}:
        assert "write" not in jobs[name].get("permissions", {}).values()
        assert "verify_210_models.py" not in str(jobs[name])
    database = jobs["postgres-contracts"]
    checkout = next(step for step in database["steps"] if step.get("uses", "").startswith("actions/checkout@"))
    assert checkout["with"]["fetch-depth"] == 0
    assert database["env"]["TEST_OLD_APP_REF"] == "502ec99412bef843c37e4b31a53df8fa9faeb33c"
    assert "SNOW_DRILL_PG_BIN" in str(database["steps"])
    for name in ("release-validation", "release"):
        assert "github.event_name == 'push'" in jobs[name]["if"] and "refs/heads/main" in jobs[name]["if"]
