"""Synthetic evidence for the exact-tree optimization and the final publish boundary."""
from copy import deepcopy
import json

import pytest

from scripts.ci_release_gate import BROWSER_PARTS, require_release_checks
from scripts.ci_reuse import REUSABLE, lookup, successful_jobs

TREE = "a" * 40
REPO = "example/test"
HEAD = "b" * 40
COMMIT = "c" * 40


def evidence():
    pr = {"number": 17, "merged_at": "2026-12-05", "merge_commit_sha": COMMIT,
          "base": {"ref": "main", "repo": {"full_name": REPO}}, "head": {"sha": HEAD, "repo": {"full_name": REPO}}}
    run = {"event": "pull_request", "status": "completed", "conclusion": "success", "id": 45, "run_attempt": 2,
           "path": ".github/workflows/ci.yml", "head_sha": HEAD, "head_repository": {"full_name": REPO},
           "pull_requests": [{"number": 17}]}
    jobs = [{"name": "changes", "conclusion": "success",
             "steps": [{"name": f"Tested checkout tree {TREE} for PR 17", "conclusion": "success"}]},
            *({"name": name, "conclusion": "success"} for name in ("gate", *BROWSER_PARTS, "security", "release")),
            {"name": "postgres-contracts", "conclusion": "skipped"}]
    return pr, run, jobs


def test_matching_tree_only_reuses_successful_tree_local_checks_in_matching_attempt():
    pr, run, jobs = evidence()
    responses = {f"repos/{REPO}/commits/{COMMIT}/pulls?per_page=100": [pr],
                 f"repos/{REPO}/actions/workflows/ci.yml/runs?event=pull_request&status=success&head_sha={HEAD}&per_page=100":
                     {"workflow_runs": [run]},
                 f"repos/{REPO}/actions/runs/45/attempts/2/jobs?per_page=100":
                     {"jobs": jobs, "total_count": len(jobs)}}
    assert lookup(REPO, COMMIT, TREE, responses.__getitem__) == ["ui"]
    receipt = responses[f"repos/{REPO}/actions/runs/45/attempts/2/jobs?per_page=100"]
    receipt["total_count"] += 1
    assert lookup(REPO, COMMIT, TREE, responses.__getitem__) == []
    receipt["total_count"] -= 1
    for bad_pr in ({"merge_commit_sha": HEAD}, {"merged_at": None}, {"base": {"ref": "other"}},
                   {"head": {"sha": HEAD, "repo": {"full_name": "fork/test"}}}):
        responses[next(iter(responses))] = [{**pr, **bad_pr}]
        assert lookup(REPO, COMMIT, TREE, responses.__getitem__) == []


@pytest.mark.parametrize("missing", BROWSER_PARTS)
def test_partial_browser_attempt_must_run_again(missing):
    pr, run, jobs = evidence()
    part = [j for j in jobs if j["name"] != missing]
    for substitute in ([], [{"name": "ui", "conclusion": "success"}],
                       [{"name": missing, "conclusion": "skipped"}]):
        assert successful_jobs(run, part + substitute, TREE, pr, REPO) == []


@pytest.mark.parametrize("name", ("changes", "gate", "browser-2", "postgres-contracts", "desktop-smoke"))
def test_duplicate_job_names_are_ambiguous_even_with_an_apparent_success(name):
    pr, run, jobs = evidence()
    if name == "desktop-smoke":
        jobs.append({"name": name, "conclusion": "skipped"})
    assert not successful_jobs(run, jobs + [{"name": name, "conclusion": "success"}], TREE, pr, REPO)


@pytest.mark.parametrize("evidence", [{"ui": False}, ["ui", "ui"], ["ui", 1], ["security"], ["release"]])
def test_only_an_unambiguous_list_of_tree_checks_can_explain_skipped_jobs(evidence):
    jobs = {name: {"result": "success"} for name in REUSABLE | {"changes", "security"}}
    jobs["changes"]["outputs"] = {"reuse": json.dumps(evidence), "desktop": "true"}
    jobs["ui"]["result"] = "skipped"
    with pytest.raises(ValueError, match="reuse evidence"):
        require_release_checks(jobs)


def test_unrelated_or_uncertain_receipt_never_skips():
    pr, run, jobs = evidence()
    for mutation in ({"event": "push"}, {"conclusion": "failure"}, {"status": "in_progress"},
                     {"head_sha": COMMIT}, {"head_repository": {"full_name": "fork/test"}},
                     {"pull_requests": [{"number": 99}]}, {"path": ".github/workflows/other.yml"}):
        assert not successful_jobs({**run, **mutation}, jobs, TREE, pr, REPO)
    # GitHub may empty the association array after merge/branch deletion.
    assert successful_jobs({**run, "pull_requests": []}, jobs, TREE, pr, REPO) == ["ui"]
    assert not successful_jobs({**run, "pull_requests": []}, jobs, TREE, {**pr, "number": 99}, REPO)
    assert not successful_jobs(run, jobs, HEAD, pr, REPO)
    assert not successful_jobs(run, jobs[1:], TREE, pr, REPO)
    assert not successful_jobs(run, [j for j in jobs if j["name"] != "gate"], TREE, pr, REPO)
    jobs[0]["steps"][0]["conclusion"] = "skipped"
    assert not successful_jobs(run, jobs, TREE, pr, REPO)


def test_publish_requires_success_or_matching_proof_only_for_intentional_skips():
    jobs = {name: {"result": "success"} for name in REUSABLE | {"changes", "security"}}
    jobs["changes"]["outputs"] = {"reuse": json.dumps(["ui"]), "desktop": "false"}
    for name in ("ui", "desktop-smoke"):
        jobs[name]["result"] = "skipped"
    require_release_checks(jobs)
    for name, value in (("postgres-contracts", "skipped"), ("ui", "failure"), ("security", "skipped"),
                        ("changes", "cancelled"), ("desktop-smoke", "failure")):
        altered = deepcopy(jobs)
        altered[name]["result"] = value
        with pytest.raises(ValueError):
            require_release_checks(altered)
    altered = deepcopy(jobs)
    altered["changes"]["outputs"]["desktop"] = "true"
    with pytest.raises(ValueError):
        require_release_checks(altered)
