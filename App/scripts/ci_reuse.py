"""Find exact-tree PR job results. All API calls are read-only; uncertainty means rerun."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from collections import Counter
from pathlib import Path

if __package__:
    from .ci_release_gate import BROWSER_PARTS, REUSABLE
else:
    from ci_release_gate import BROWSER_PARTS, REUSABLE


def successful_jobs(run: dict, jobs: list[dict], tree: str, pr: dict, repo: str) -> list[str]:
    if not (re.fullmatch(r"[0-9a-f]{40}", tree)
            and run["event"] == "pull_request" and run["status"] == "completed"
            and run["conclusion"] == "success" and run["path"] == ".github/workflows/ci.yml"
            and run["head_sha"] == pr["head"]["sha"] and run["head_repository"]["full_name"] == repo
            and (not run["pull_requests"] or any(row["number"] == pr["number"] for row in run["pull_requests"]))):
        return []
    expected = set(BROWSER_PARTS)
    names = Counter(j["name"] for j in jobs)
    if any(names[name] > 1 for name in REUSABLE | expected | {"changes", "gate"}):
        return []
    passed = {j["name"] for j in jobs if j["conclusion"] == "success"}
    measured = any(
        j["name"] == "changes" and j["conclusion"] == "success"
        and any(s["name"] == f"Tested checkout tree {tree} for PR {pr['number']}" and s["conclusion"] == "success" for s in j["steps"])
        for j in jobs
    )
    if not measured or "gate" not in passed:
        return []
    # Do not accept a partial matrix (or a successful rerun of just one
    # shard) as the whole browser suite. UI covers the first-screen budget too.
    passed.discard("ui")
    if expected <= passed:
        passed.add("ui")
    return sorted(REUSABLE & passed)


def lookup(repo: str, commit: str, tree: str, get) -> list[str]:
    pulls = get(f"repos/{repo}/commits/{commit}/pulls?per_page=100")
    for pr in pulls:
        if not (pr["merged_at"] and pr["base"]["ref"] == "main" and pr["merge_commit_sha"] == commit
                and pr["base"]["repo"]["full_name"] == repo and pr["head"]["repo"]["full_name"] == repo):
            continue
        runs = get(f"repos/{repo}/actions/workflows/ci.yml/runs?event=pull_request&status=success"
                   f"&head_sha={pr['head']['sha']}&per_page=100")["workflow_runs"]
        for run in runs:
            receipt = get(f"repos/{repo}/actions/runs/{int(run['id'])}/attempts/{int(run['run_attempt'])}/jobs"
                          "?per_page=100")
            jobs = receipt["jobs"]
            if not isinstance(jobs, list) or len(jobs) != receipt["total_count"]:
                continue
            usable = successful_jobs(run, jobs, tree, pr, repo)
            if usable:
                return usable
    return []


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tree", required=True)
    args = parser.parse_args()
    reuse = []
    if os.environ["GITHUB_EVENT_NAME"] == "push" and os.environ["GITHUB_REF"] == "refs/heads/main":
        def get(endpoint):
            raw = subprocess.check_output(["gh", "api", endpoint], timeout=15, stderr=subprocess.DEVNULL)
            return json.loads(raw)
        try:
            reuse = lookup(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_SHA"], args.tree, get)
        except (KeyError, ValueError, TypeError, OSError, subprocess.SubprocessError):
            print("PR evidence unavailable. Running fresh checks.")
    print("Reusable successful PR jobs:", ", ".join(reuse) or "none")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf8") as handle:
        handle.write("reuse=" + json.dumps(reuse) + "\n")


if __name__ == "__main__":
    main()
