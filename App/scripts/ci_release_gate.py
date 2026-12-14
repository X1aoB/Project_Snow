"""Authorize the reusable publish workflow only after every main prerequisite passed."""
import json
import os
import sys


def require_release_checks(jobs: dict) -> None:
    unsuccessful = {name: value["result"] for name, value in jobs.items()
                    if value["result"] not in {"success", "skipped"}}
    if unsuccessful:
        raise ValueError(f"release prerequisite failed or was cancelled: {unsuccessful}")
    if jobs["changes"]["result"] != "success" or jobs["security"]["result"] != "success":
        raise ValueError("change classification and fresh security scan are required")
    outputs = jobs["changes"]["outputs"]
    reused = set(json.loads(outputs["reuse"]))
    required = {"contracts", "ui", "data", "deploy", "egress-proxy", "full-validation",
                "postgres-contracts", "frontend-contracts"}
    if not reused.issubset(required | {"desktop-smoke"}):
        raise ValueError("unrecognized reuse evidence")
    if outputs["desktop"] not in ("true", "false"):
        raise ValueError("missing classification for desktop")
    if outputs["desktop"] == "true":
        required.add("desktop-smoke")
    for name in required:
        status = jobs[name]["result"]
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
    for flag, job in (("deploy", "deploy"), ("egress", "egress-proxy")):
        if "true" in (outputs.get(flag), outputs.get("full")):
            required.add(job)
    if event == "pull_request" and outputs.get("app_image") == "true":
        required.add("app-image")
    if event == "workflow_dispatch" or (event == "pull_request" and outputs.get("embedding") == "true"):
        required.add("embedding-image")
    if event in {"schedule", "workflow_dispatch"}:
        required.add("production-health")
    if outputs.get("docs_only") not in {"true", "false"}:
        raise ValueError("missing change classification")
    if event == "push" and outputs["docs_only"] != "true":
        require_release_checks(jobs)
        required.update(("release-validation", "release"))
        # require_release_checks has independently verified every reusable prerequisite.
        required.difference_update(json.loads(outputs["reuse"]))
    for job in required:
        if jobs[job]["result"] != "success":
            raise ValueError(f"selected job did not run: {job}")


if __name__ == "__main__":
    jobs = json.loads(os.environ["NEEDS_JSON"])
    if sys.argv[1:] == ["--selected"]:
        require_selected(jobs, os.environ["GITHUB_EVENT_NAME"])
    else:
        require_release_checks(jobs)
