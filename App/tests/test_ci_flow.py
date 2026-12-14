"""Workflow selection, not a count of green check marks."""
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from scripts.ci_release_gate import require_selected
from scripts.ci_suites import APP, browser_shards, discover
from scripts.classify_changes import classify, suites_for


def test_hosted_browser_partitions_are_complete_and_reproducible():
    workflow = APP.parent / ".github/workflows/ci.yml"
    ui = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]["ui"]
    assert ui["name"] == "browser-${{ matrix.part }}"
    assert ui["strategy"]["matrix"]["part"] == [1, 2, 3]
    files = discover()["browser"]
    shards = browser_shards(files, 3)
    assert shards == browser_shards(files[::-1], 3)
    assert all(shards) and sorted(sum(shards, [])) == sorted(files)
    with pytest.raises(ValueError):
        browser_shards(files + files, 3)
    assert next(step for step in ui["steps"] if "measure_first_screen.py" in step.get("run", ""))["if"] == "matrix.part == 1"


def classify_event(event, paths):
    command = [sys.executable, str(APP / "scripts/classify_changes.py"), "--event", event,
               "--github-output", "", "--files", *paths]
    return json.loads(subprocess.check_output(command, cwd=APP.parent).decode("utf-8"))


def test_doc_only_push_and_mixed_push_are_distinct():
    docs = [f"docs/week-{i}.md" for i in range(330)]
    metadata = classify_event("push", docs)
    assert metadata["docs_only"] and not any(v for k, v in metadata.items() if k.startswith("run_"))
    mixed = classify_event("push", docs + ["App/migrations/env.py"])
    assert not mixed["docs_only"]
    assert all(mixed[k] for k in ("run_browser", "run_postgres", "run_contracts", "run_data", "full"))
    assert classify_event("schedule", docs)["run_browser"]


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
