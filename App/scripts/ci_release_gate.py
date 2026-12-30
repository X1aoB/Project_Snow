"""Authorize the reusable publish workflow only after every main prerequisite passed."""
import json
import os
import sys

# The same tree-local set is used by main, the scheduled gate and PR reuse.
# Security, live health, image scans and publication must always be fresh.
CORE_CHECKS = frozenset({"contracts", "ui", "data", "deploy", "egress-proxy", "full-validation",
                         "postgres-contracts", "frontend-contracts"})
REUSABLE = CORE_CHECKS | {"desktop-smoke"}
# The parts of the "ui" job's matrix. The slowest suite is cut so that no part outlasts the other jobs by much.
BROWSER_PARTS = tuple(f"browser-{number}" for number in range(1, 6))


def reuse_evidence(raw: str) -> set[str]:
    checks = json.loads(raw)
    if not isinstance(checks, list) or any(not isinstance(name, str) or name not in REUSABLE for name in checks):
        raise ValueError("unrecognized reuse evidence")
    if len(set(checks)) != len(checks):
        raise ValueError("duplicate reuse evidence")
    return set(checks)


def require_release_checks(jobs: dict) -> None:
    unsuccessful = {name: value["result"] for name, value in jobs.items()
                    if value["result"] not in {"success", "skipped"}}
    if unsuccessful:
        raise ValueError(f"release prerequisite failed or was cancelled: {unsuccessful}")
    if jobs["changes"]["result"] != "success" or jobs["security"]["result"] != "success":
        raise ValueError("change classification and fresh security scan are required")
    outputs = jobs["changes"]["outputs"]
    reused = reuse_evidence(outputs["reuse"])
    if outputs["desktop"] not in ("true", "false"):
        raise ValueError("missing classification for desktop")
    required = REUSABLE if outputs["desktop"] == "true" else CORE_CHECKS
    for name in required:
        status = jobs.get(name, {}).get("result")
        if status != "success" and not (status == "skipped" and name in reused):
            raise ValueError(f"missing release check: {name} ({status})")


def require_selected(jobs: dict, event: str) -> None:
    """A skipped selected job is a failure unless main can reuse its full result."""
    if event not in {"push", "pull_request", "schedule", "workflow_dispatch"}:
        raise ValueError("unknown CI event")
    outputs = jobs["changes"]["outputs"]
    bad = [k for k, v in jobs.items() if v["result"] not in {"success", "skipped"}]
    if bad:
        raise ValueError(f"failed CI jobs: {bad}")
    required = {"changes", "security"}
    selected = {"contracts": "run_contracts", "ui": "run_browser", "data": "run_data",
                "full-validation": "run_portable", "postgres-contracts": "run_postgres",
                "frontend-contracts": "run_frontend", "desktop-smoke": "desktop"}
    required.update(job for job, key in selected.items() if outputs.get(key) == "true")
    if outputs.get("full") == "true":
        required.update(CORE_CHECKS)
    for flag, job in (("deploy", "deploy"), ("egress", "egress-proxy")):
        if "true" in (outputs.get(flag), outputs.get("full")):
            required.add(job)
    if event == "pull_request" and outputs.get("app_image") == "true":
        required.add("app-image")
    if event == "workflow_dispatch" or (event == "pull_request" and outputs.get("embedding") == "true"):
        required.add("embedding-image")
    if event in {"schedule", "workflow_dispatch"}:
        # Full regression is mandatory even if classifier outputs disappear.
        required.update(REUSABLE)
        required.add("production-health")
    if outputs.get("docs_only") not in {"true", "false"}:
        raise ValueError("missing change classification")
    if event == "push" and outputs["docs_only"] != "true":
        require_release_checks(jobs)
        required.update(("release-validation", "release"))
        # require_release_checks has independently verified every reusable prerequisite.
        required.difference_update(reuse_evidence(outputs["reuse"]))
    elif any(jobs.get(name, {}).get("result", "skipped") != "skipped" for name in ("release-validation", "release")):
        raise ValueError("publication is only allowed on a non-documentation main push")
    for job in required:
        if jobs.get(job, {}).get("result") != "success":
            raise ValueError(f"selected job did not run: {job}")


if __name__ == "__main__":
    jobs = json.loads(os.environ["NEEDS_JSON"])
    if sys.argv[1:] == ["--selected"]:
        require_selected(jobs, os.environ["GITHUB_EVENT_NAME"])
    else:
        require_release_checks(jobs)
